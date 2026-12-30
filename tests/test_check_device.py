"""Tests for scripts/check_device.py, against the fake devices."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(Path(__file__).parent))

import check_device as cd  # noqa: E402
from test_omada_mcp import FakeController  # noqa: E402


@pytest.fixture
def controller():
    fake = FakeController()
    yield fake
    fake.close()


def run(bundle, tmp_path, *args, **settings):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OMADA_", "OVH_", "SYNOLOGY_"))}
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "check_device.py"), bundle, "--no-input",
                           "--out", str(tmp_path), "--timeout", "30", *args], capture_output=True, text=True,
                          env={**env, **settings}, timeout=170)


def tool(name, required=(), **properties):
    return {"name": name, "inputSchema": {"properties": properties, "required": list(required)}}


def op(name, path):
    return {"name": name, "path": path, "method": "GET"}


@pytest.mark.parametrize("bundle", ["omada", "omada-network"])
def test_every_read_tool_is_reported_and_nothing_is_changed(controller, tmp_path, bundle):
    # OMADA_ALLOW_WRITE is overridden: the check never turns changes on.
    done = run(bundle, tmp_path, OMADA_URL=controller.url, OMADA_CLIENT_ID="cid", OMADA_CLIENT_SECRET="secret",
               OMADA_ALLOW_WRITE="true")
    assert done.returncode == 0, done.stdout + done.stderr
    (path,) = tmp_path.glob("*.md")
    text = path.read_text(encoding="utf-8")
    index = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["bundles"][bundle]
    for entry in index:
        assert (f"- `{entry['name']}`" in text) is entry["read"], entry["name"]
    assert "secret" not in text and "127.0.0.1" not in text


def test_a_device_out_of_reach_stops_the_check(tmp_path):
    done = run("omada-network", tmp_path, OMADA_URL="http://127.0.0.1:9", OMADA_CLIENT_ID="c", OMADA_CLIENT_SECRET="s")
    assert done.returncode == 2 and "Stopped early" in done.stdout
    assert done.stdout.count("error ") == 1  # not repeated for every tool


def test_wrong_credentials_are_tried_once(controller, tmp_path):
    """Repeated failed sign-ins can get the computer blocked by the device."""
    done = run("omada", tmp_path, OMADA_URL=controller.url, OMADA_CLIENT_ID="wrong", OMADA_CLIENT_SECRET="wrong")
    assert done.returncode == 2 and "[2/" not in done.stdout


def test_a_missing_setting_is_named(tmp_path):
    done = run("omada-network", tmp_path)
    assert done.returncode == 2 and "OMADA_URL" in done.stderr


def test_ids_come_from_the_lists_with_their_parents():
    find = cd.Arguments("x", [op("list_zone", "/zone"), op("list_record", "/zone/{zoneName}/record"),
                              op("get_record", "/zone/{zoneName}/record/{id}")])
    text = {"type": "string"}
    zones, records = tool("list_zone"), tool("list_record", zoneName=text)
    record = tool("get_record", ["id"], zoneName=text, id=text)
    assert [t["name"] for t in find.order([record, records, zones])] == ["list_zone", "list_record", "get_record"]
    assert find.find(record) == ({}, ["id"])  # nothing read yet
    find.answers["list_zone"], find.used["list_zone"] = ["a.example", "b.example"], {}
    assert find.find(records) == ({"zoneName": "a.example"}, [])
    # The record was listed in b.example: its zone is the one to use.
    find.answers["list_record"], find.used["list_record"] = [42], {"zoneName": "b.example"}
    assert find.find(record) == ({"id": 42, "zoneName": "b.example"}, [])


def test_other_arguments():
    find = cd.Arguments("x", [op("list_network", "/n")], now=1_000_000)
    args = {"vlan": {"type": "integer"}, "start": {"type": "integer"}, "kind": {"enum": ["a", "b"]}, "body": {},
            "pageSize": {"type": "integer"}}
    assert find.find(tool("t", ["vlan", "start", "kind", "body"], **args)) == (
        {"start": 1_000_000 - 86400, "kind": "a", "pageSize": 10}, ["vlan", "body"])
    find.answers["list_network"] = {"data": [{"id": "n1", "vlan": 20}]}
    assert find.find(tool("t", ["vlan"], **args))[0]["vlan"] == 20


def test_fields_of_items():
    assert cd.field({"id": "n1", "name": "LAN"}, "networkId") == "n1"
    assert cd.field({"networkId": "n2", "id": "x"}, "networkId") == "n2"
    assert cd.field({"mac": "AA"}, "gatewayMac") == "AA"
    assert cd.field({"id": "<hidden>"}, "id") is None
    assert cd.items({"totalRows": 1, "data": [{"id": 1}]}) == [{"id": 1}]


def test_statuses():
    assert cd.classify(False, '{"a":1}') == cd.OK
    assert cd.classify(False, "[]") == cd.classify(False, '{"totalRows":0,"currentPage":1}') == cd.EMPTY
    assert cd.classify(True, "HTTP 404 Not Found (this controller version may not have this operation)") == cd.ABSENT
    assert cd.classify(True, "HTTP 405 Method Not Allowed") == cd.ABSENT
    assert cd.classify(True, "HTTP 400 Bad Request") == cd.classify(True, "HTTP 4050") == cd.ERROR
    assert cd.classify(True, "unexpected error: 'x'") == cd.BUG
    assert cd.classify(True, "Gateway does not exist (-1)") == cd.ERROR


def test_errors_are_anonymous():
    clean = cd.cleaner({"OMADA_URL": "https://omada.home.example:8043", "OMADA_SITE": "My house"})
    text = clean("My house: omada.home.example 10.0.0.1 AA-BB-CC-DD-EE-FF me@home.example net-77", {"id": "net-77"})
    for private in ("My house", "home.example", "10.0.0.1", "AA-BB", "net-77"):
        assert private not in text


def test_only_what_is_missing_is_asked(monkeypatch):
    manifest = json.loads((ROOT / "bundles/synology/manifest.json").read_text(encoding="utf-8"))
    monkeypatch.setattr("builtins.input", lambda label: "" if "[" in label or "optional" in label else "someone")
    monkeypatch.setattr(cd.getpass, "getpass", lambda label: "pw")
    settings = cd.ask_settings(manifest, {"SYNOLOGY_URL": "https://nas", "SYNOLOGY_ALLOW_WRITE": "true"})
    assert settings["SYNOLOGY_URL"] == "https://nas" and settings["SYNOLOGY_USERNAME"] == "someone"
    assert settings["SYNOLOGY_PASSWORD"] == "pw" and settings["SYNOLOGY_VERIFY_SSL"] == "true"
    assert settings["SYNOLOGY_ALLOW_WRITE"] == "false"
