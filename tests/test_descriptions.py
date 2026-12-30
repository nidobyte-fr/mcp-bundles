"""Quality of the texts an assistant reads to choose a tool and fill it in
(GUIDELINES.md, section 3), for every bundle, written by hand or generated."""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import gen_omada  # noqa: E402
import gen_ovh  # noqa: E402

# Kept up to date by scripts/build.py --check: what the bundles really list.
BUNDLES = json.loads((ROOT / "tools.json").read_text(encoding="utf-8"))["bundles"]
GENERATED = sorted(ROOT.glob("bundles/*/server/tools.json"))
BOILERPLATE = re.compile(r"requires (one of )?the permissions?|possible error codes?|given omadacId"
                         r"|this object properties|please use the following interface", re.IGNORECASE)


def words(text):
    return re.sub(r"\W+", " ", text).strip().lower()


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_descriptions_say_what_the_tool_does(name):
    wrong = []
    for tool in BUNDLES[name]:
        text = tool["description"]
        first, _, second = text.partition(". ")
        if len(text) < 8:
            wrong.append(f"{tool['name']}: too short: {text!r}")
        if "…" in text:
            wrong.append(f"{tool['name']}: cut")
        if BOILERPLATE.search(text):
            wrong.append(f"{tool['name']}: boilerplate of the specification")
        if second and words(second).startswith(words(first) + " "):
            wrong.append(f"{tool['name']}: says the same thing twice")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize("name", sorted(BUNDLES))
def test_no_two_tools_have_the_same_description(name):
    seen, wrong = {}, []
    for tool in BUNDLES[name]:
        other = seen.setdefault(words(tool["description"]), tool["name"])
        if other != tool["name"]:
            wrong.append(f"{other} and {tool['name']}")
    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize("path", GENERATED, ids=lambda p: p.parents[1].name)
def test_argument_texts_are_whole(path):
    """A cut text can hide the value, or the rule, that matters."""
    for tool in json.loads(path.read_text(encoding="utf-8"))["tools"]:
        assert "…" not in json.dumps([tool["query"], tool["body"], tool.get("bodyFields")], ensure_ascii=False), tool["name"]


@pytest.mark.parametrize("path", GENERATED, ids=lambda p: p.parents[1].name)
def test_a_deprecated_tool_names_a_tool_that_exists(path):
    tools = json.loads(path.read_text(encoding="utf-8"))["tools"]
    names = {t["name"] for t in tools}
    for tool in tools:
        if "Deprecated by" in tool["description"]:
            match = re.search(r"prefer (\w+)\.", tool["description"])
            assert (match and match[1] in names - {tool["name"]}) or "still the tool to use" in tool["description"]


def test_omada_boilerplate_is_removed():
    tail = (" The interface requires one of the permissions: Site Settings Manager Modify The possible error code "
            "for the interface in the returned body is one of the following error codes: -1 - No.")
    assert gen_omada.describe("Get X", "Get X." + tail) == ("Get X.", None)
    assert gen_omada.describe("Get X", "Get X of the site with the given omadacId and siteId." + tail) == (
        "Get X of the site.", None)
    assert gen_omada.describe("Modify X", "Get X." + tail, read=False) == ("Modify X.", None)
    # What the text says before and after the boilerplate stays.
    assert gen_omada.describe("Modify WAN", "Modify WAN. The gateway reboots." + tail) == (
        "Modify WAN. The gateway reboots.", None)
    old = "Get X. This interface has been deprecated. Please use the following interfaces instead: Get Y V2."
    assert gen_omada.describe("Get X", old + tail) == ("Get X.", "Get Y V2")


def test_ovh_subject_comes_from_the_path():
    subject = gen_ovh.subject
    assert subject("/email/domain/{domain}/account/{accountName}/filter/{name}", "/email/domain") == "mailbox filter"
    assert subject("/hosting/web/{serviceName}/database/{name}/dump/{id}", "/hosting/web") == "database dump"
    assert subject("/email/domain/{domain}/task/filter/{id}", "/email/domain") == "filter task"
    assert subject("/hosting/web/{serviceName}", "/hosting/web") == "web hosting"
