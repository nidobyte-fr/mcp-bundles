"""The clean-up of the MCP Registry hides dead versions only, and undoes itself."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import registry_cleanup as rc  # noqa: E402

NAME = "fr.nidobyte/demo"


class Registry:
    """A registry in memory. promotes: a deleted latest gives way to the next one."""

    def __init__(self, promotes):
        self.promotes = promotes
        self.status = {"1.0.0": "active", "1.1.0": "deprecated", "1.2.0": "active", "0.2.0": "active"}
        self.latest = "1.2.0"
        self.calls = []

    def set_status(self, _publisher, _name, version, status):
        self.calls.append((version, status))
        self.status[version] = status
        if self.promotes:
            alive = [v for v, s in self.status.items() if s != "deleted"]
            self.latest = max(alive, default=None)

    def versions(self):
        return [{"version": v, "status": s, "latest": v == self.latest, "url": f"https://x/{v}.mcpb"}
                for v, s in self.status.items()]

    def listed(self, _name):
        return self.latest if self.status[self.latest] != "deleted" else None


@pytest.fixture
def registry(monkeypatch, request):
    fake = Registry(request.param)
    monkeypatch.setattr(rc, "set_status", fake.set_status)
    monkeypatch.setattr(rc, "listed", fake.listed)
    monkeypatch.setattr(rc, "gone", lambda url: "/0.2.0" not in url)
    return fake


@pytest.mark.parametrize("registry", [True], indirect=True)
def test_dead_versions_are_hidden_latest_last(registry):
    dead = rc.to_hide(registry.versions(), "0.2.0")
    assert [v["version"] for v in dead] == ["1.0.0", "1.1.0", "1.2.0"]
    assert rc.clean("x", NAME, "0.2.0", dead, wait=0)
    assert registry.latest == "0.2.0"
    assert [v for v, s in registry.status.items() if s != "deleted"] == ["0.2.0"]


@pytest.mark.parametrize("registry", [False], indirect=True)
def test_everything_is_restored_if_the_new_version_does_not_show(registry):
    before = dict(registry.status)
    assert not rc.clean("x", NAME, "0.2.0", rc.to_hide(registry.versions(), "0.2.0"), wait=0)
    assert registry.status == before


@pytest.mark.parametrize("registry", [True], indirect=True)
def test_versions_with_a_file_are_kept(registry, monkeypatch):
    monkeypatch.setattr(rc, "gone", lambda url: False)
    assert rc.to_hide(registry.versions(), "0.2.0") == []
