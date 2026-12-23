"""Domain evidence from freshly resolved windows, never an action receipt."""

import hashlib
import re

from .media import duration
from .resolver import Unresolved, named, normalize, one


def beneath(nodes, node, token):
    parent = node["parent_token"]
    while parent is not None:
        if parent == token:
            return True
        parent = nodes[parent]["parent_token"]
    return False


def same_row(label, control):
    if any(not n.get("size") or not n.get("position") for n in (label, control)):
        raise Unresolved("incomplete")
    x, y = label["position"]
    w, h = label["size"]
    left, top = control["position"]
    width, height = control["size"]
    if min(w, h, width, height) <= 0:
        raise Unresolved("incomplete")
    overlap = min(y + h, top + height) - max(y, top)
    return x + w <= left and overlap >= min(h, height) / 2


async def buffer_size(ax, nodes):
    profile = ax.profile
    tab = one(named(nodes.values(), "AXRadioButton", (profile.tab,)))
    group = tab["parent_token"]
    if (
        not group
        or nodes[group]["role"] != "AXTabGroup"
        or tab.get("value", tab.get("selected")) != 1
    ):
        raise Unresolved("wrong_tab")
    scope = [n for n in nodes.values() if beneath(nodes, n, group)]
    active = one(
        n
        for n in named(scope, "AXRadioButton")
        if n["parent_token"] == group and n.get("value", n.get("selected")) == 1
    )
    if active != tab:
        raise Unresolved("wrong_tab")
    labels = []
    for node in named(scope, "AXStaticText"):
        if node.get("title_truncated"):
            raise Unresolved("incomplete")
        text = await ax.text(node) if "value_sha256" in node else node["title"]
        if normalize(text) == normalize(profile.label):
            labels.append(node)
    label = one(labels)
    siblings = [n for n in scope if n["parent_token"] == label["parent_token"]]
    popup = one(n for n in named(siblings, "AXPopUpButton") if same_row(label, n))
    one(n for n in named(siblings, "AXStaticText") if same_row(n, popup))
    value = await ax.text(popup)
    match = re.fullmatch(r"([1-9][0-9]{0,8})(?:\s+Samples)?", value.strip())
    if not match:
        raise Unresolved("invalid_value")
    return [tab, label, popup], {"samples": int(match[1])}


async def document(ax, nodes, expected):
    field = one(named(nodes.values(), "AXTextArea"))
    text = await ax.text(field)
    if text != expected:
        raise Unresolved("mismatch")
    return [field], {"sha256": hashlib.sha256(text.encode()).hexdigest()}


async def observe(ax, title=None, expected=None):
    profile = ax.profile
    if profile.goal in ("document.text", "media.duration"):
        if not title or expected is None:
            raise Unresolved("missing_document")
        # A filename is literal, unlike localized menu labels.
        windows = list(named(await ax.children(), "AXWindow"))
        window = one(w for w in windows if w["title"] == title and not w["title_truncated"])
    elif profile.goal == "audio.ioBufferSize":
        window = one(named(await ax.children(), "AXWindow", profile.windows))
    else:
        raise Unresolved("unsupported_goal")
    nodes = await ax.subtree(window)
    if profile.goal == "document.text":
        controls, evidence = await document(ax, nodes, expected)
    elif profile.goal == "media.duration":
        controls, evidence = await duration(ax, nodes, expected)
    else:
        controls, evidence = await buffer_size(ax, nodes)
    identity = {}
    for control in controls:
        key = control["element_token"]
        while key is not None:
            node = nodes[key]
            identity[key] = (node["parent_token"], node["revision"])
            key = node["parent_token"]
    return identity, evidence


async def verify(ax, **context):
    first = await observe(ax, **context)
    second = await observe(ax, **context)
    if first != second:
        raise Unresolved("changed")
    profile = ax.profile
    return {
        "status": "verified",
        "goal": profile.goal,
        "bundle": profile.bundle,
        "version": ax.version,
        "build": ax.build,
        "reference_build": ax.reference_build,
        "profile": profile.revision,
        "language": profile.language,
        "observations": 2,
        **second[1],
    }
