"""Synthetic AX shapes, no app launches, settings or input."""

import hashlib
from unittest.mock import AsyncMock

import pytest

from kirabridge.app_controls.goals import buffer_size, verify
from kirabridge.app_controls.profiles import LOGIC_DE, LOGIC_EN, TEXTEDIT
from kirabridge.app_controls.resolver import Resolver, Unresolved

pytestmark = pytest.mark.asyncio


def row(key, role, parent=None, title="", **attrs):
    return dict(
        element_token=key,
        revision=key,
        parent_token=parent,
        role=role,
        title=title,
        title_truncated=False,
        secure_value_redacted=False,
        children_truncated=False,
        **attrs,
    )


@pytest.mark.parametrize("name", ["Settings…", "Preferences", "Einstellungen"])
async def test_navigation_is_one_explicit_press_not_a_result(name):
    ax = Resolver(AsyncMock(return_value={"state": "completed"}))
    ax.profile = LOGIC_DE if name == "Einstellungen" else LOGIC_EN
    ax.target = {"pid": 42, "expected_started_at": 1.0}
    ax.worker = {"helper_pid": 3, "worker_generation": "uuid"}
    item = row("target", "AXMenuItem", title="Audio …", enabled=True, actions=["AXPress"])
    ax.children = AsyncMock(
        side_effect=[
            [row("bar", "AXMenuBar")],
            [row("app", "AXMenuBarItem", title="Logic\xa0Pro")],
            [row("menu", "AXMenu")],
            [row("settings", "AXMenuItem", title=name)],
            [row("submenu", "AXMenu")],
            [row("other", "AXMenuItem", title="Audio MIDI"), item],
        ]
    )
    ax.inspect = AsyncMock(return_value={"element": item})
    assert await ax.press_audio() is None
    with pytest.raises(Unresolved, match="navigation_unavailable"):
        await ax.press_audio()
    ax.call.assert_awaited_once()
    request = ax.call.await_args.args[1]["request"]
    assert request["operation"] == "accessibility.action"
    assert request["arguments"]["expected_revision"] == item["revision"]
    assert request["arguments"]["element_token"] == "target"


def logic_nodes():
    nodes = {
        "group": row("group", "AXTabGroup"),
        "tab": row("tab", "AXRadioButton", "group", "Devices", value=1),
        "box": row("box", "AXGroup", "group"),
        "label": row(
            "label", "AXStaticText", "box", "I/O  Buffer Size :", position=[10, 20], size=[80, 20]
        ),
    }
    for i in reversed(range(8)):
        key = str(i)
        nodes[key] = row(key, "AXPopUpButton", "box", position=[100, i * 25 - 5], size=[80, 20])
    return nodes


@pytest.mark.parametrize(
    "case,reason",
    [
        ("normal", None),
        ("wrong_language", "not_found"),
        ("moved", "not_found"),
        ("second_popup", "ambiguous"),
        ("second_label", "ambiguous"),
        ("second_tab", "ambiguous"),
        ("inactive", "wrong_tab"),
        ("geometry", "incomplete"),
    ],
)
async def test_logical_row_both_directions(case, reason):
    ax = Resolver(None)
    ax.profile = LOGIC_EN
    ax.text = AsyncMock(return_value="512 Samples")
    nodes = logic_nodes()
    if case == "wrong_language":
        nodes["label"]["title"] = "I/O-Puffergröße"
    if case == "moved":
        nodes["1"]["parent_token"] = "group"
    if case == "second_popup":
        nodes["2"]["position"] = [100, 21]
    if case == "second_label":
        nodes["other"] = dict(nodes["label"], title="Other", element_token="other")
    if case == "second_tab":
        nodes["other"] = row("other", "AXRadioButton", "group", "Other", value=1)
    if case == "inactive":
        nodes["tab"]["value"] = 0
    if case == "geometry":
        del nodes["2"]["position"]
    if reason:
        with pytest.raises(Unresolved, match=reason):
            await buffer_size(ax, nodes)
        ax.text.assert_not_called()
    else:
        _, result = await buffer_size(ax, nodes)
        assert result == {"samples": 512}
        ax.text.assert_awaited_once_with(nodes["1"])


async def test_cut_branch_continues_beyond_depth_32():
    ax = Resolver(None)
    rows = [row(str(i), "AXGroup", str(i - 1) if i else None) for i in range(33)]
    rows[-1].update(children_truncated=True, children_total=1)
    field = row("field", "AXTextArea")
    ax.inspect = AsyncMock(
        side_effect=[
            {"tree": {"nodes": rows, "complete": False, "node_count": 33}},
            {"tree": {"nodes": [field], "complete": True, "node_count": 1}},
        ]
    )
    ax.children = AsyncMock(return_value=[field])
    nodes = await ax.subtree(rows[0])
    assert nodes["field"]["parent_token"] == "32"
    ax.children.assert_awaited_once_with("32", "32")


async def test_text_continuation_pins_traversal_and_checks_digest():
    ax = Resolver(None)
    node = row("a", "AXTextArea", value_sha256=hashlib.sha256("Ä𝄞".encode()).hexdigest())
    first = dict(
        element=node,
        revision="paging",
        value="Ä",
        value_offset=0,
        value_eof=False,
        value_next_offset=1,
    )
    last = dict(element=node, revision="paging", value="𝄞", value_offset=1, value_eof=True)
    ax.inspect = AsyncMock(side_effect=[first, last, first, dict(last, value="x")])
    assert await ax.text(node) == "Ä𝄞"
    assert ax.inspect.await_args.kwargs["expected_revision"] == "paging"
    with pytest.raises(Unresolved, match="changed"):
        await ax.text(node)


async def test_identical_text_in_reparented_control_is_not_proof():
    ax = Resolver(None)
    ax.profile = TEXTEDIT
    window = row("w", "AXWindow", title="test.txt")
    ax.children = AsyncMock(return_value=[window])
    ax.text = AsyncMock(return_value="demo")
    ax.subtree = AsyncMock(
        side_effect=[
            {"w": window, k: row(k, "AXGroup", "w"), "f": row("f", "AXTextArea", k)}
            for k in ("before", "after")
        ]
    )
    with pytest.raises(Unresolved, match="changed"):
        await verify(ax, title="test.txt", expected="demo")


async def test_unsupported_build_rejected_before_ax(monkeypatch):
    ax = Resolver(None)
    ax.read = AsyncMock(
        return_value={"eof": True, "applications": [{"bundle_id": LOGIC_DE.bundle}]}
    )
    monkeypatch.setattr(
        "kirabridge.app_controls.resolver.version",
        lambda _: (LOGIC_DE.bundle, LOGIC_DE.version, "other"),
    )
    with pytest.raises(Unresolved, match="unsupported_version"):
        await ax.bind(LOGIC_DE)
    ax.read.assert_awaited_once()
