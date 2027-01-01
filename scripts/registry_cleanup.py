#!/usr/bin/env python3
"""Hide from the MCP Registry the bundle versions whose file no longer exists.

The registry never erases a version, but it can mark it "deleted": it then
leaves the listings, and can be restored at any time. This applies to versions
of our bundles that are still active, whose .mcpb answers 404. The version of
catalog.json is never touched.

    python3 scripts/registry_cleanup.py            show what would change (reads only)
    python3 scripts/registry_cleanup.py --apply    hide them, one bundle at a time

With --apply, mcp-publisher must be logged in and given by --publisher. The
version the registry presents as the latest is hidden last, then the registry
must present the one of catalog.json. If it does not, the versions of that
bundle are restored and the run stops: the other bundles stay as they were.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from registry import REGISTRY, registry_entries

OFFICIAL = "io.modelcontextprotocol.registry/official"
MESSAGE = "Replaced by the 0.x versions; this file is no longer available."


def get(path: str) -> dict | None:
    try:
        with urllib.request.urlopen(REGISTRY + path, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise SystemExit(f"{path}: the registry answered HTTP {err.code}") from None


def versions(name: str) -> list[dict]:
    """Every version of a server, as {version, status, latest, url}."""
    answer = get(f"/v0.1/servers/{urllib.parse.quote(name, safe='')}/versions?include_deleted=true") or {}
    found = []
    for item in answer.get("servers") or []:
        official = (item.get("_meta") or {}).get(OFFICIAL) or {}
        packages = item["server"].get("packages") or [{}]
        found.append({
            "version": item["server"]["version"],
            "status": official.get("status"),
            "latest": bool(official.get("isLatest")),
            "url": packages[0].get("identifier"),
        })
    return found


def listed(name: str) -> str | None:
    """The version shown by a search on the registry site (None: not listed)."""
    answer = get(f"/v0.1/servers?version=latest&limit=100&search={urllib.parse.quote(name, safe='')}") or {}
    for item in answer.get("servers") or []:
        if item["server"]["name"] == name:
            return item["server"]["version"]
    return None


def gone(url: str) -> bool:
    """True only on a 404: a network problem must not hide a good version."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=30):
            return False
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return True
        raise SystemExit(f"{url}: HTTP {err.code}, nothing decided") from None


def to_hide(found: list[dict], current: str) -> list[dict]:
    """Active versions without a file, the latest one at the end."""
    dead = [v for v in found
            if v["status"] != "deleted" and v["version"] != current and v["url"] and gone(v["url"])]
    return sorted(dead, key=lambda v: v["latest"])


def set_status(publisher: str, name: str, version: str, status: str) -> None:
    command = [publisher, "status", "--status", status]
    if status == "deleted":
        command += ["--message", MESSAGE]
    subprocess.run([*command, name, version], check=True)


def clean(publisher: str, name: str, current: str, dead: list[dict], wait: float = 5) -> bool:
    done = []
    try:
        for v in dead:
            set_status(publisher, name, v["version"], "deleted")
            done.append(v)
        for _ in range(6):
            if listed(name) == current:
                return True
            time.sleep(wait)
        print(f"{name}: the registry shows {listed(name)} instead of {current}")
    except (subprocess.CalledProcessError, SystemExit) as err:
        print(f"{name}: {err}")
    for v in reversed(done):
        set_status(publisher, name, v["version"], v["status"])
    print(f"{name}: {len(done)} version(s) restored")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="change the registry")
    parser.add_argument("--publisher", default="./mcp-publisher", help="path of mcp-publisher")
    args = parser.parse_args()
    for server in registry_entries():
        name, current = server["name"], server["version"]
        found = versions(name)
        if not any(v["version"] == current and v["status"] == "active" for v in found):
            print(f"{name}: {current} is not active in the registry, left as it is")
            continue
        dead = to_hide(found, current)
        print(f"{name}: search shows {listed(name)}, catalog has {current}, "
              f"{len(dead)} version(s) without a file: {', '.join(v['version'] for v in dead) or 'none'}")
        if args.apply and dead and not clean(args.publisher, name, current, dead):
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
