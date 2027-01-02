"""The skills of skills/ only name tools and arguments that exist."""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INDEX = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["bundles"]
SKILLS = sorted(ROOT.glob("skills/*/SKILL.md"))
# A name of a tool: words joined by _ and starting with one of its verbs.
TOOL = re.compile(r"`((?:get|list|check|summarize|create|modify|update|delete|add|clear|batch|plan|apply|set)_[a-z0-9_]+)`"
                  r"(?: \((\w[\w-]*)\))?")


def parts(path):
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", path.read_text(encoding="utf-8"), re.S)
    assert match, "front matter missing"
    return dict(line.split(": ", 1) for line in match[1].splitlines()), match[2]


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_front_matter(path):
    head, body = parts(path)
    assert set(head) == {"name", "description"} and head["name"] == path.parent.name
    assert head["name"] in INDEX and 40 < len(head["description"]) <= 1024
    assert len(body) < 12000  # read whole by the assistant


@pytest.mark.parametrize("path", SKILLS, ids=lambda p: p.parent.name)
def test_tools_exist_where_the_skill_says(path):
    own = path.parent.name
    _, body = parts(path)
    found = TOOL.findall(body)
    assert found
    elsewhere = {name: server for name, server in found if server in INDEX}
    for name, _ in found:
        server = elsewhere.get(name, own)  # the server is given at least once
        assert name in {t["name"] for t in INDEX[server]}, f"{name} is not a tool of {server}"


def test_port_forwarding_and_reservation_arguments():
    tools = {t["name"]: t for t in json.loads(
        (ROOT / "bundles/omada-network/server/tools.json").read_text(encoding="utf-8"))["tools"]}
    rule = tools["create_port_forwarding"]["body"]["schema"]["properties"]
    assert {"status", "externalPort", "forwardIp", "forwardPort", "protocol", "from", "limitedAddresses", "dMZ",
            "interfaceWanPortId"} <= set(rule)
    assert "1: TCP" in rule["protocol"]["description"] and "1: limited" in rule["from"]["description"]
    lease = tools["create_dhcp_reservation"]["body"]["schema"]["properties"]
    assert {"mac", "netId", "ip", "description", "status", "confirmConflict"} <= set(lease)
    assert "searchKey" in tools["get_dhcp_reservation_grid"]["query"]
