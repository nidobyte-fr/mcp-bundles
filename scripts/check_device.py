#!/usr/bin/env python3
"""Call every read tool of a bundle on a real device, and report which work.

    python3 scripts/check_device.py omada-network
    python3 scripts/check_device.py --list        what would be called, without a device

The tests of this repository run against fake devices. This script is for
someone who has the real one: it asks for the settings of the bundle (or takes
them from the environment variables of its manifest, e.g. OMADA_URL), starts
its server as MCP Gateway does, and calls its read tools one after the other.

Nothing is changed on the device: "Allow changes" is forced off, so the server
lists no change and refuses to send one, and only the tools it declares
read-only are called. A few of them ask the device to look something up
(firmware updates); a tool can be left out with --skip.

The ids a tool needs come from the answers of the tools called before it (the
first network of the list, to read a network). A tool whose arguments cannot
be found that way is reported as skipped.

The settings are never written anywhere. The report holds the names of the
tools, a status and the errors, where addresses, settings and ids are
replaced; it holds no answer of the device. Read it before sharing it anyway.

Standard library only.
"""

from __future__ import annotations

import argparse
import datetime
import getpass
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
BUNDLES = ROOT / "bundles"
PARAM = re.compile(r"\{(\w+)\}")
# Arguments of the tools written by hand: tool -> argument -> (list tool, field).
HINTS = {"omada": {"get_device": {"mac": ("list_devices", "mac")}, "get_client": {"mac": ("list_clients", "mac")}}}

OK, EMPTY, ABSENT, ERROR, BUG, SKIPPED = "ok", "empty", "absent", "error", "bug", "skipped"
MEANING = {
    OK: "answered with data",
    EMPTY: "answered, nothing configured or found",
    ABSENT: "the device does not have this operation or this object",
    ERROR: "the device refused it (see the message)",
    BUG: "the server failed: to report",
    SKIPPED: "not called (see the reason)",
}
# The device cannot be used at all: going on would only repeat the error, and
# repeated failed sign-ins can get this computer blocked.
FATAL = re.compile(r"cannot reach|certificate|authenticat|credential|password|sign.?in|log.?in|authoriz|HTTP 429",
                   re.IGNORECASE)


class Stop(Exception):
    """The check cannot go on."""


# ---------------------------------------------------------------- settings

def ask_settings(manifest: dict[str, Any], env: dict[str, str], ask: bool = True) -> dict[str, str]:
    """The environment of the server, from the manifest: a variable already
    set is kept, the others are asked."""
    config, out = manifest.get("user_config") or {}, {}
    for variable, template in manifest["server"]["mcp_config"].get("env", {}).items():
        match = re.fullmatch(r"\$\{user_config\.(\w+)\}", template)
        if not match:
            out[variable] = env.get(variable) or template.replace("${HOME}", str(Path.home()))
            continue
        key = match.group(1)
        spec = config.get(key) or {}
        default = spec.get("default", "")
        default = str(default).lower() if isinstance(default, bool) else str(default)
        if key == "allow_write":
            out[variable] = "false"
        elif key == "maintenance_window":  # only for changes
            out[variable] = ""
        elif env.get(variable):
            out[variable] = env[variable]
        elif not ask:
            out[variable] = default
        else:
            label = f"{spec.get('title', key)}" + (f" [{default}]" if default else "" if spec.get("required")
                                                   else " (optional)") + ": "
            typed = getpass.getpass(label) if spec.get("sensitive") else input(label)
            out[variable] = typed.strip() or default
        if spec.get("required") and not out[variable]:
            raise Stop(f"missing setting: {spec.get('title', key)} ({variable})")
    return out


# ------------------------------------------------------------------ server

class Server:
    """The server of a bundle, over stdio."""

    def __init__(self, bundle: Path, manifest: dict[str, Any], settings: dict[str, str], timeout: float) -> None:
        env = {**os.environ, **settings, "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT / "shared")}
        self.timeout, self.ident = timeout, 0
        self.process = subprocess.Popen([sys.executable, str(bundle / manifest["server"]["entry_point"])],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, encoding="utf-8")
        self.lines: queue.Queue[str | None] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                    "clientInfo": {"name": "check_device", "version": "1"}})

    def _read(self) -> None:
        for line in self.process.stdout or ():
            self.lines.put(line)
        self.lines.put(None)

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.ident += 1
        try:
            assert self.process.stdin
            self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.ident, "method": method,
                                                 "params": params or {}}) + "\n")
            self.process.stdin.flush()
            line = self.lines.get(timeout=self.timeout)
        except queue.Empty:
            raise Stop(f"no answer of the server in {self.timeout:.0f} s") from None
        except OSError:
            line = None
        if line is None:
            raise Stop("the server stopped (its message is above)")
        answer = json.loads(line)
        if "error" in answer:
            raise Stop(f"{method}: {answer['error'].get('message')}")
        return answer["result"]

    def tools(self) -> list[dict[str, Any]]:
        return self.request("tools/list")["tools"]

    def call(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        result = self.request("tools/call", {"name": name, "arguments": args})
        return bool(result.get("isError")), result["content"][0]["text"]

    def close(self) -> None:
        self.process.kill()
        self.process.wait()


# --------------------------------------------------------------- arguments

def items(answer: Any) -> list[Any]:
    """The items of an answer: a list, or the first list of a page."""
    if isinstance(answer, list):
        return answer
    if isinstance(answer, dict):
        return next((v for v in answer.values() if isinstance(v, list) and v), [])
    return []


def field(item: Any, name: str) -> Any:
    """The value of an argument in an item of a list: the item itself, or its
    field of that name (else its id, or its MAC address)."""
    if not isinstance(item, dict):
        return item if isinstance(item, (str, int)) and not isinstance(item, bool) else None
    lower = {k.lower(): v for k, v in item.items() if isinstance(v, (str, int)) and not isinstance(v, bool)}
    last = "mac" if name.lower().endswith("mac") else "id"
    return next((lower[k] for k in (name.lower(), last) if lower.get(k) not in (None, "", "<hidden>")), None)


class Arguments:
    """Finds the required arguments of a tool in the answers already received."""

    def __init__(self, bundle: str, operations: list[dict[str, Any]], default_service: str = "",
                 now: float | None = None) -> None:
        self.default_service = default_service
        self.hints = HINTS.get(bundle, {})
        self.ops = {op["name"]: op for op in operations}
        self.by_path = {op["path"]: op["name"] for op in operations if op["method"] == "GET"}
        self.answers: dict[str, Any] = {}
        self.used: dict[str, dict[str, Any]] = {}
        self.now = int(now or time.time())

    def order(self, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The lists before the tools that need one of their items."""
        def depth(tool: dict[str, Any]) -> tuple[int, int]:
            op = self.ops.get(tool["name"])
            return (len(PARAM.findall(op["path"])) if op else 0,
                    len((tool["inputSchema"].get("required") or [])))
        return sorted(tools, key=depth)

    def path_value(self, op: dict[str, Any], name: str) -> Any:
        """From the list this path goes through: /x/{id}/y takes an item of /x."""
        source = self.by_path.get(op["path"].split("/{" + name + "}")[0], "")
        for item in items(self.answers.get(source)):
            value = field(item, name)
            if value is not None:
                self.parents = {**self.used.get(source, {}), **self.parents}
                return value
        return None

    def find(self, tool: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """The arguments of a tool, and the names of those not found."""
        args: dict[str, Any] = {}
        missing: list[str] = []
        self.parents: dict[str, Any] = {}
        schema, op = tool["inputSchema"], self.ops.get(tool["name"])
        required = list(schema.get("required") or [])
        in_path = PARAM.findall(op["path"]) if op else []
        # The service of an OVHcloud tool is optional, but asked for when the
        # account has several: take one, unless a default is set.
        wanted = required + [n for n in in_path if n in schema["properties"] and n not in required
                             and not self.default_service]
        # The deepest object first: the others must be its own parents.
        for name in sorted(wanted, key=lambda n: -in_path.index(n) if n in in_path else 1):
            spec = schema["properties"].get(name) or {}
            value = self.parents.get(name)
            if value is None and name in in_path:
                value = self.path_value(op, name)
            if value is None and name in self.hints.get(tool["name"], {}):
                source, key = self.hints[tool["name"]][name]
                value = next((field(i, key) for i in items(self.answers.get(source))), None)
            if value is None:
                value = self.seen(name)
            if value is None and name not in in_path:
                value = self.plain_value(name, spec)
            if value is None:
                if name in required:
                    missing.append(name)
            else:
                args[name] = value
        for name in ("pageSize", "limit"):  # short answers are enough
            if name in schema["properties"] and name not in args:
                args[name] = 10
        if "page" in required:
            args["page"] = 1
        return args, [m for m in missing if m not in args]

    def seen(self, name: str) -> Any:
        """A field of exactly this name in any answer (vlan, switchMac...)."""
        for answer in self.answers.values():
            for item in items(answer):
                value = item.get(name) if isinstance(item, dict) else None
                if isinstance(value, (str, int)) and not isinstance(value, bool) and value not in ("", "<hidden>"):
                    return value
        return None

    def plain_value(self, name: str, spec: dict[str, Any]) -> Any:
        if "default" in spec:
            return spec["default"]
        if spec.get("enum"):
            return spec["enum"][0]
        if spec.get("type") == "integer" and re.search(r"(start|end)(time)?$", name, re.IGNORECASE):
            return self.now - (86400 if "start" in name.lower() else 0)
        return None


# ------------------------------------------------------------------- check

def classify(is_error: bool, text: str) -> str:
    if not is_error:
        answer = json.loads(text)
        lists = [v for v in answer.values() if isinstance(v, list)] if isinstance(answer, dict) else []
        only_page = isinstance(answer, dict) and set(answer) <= {"totalRows", "currentPage", "currentSize", "data"}
        return EMPTY if answer in (None, "", [], {}) or (only_page and not any(lists)) else OK
    if text.startswith("unexpected error"):
        return BUG
    # 405: the path exists on this version, but not to read it.
    if re.search(r"may not have this operation|HTTP 40[45]\b|^not found", text):
        return ABSENT
    return ERROR


def cleaner(settings: dict[str, str]) -> Callable[[str, dict[str, Any]], str]:
    """Replaces what identifies the installation in an error message."""
    private = {v for v in settings.values() if len(v) > 3 and v.lower() not in ("true", "false")}
    private |= {re.sub(r"[:/].*$", "", v.split("://", 1)[1]) for v in private if "://" in v}

    def clean(text: str, args: dict[str, Any]) -> str:
        for value in sorted(private | {str(v) for v in args.values() if len(str(v)) > 3}, key=len, reverse=True):
            text = text.replace(value, "<...>") if value else text
        text = re.sub(r"https?://[^\s,)]+", "<url>", text)
        text = re.sub(r"\b[0-9A-Fa-f]{2}([-:][0-9A-Fa-f]{2}){5,}\b", "<mac or fingerprint>", text)
        text = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}\b", "<ip>", text)
        text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "<email>", text)
        text = re.sub(r"\b[0-9A-Fa-f]{16,}\b", "<id>", text)
        return re.sub(r"\s+", " ", text)[:300]

    return clean


def check(server: Server, bundle: str, operations: list[dict[str, Any]], settings: dict[str, str],
          skip: set[str], pause: float = 0.2, say: Callable[[str], None] = print) -> tuple[list[dict[str, Any]], str]:
    """Call the read tools; returns the results, and why it stopped early."""
    listed = server.tools()
    if any(not (t.get("annotations") or {}).get("readOnlyHint") for t in listed):
        raise Stop("the server lists changes although they are off: nothing was called")
    arguments, clean = Arguments(bundle, operations, settings.get("OVH_SERVICE", "")), cleaner(settings)
    tools, results = arguments.order(listed), []
    for number, tool in enumerate(tools, 1):
        name = tool["name"]
        args, missing = arguments.find(tool)
        if name in skip:
            status, note, text = SKIPPED, "left out (--skip)", ""
        elif missing:
            status, note, text = SKIPPED, "needs " + ", ".join(missing), ""
        else:
            is_error, text = server.call(name, args)
            status, note = classify(is_error, text), clean(text, args) if is_error else ""
            if not is_error:
                arguments.answers[name], arguments.used[name] = json.loads(text), args
            time.sleep(pause)
        results.append({"tool": name, "status": status, "note": note})
        say(f"[{number}/{len(tools)}] {status:8} {name}" + (f": {note}" if note else ""))
        answered = any(r["status"] in (OK, EMPTY, ABSENT) for r in results)
        if status == ERROR and FATAL.search(text) and (not answered or "HTTP 429" in text):
            return results, note
    # A read that only prepares a change is not listed while they are off.
    index = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["bundles"].get(bundle, [])
    results += [{"tool": t["name"], "status": SKIPPED, "note": "only listed when changes are allowed"}
                for t in index if t["read"] and t["name"] not in {r["tool"] for r in results}]
    return results, ""


def report(manifest: dict[str, Any], results: list[dict[str, Any]], stopped: str) -> str:
    counts = {s: sum(r["status"] == s for r in results) for s in MEANING}
    lines = [f"# Check of {manifest['name']} {manifest['version']} on a real device", "",
             f"{datetime.date.today().isoformat()}, read tools only, changes off.", ""]
    if stopped:
        lines += [f"**Stopped early**: {stopped}", ""]
    lines += ["| Status | Tools | Meaning |", "|---|---|---|"]
    lines += [f"| {s} | {counts[s]} | {MEANING[s]} |" for s in MEANING]
    for status in (BUG, ERROR, ABSENT, SKIPPED, EMPTY, OK):
        found = [r for r in results if r["status"] == status]
        if found:
            lines += ["", f"## {status} ({len(found)})", ""]
            lines += [f"- `{r['tool']}`" + (f": {r['note']}" if r["note"] else "") for r in found]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    names = sorted(p.parent.name for p in BUNDLES.glob("*/manifest.json"))
    parser.add_argument("bundle", nargs="?", choices=names)
    parser.add_argument("--list", action="store_true", help="the bundles and their read tools, without calling anything")
    parser.add_argument("--skip", action="append", default=[], metavar="TOOL", help="a tool not to call (repeatable)")
    parser.add_argument("--no-input", action="store_true", help="never ask: settings from the environment only")
    parser.add_argument("--timeout", type=float, default=120, help="seconds to wait for an answer (default 120)")
    parser.add_argument("--out", default="check-reports", help="folder of the report (default check-reports)")
    args = parser.parse_args()
    if args.list or not args.bundle:
        index = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["bundles"]
        for name in [args.bundle] if args.bundle else names:
            print(f"{name}: " + ", ".join(t["name"] for t in index[name] if t["read"]))
        return 0
    bundle = BUNDLES / args.bundle
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    generated = bundle / "server" / "tools.json"
    operations = json.loads(generated.read_text(encoding="utf-8"))["tools"] if generated.exists() else []
    server = None
    try:
        settings = ask_settings(manifest, dict(os.environ), not args.no_input)
        server = Server(bundle, manifest, settings, args.timeout)
        results, stopped = check(server, args.bundle, operations, settings, set(args.skip))
    except Stop as exc:
        print(f"stopped: {exc}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\nstopped", file=sys.stderr)
        return 2
    finally:
        if server:
            server.close()
    target = Path(args.out) / f"{manifest['name']}-{manifest['version']}.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report(manifest, results, stopped), encoding="utf-8")
    print(f"\nReport: {target}" + (f"\nStopped early: {stopped}" if stopped else ""))
    return 2 if stopped else 1 if any(r["status"] == BUG for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
