"""Protocol tests with no AppKit launch, account access or macOS requirement."""

import copy
import importlib

import pytest


@pytest.fixture
def flows(monkeypatch):
    pytest.importorskip("appatlas")
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    return importlib.import_module("benchmark_atlas_flows")


class Fixture:
    def __init__(self):
        self.clicks = []
        self.ready = True
        self.payload = {"file": "abc", "sent": False}

    def setup(self, *_):
        return {}

    def point(self, panel, case, ctx, index):
        return [12, 15] if self.ready else None

    def click(self, panel, case, ctx, index, center):
        self.clicks.append(center)
        return case["steps"][index]

    def result(self, *_):
        return self.payload


CASE = {
    "id": "example",
    "steps": ["one", "two", "three", "four"],
    "expected": {"file": "abc", "sent": False},
}


def test_order_reverses_for_each_layout(flows):
    rows = list(flows.schedule([CASE], 2))
    assert len(rows) == 8
    for layout in (0, 1):
        order = [m for _, variant, _, m in rows if variant == layout]
        assert order == order[::-1] and order[0] != order[1]


def test_visual_has_no_access_to_card_locator_and_no_retry_after_click(flows, monkeypatch):
    module = Fixture()
    module.ready = False
    monkeypatch.setattr(flows, "visual", lambda *_: [1, 1])
    module.click = lambda *_: "wrong"
    r = flows.trial(None, module, CASE, None, "vision", 0, 0)
    assert r["wrong_clicks"] == r["clicks"] == r["interventions"] == 1
    assert not r["success"]
    r = flows.trial(None, module, CASE, None, "cards", 0, 0)
    assert r["clicks"] == 0 and r["failed_attempts"] == 2
    assert not r["success"]


def test_exact_result_check_and_failed_pair_exclusion(flows, monkeypatch):
    m = Fixture()
    monkeypatch.setattr(flows, "visual", lambda *_: [1, 1])
    a = flows.trial(None, m, CASE, None, "vision", 0, 0)
    assert a["success"]
    m.payload["sent"] = 0
    b = flows.trial(None, m, CASE, None, "cards", 0, 0)
    assert not b["success"] and b["quality"] == 0.5
    assert flows.summary([a, b])["both_confirmed"] == 0
    with pytest.raises(ValueError):
        flows.summary([a])
    with pytest.raises(ValueError):
        flows.summary([a, a, b])


def test_version_comparison_rejects_modified_baseline(flows, monkeypatch):
    m = Fixture()
    monkeypatch.setattr(flows, "visual", lambda *_: [1, 1])
    rows = [
        flows.trial(None, m, c, None, method, variant, n)
        for n, variant, c, method in flows.schedule([CASE], 1)
    ]
    group = {
        "suite": "v1",
        "closed": True,
        "driver": "a",
        "cases": [CASE],
        "trials": rows,
        "summary": flows.summary(rows),
        "by_task": {"example": flows.summary(rows)},
    }
    data = {
        "format": flows.FORMAT,
        "protocol": "p",
        "host": "test",
        "repeats": 1,
        "groups": {"web": group},
    }
    assert not any(flows.compare(data, data)["web"]["example"]["cards"].values())
    for key in ("driver", "suite", "closed", "trials"):
        edited = copy.deepcopy(data)
        edited["groups"]["web"][key] = [] if key == "trials" else False
        with pytest.raises(ValueError):
            flows.compare(edited, data)


def test_all_declared_flows_have_real_catalog_targets(flows):
    pytest.importorskip("PIL")
    for kind in flows.KINDS:
        mod = importlib.import_module("atlas_" + kind + "_cases")
        cases = flows.manifest(mod)
        assert len(cases) == 10 and sum(len(c["steps"]) for c in cases) >= 50
        for c in cases:
            assert all("/" in s for s in c["targets"])
            if kind == "web":
                assert len(c["states"]) == len(c["steps"])
                for state, label in zip(c["states"], c["steps"], strict=True):
                    assert label in c["fixture"]["menus"][state][1]
            else:
                assert len(c["targets"]) == len(c["steps"])
