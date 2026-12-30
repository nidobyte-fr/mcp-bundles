#!/usr/bin/env python3
"""Generate the tools of the Omada family bundles from the Omada Open API.

    python3 scripts/gen_omada.py omada-network      write bundles/omada-network/server/tools.json
    python3 scripts/gen_omada.py omada-vpn          the same for another family
    python3 scripts/gen_omada.py --list             families and operation counts

The Open API description comes from the OpenAPI file of the Omada Go SDK
(github.com/Tohaker/omada-go-sdk, MIT), generated from the specification
TP-Link publishes; it is read at a pinned commit, so a run gives the same
tools until SPEC_COMMIT changes. It is only needed here: the bundles ship
the generated tools.json, never the specification.

Each Open API operation of the tags of a family becomes one tool: its name
comes from the operationId, its parameters from the path, query and body
of the operation, its kind (read or write) from the method. The steps of
the controller's web wizards (check, confirm, "auto effect"...), cellular
and pre-configuration operations are left out: they make no sense alone.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_COMMIT = "6f0bafa8fdb133d7917572100297b6276e47f1db"
SPEC_URL = f"https://raw.githubusercontent.com/Tohaker/omada-go-sdk/{SPEC_COMMIT}/omada/api/openapi.yaml"
CACHE = ROOT / ".cache" / f"omada-openapi-{SPEC_COMMIT[:12]}.yaml"

FAMILIES = {
    "omada-network": {
        "tags": ["Wired Network", "Routing", "NAT", "Disable Nat", "DHCP Reservation", "DNS", "IP-MAC Binding",
                 "UPnP", "IPTV", "mDNS", "Lan Multicast", "OUI Based VLAN", "VRRP", "OSPF"],
    },
    "omada-vpn": {
        "tags": ["VPN", "SSL VPN", "Wireguard VPN", "Remote Access", "SD-WAN", "EoGRE Tunnel"],
        # Wizard steps of the SD-WAN pages, value checks of the VPN form, and the
        # certificate files (an upload and a binary download): not useful alone.
        "exclude": r"/sdwan/sdwan-group/(auto/|map/|recommend/|[^/]+/firstCheck)|/vpn/(certificate|checkUsed|checkValue)$"
                   r"|/vpn/[^/]+/checkUsed$|/ssl-vpn-server/certificate$",
    },
    "omada-security": {
        "tags": ["ACL", "Firewall", "IDS/IPS", "Wireless IDS/IPS", "URL Filtering", "Application Control",
                 "Attack Defense", "Threat Management", "Global Security", "MAC Filtering", "Arp Detection",
                 "Dhcp Snooping", "Session Limit"],
    },
}
# Steps of the web wizards, cellular, pre-configuration: not useful alone.
EXCLUDE = re.compile(
    r"/(check|param-check|ports-check|confirm|auto-effect-devices|auto-select-devices|brief-process|process"
    r"|device-support-ports|band-scan|isp-scan|change-model|models|lte|unsupportedFunction|delete-check"
    r"|es|es-native|stack/ports|devices/ports|import|import-result|export|batch-export)(/|$)"
    r"|/files/"
)
READ_POST = re.compile(r"^(get|query|obtain|list|search)\b", re.IGNORECASE)
DESTRUCTIVE = re.compile(r"\b(delete|remove|reset|reboot|forget|unbind|clear|terminate)\b", re.IGNORECASE)
# Longer than any text of the specification: a cut text can hide the value or
# the rule that matters ("selectAll" with ids deletes everything but the ids).
TEXT_MAX = 700
# Texts of the specification that describe another operation, or nothing.
FIXES = {
    "get_osw_for_given_lan_network_ids": "Get the switches of the given LAN networks",
    "speed_test": "Start a speed test",
    "get_dhcp_snoop_impbs": "Get the IP-MAC-port bindings (IMPB) learned by DHCP snooping on a switch",
}


def load_spec() -> dict:
    import yaml  # only needed to generate

    if not CACHE.exists():
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(SPEC_URL, timeout=120) as response:
            CACHE.write_bytes(response.read())
    return yaml.safe_load(CACHE.read_text(encoding="utf-8"))


def short(text: str | None, limit: int = TEXT_MAX) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "…"


# What the specification adds to every description: the role needed and the
# error codes (the controller answers an error in words anyway).
PERMISSIONS = re.compile(r"(The interface|This interface|This API) requires (one of )?the permissions?\b.*?"
                         r"(?=The possible error code|$)", re.IGNORECASE)
ERROR_CODES = re.compile(r"The possible error codes? for the interface\b.*$", re.IGNORECASE)
DEPRECATED = re.compile(r"This interface ha[sd] been deprecated\.?", re.IGNORECASE)
REPLACED_BY = re.compile(r"Please use the following interfaces? instead: *(.*?)\.?(?= *(?:This interface ha|$))",
                         re.IGNORECASE)
FILLER = re.compile(r" with the given (omadacId(,| and) siteId|Omada ID and Site ID|params|parameters)\b|\(Pagination\)",
                    re.IGNORECASE)
PRO_ONLY = re.compile(r"applies to the Omada Pro only", re.IGNORECASE)


def same(a: str, b: str) -> bool:
    return re.sub(r"\W+", "", a).lower() == re.sub(r"\W+", "", b).lower()


def describe(summary: str, text: str | None, read: bool = True,
             fixed: bool = False) -> tuple[str, str | None]:
    """The description of an operation without the boilerplate of the
    specification, and what replaces the operation when it is deprecated
    ("" when the specification does not say; None: not deprecated)."""
    summary = summary.rstrip(". ")
    raw = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(text or ""))).strip()
    details = PERMISSIONS.sub("", ERROR_CODES.sub("", raw)).strip()
    replaced = None
    if DEPRECATED.search(details):
        match = REPLACED_BY.search(details)
        replaced = match.group(1).strip(" .") if match else ""
        details = DEPRECATED.sub("", REPLACED_BY.sub("", details)).strip()
    details = re.sub(r" +([.,])", r"\1", FILLER.sub("", details)).strip(" .")
    # A summary of ours, or the text of the matching read on a change.
    if fixed or (not read and details.lower().startswith("get ")):
        details = ""
    if details.lower().startswith(summary.lower()):  # "Get X. Get X of the site."
        rest = details[len(summary):]
        if not rest.strip(" .") or rest.lstrip().startswith("."):
            details = rest.strip(" .")
        else:
            summary, details = details.rstrip(". "), ""
    if same(details, summary):
        details = ""
    out = summary + "."
    if details:
        out += " " + details.rstrip(". ") + "."
    if PRO_ONLY.search(raw):
        out += " Omada Pro controllers only."
    return out, replaced


def note_deprecated(tools: list[dict], replaced: dict[str, str], operation_ids: dict[str, str]) -> None:
    """Say which tools are deprecated, and the tool to prefer when the bundle
    has it. They stay: older controllers only have them, and most of their
    replacements are newer versions left out by build()."""
    for tool in tools:
        if tool["name"] not in replaced:
            continue
        wanted = replaced[tool["name"]]
        found = [t["name"] for t in tools if t["name"] not in replaced and (same(t["title"], wanted) or operation_ids[t["name"]] == wanted)]
        tool["description"] += (f" Deprecated by TP-Link: prefer {found[0]}." if found else
                                " Deprecated by TP-Link but still the tool to use here: this bundle has no replacement.")


def snake(name: str) -> str:
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.replace("-", "_"))
    return re.sub(r"_+", "_", re.sub(r"\W", "_", name)).strip("_").lower()


class Resolver:
    """Inline the $ref of a schema, with a depth limit, short texts."""

    def __init__(self, spec: dict) -> None:
        self.schemas = spec.get("components", {}).get("schemas", {})

    def resolve(self, node, depth: int = 0, seen: tuple = ()):
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            if name in seen or depth > 5:
                return {"type": "object", "description": short(f"{name} (see the API documentation)")}
            return self.resolve(self.schemas.get(name, {}), depth + 1, seen + (name,))
        out = {}
        for key, value in node.items():
            if key in ("example", "examples", "xml", "externalDocs", "title", "readOnly", "writeOnly", "deprecated"):
                continue
            if key == "description":
                out[key] = short(value)
            elif key == "properties":
                out[key] = {k: self.resolve(v, depth + 1, seen) for k, v in value.items()}
            elif key in ("items", "additionalProperties") and isinstance(value, dict):
                out[key] = self.resolve(value, depth + 1, seen)
            elif key in ("allOf", "oneOf", "anyOf"):
                out[key] = [self.resolve(v, depth + 1, seen) for v in value]
            elif key in ("type", "enum", "required", "format", "minimum", "maximum", "minLength", "maxLength",
                         "minItems", "maxItems", "pattern", "default"):
                out[key] = value
        return out


def operations(spec: dict, tags: list[str]):
    for path, ops in spec["paths"].items():
        if "/msp/" in path or "sitetemplates" in path or not path.startswith("/openapi/"):
            continue
        for method, op in ops.items():
            if method not in ("get", "post", "put", "patch", "delete") or not isinstance(op, dict):
                continue
            if (op.get("tags") or [""])[0] in tags:
                yield path, method.upper(), op


def build(family: str, spec: dict) -> list[dict]:
    resolver = Resolver(spec)
    tags = FAMILIES[family]["tags"]
    extra = FAMILIES[family].get("exclude")
    raw = []
    replaced: dict[str, str] = {}
    operation_ids: dict[str, str] = {}
    for path, method, op in operations(spec, tags):
        match = re.match(r"^/openapi/(v\d)/\{omadacId\}(/.*)$", path)
        if not match or EXCLUDE.search(match.group(2)):
            continue
        if extra and re.search(extra, match.group(2)):
            continue
        raw.append((match.group(1), match.group(2), method, op))
    # The oldest version of a path answers the most controllers: drop a
    # newer version of the same method and path.
    have = {(rel, method) for version, rel, method, _ in raw if version == "v1"}
    tools, names = [], set()
    for version, rel, method, op in sorted(raw, key=lambda r: (r[1], r[2], r[0])):
        if version != "v1" and (rel, method) in have:
            continue
        summary = short(op.get("summary") or op.get("operationId") or rel)
        read = method == "GET" or (method == "POST" and bool(READ_POST.match(summary)))
        name = snake(op.get("operationId") or f"{method}_{rel}")
        name = re.sub(r"_\d+$", "", re.sub(r"^get_grid_", "list_", name))[:56]
        if name in names:
            name = f"{name}_{version}"
        names.add(name)
        operation_ids[name] = str(op.get("operationId") or "")
        summary = FIXES.get(name, summary)
        path_params, query = [], {}
        for param in op.get("parameters") or []:
            where, pname = param.get("in"), param.get("name")
            if pname in ("omadacId",) or where not in ("path", "query"):
                continue
            schema = resolver.resolve(param.get("schema") or {"type": "string"})
            if param.get("description"):
                schema["description"] = short(param["description"])
            if where == "path":
                path_params.append(pname)
            else:
                query[pname] = {"schema": schema, "required": bool(param.get("required"))}
        body = None
        content = ((op.get("requestBody") or {}).get("content") or {})
        media = content.get("application/json") or next(iter(content.values()), None)
        if media and media.get("schema"):
            body = {"schema": resolver.resolve(media["schema"]),
                    "required": bool((op.get("requestBody") or {}).get("required"))}
        description, replacement = describe(summary, op.get("description"), read, fixed=name in FIXES)
        if replacement is not None:
            replaced[name] = replacement
        tools.append({
            "name": name, "title": short(summary.rstrip(". "), 80), "description": description,
            "method": method, "version": version, "path": rel,
            "pathParams": path_params, "query": query, "body": body,
            "read": read, "destructive": method == "DELETE" or bool(DESTRUCTIVE.search(summary)),
            "tag": (op.get("tags") or [""])[0],
        })
    note_deprecated(tools, replaced, operation_ids)
    return tools


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("family", nargs="?", choices=sorted(FAMILIES))
    parser.add_argument("--list", action="store_true", help="families and tool counts")
    args = parser.parse_args()
    spec = load_spec()
    families = sorted(FAMILIES) if args.list or not args.family else [args.family]
    for family in families:
        tools = build(family, spec)
        reads = sum(t["read"] for t in tools)
        print(f"{family}: {len(tools)} tools ({reads} reads, {len(tools) - reads} writes)")
        if args.list:
            continue
        target = ROOT / "bundles" / family / "server" / "tools.json"
        target.write_text(json.dumps({"source": SPEC_URL, "tools": tools}, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
        print(f"  {target.relative_to(ROOT)}: {target.stat().st_size // 1024} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
