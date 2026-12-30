"""Pair visual and mask-driven, single-target tasks on public site headers in WebKit.

For each trial the page is already painted. Navigation, form submission, login and
third-party content are blocked. Only a trusted DOM click on the named target counts.
"""

import argparse
import json
import time
from pathlib import Path

from appatlas import schema, site, window_service
from benchmark_atlas_use import Panel, elapsed, normalized, summary, visual

from kirabridge.browser import finding, surface

CASES = {
    # site, catalog request, expected function, visible target
    "github": ("Öffne GitHub", "github.oeffnen", "Search or ask Copilot"),
    "kleinanzeigen": ("Suche bei Kleinanzeigen", "suche.schnaeppchen", "Finden"),
    "lapstore": ("Öffne LapStore", "lapstore.oeffnen", "Store"),
    "telegram": ("Öffne Telegram", "telegram.oeffnen", "FAQ"),
}


def capture(panel):
    current = panel.request("dom")
    view = {**current["view"], "zoom": 1}
    controls = surface.controls(current["rows"], view, lambda _: "", lambda _: False)
    return view, controls


def train(panel, website, label, atlas):
    if website == "kleinanzeigen":
        mask = site.load(website, atlas / "sites")["karten"]["start"]
        return mask, "atlas"
    view, controls = capture(panel)
    # Ephemeral test map only. Do not copy the header text or promote it to a site proof.
    return {
        "id": website,
        "version": 1,
        "darstellung": surface.layout(view),
        "elemente": [
            {k: e[k] for k in ("id", "art", "relativ", "html") if k in e}
            for e in controls
            if normalized(e["name"]) == normalized(label)
        ],
    }, "ephemeral"


def locate(panel, website, label, mask, row):
    request, action, _ = CASES[website]
    hits = finding.find(request)
    if not hits or hits[0]["website"] != website or hits[0]["id"] != action:
        row["reason"] = "catalog"
        return
    if website == "kleinanzeigen" and not any(
        m["sha256"] == schema.digest(mask) and m["karte"] == mask["id"] for m in hits[0]["masken"]
    ):
        row["reason"] = "stale_mask"
        return
    before = panel.request("windows")
    view, controls = capture(panel)
    after = panel.request("windows")
    if before != after:
        row["reason"] = "unstable_window"
        return
    (window,) = before["windows"]
    x, y, w, h = window_service.bounds(window["bounds"])
    if (
        window["owner_pid"] != panel.process.pid
        or window["on_screen"] is not True
        or (w, h) != (view["breite"], view["hoehe"])
        or len(before["displays"]) < 1
    ):
        row["reason"] = "window"
        return
    # Compare one header anchor, not a whole logged-in page with the anonymous header.
    anchors = [
        e for e in mask["elemente"] if website != "kleinanzeigen" or e["id"] == "knopf.finden"
    ]
    pairs = surface.pairs({"elemente": anchors}, controls)
    if (
        len(pairs) != 1
        or len([e for e in controls if normalized(e["name"]) == normalized(label)]) != 1
    ):
        row["reason"] = "ambiguous_or_missing"
        return
    source, control = pairs[0]
    if normalized(control["name"]) != normalized(label) or (
        source.get("html") and source["html"] != control.get("html")
    ):
        row["reason"] = "different_target"
        return
    # A borderless private WKWebView fills its whole content frame at zoom 1.
    rect = {"x": x, "y": y, "breite": w, "hoehe": h}
    view["fenster"] = rect
    screen = surface.on_screen(view, rect)
    point = surface.place(control, view, screen).get("bildschirm")
    if (
        point
        and len(
            [
                d
                for d in before["displays"]
                if window_service.contains(window_service.bounds(d["bounds"]), point)
            ]
        )
        == 1
    ):
        return point
    row["reason"] = "offscreen"


def trial(panel, website, mask, method, layout, label):
    row = dict(method=method, layout=layout, task=label, ok=False, wrong=False, attempted=False)
    start = time.perf_counter_ns()
    try:
        center = (
            visual(panel, label.split()[0], row)
            if method == "vision"
            else locate(panel, website, label, mask, row)
        )
        row["point_ms"] = elapsed(start)
        if center is None:
            row.setdefault("reason", "no_unique_text")
            return row
        reply = panel.request("click", center=center)
        row["clicks"] = reply["clicks"]
        row["attempted"] = True
        row["ok"] = (
            reply["clicks"] == 1
            and reply["trusted"] is True
            and normalized(reply["selected"]) == normalized(label)
        )
        row["wrong"] = bool(reply["clicks"] and not row["ok"])
        if not row["ok"]:
            row["reason"] = "wrong_or_missing_event"
    except RuntimeError as error:
        row["reason"] = str(error)
    finally:
        row["ms"] = elapsed(start)
    return row


def compare(args):
    results = {}
    with Panel(args.binary) as panel:
        for website in args.sites or list(CASES):
            group = results[website] = {"trials": []}
            try:
                start = time.perf_counter_ns()
                panel.request("load", site=website)
                group["load_ms"] = elapsed(start)
                start = time.perf_counter_ns()
                label = CASES[website][2]
                mask, kind = train(panel, website, label, args.atlas)
                group.update(mask=kind, setup_ms=elapsed(start), goal=label)
                for layout in range(4):
                    for method in ["mask", "vision"] if layout % 2 == 0 else ["vision", "mask"]:
                        panel.request("reset", layout=layout)
                        group["trials"].append(trial(panel, website, mask, method, layout, label))
            except RuntimeError as error:
                group["blocked"] = str(error)
            group["summary"] = summary(group["trials"])
    return {"sites": results, "closed": panel.closed, "retries": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("binary", type=Path)
    parser.add_argument("sites", nargs="*")
    print(json.dumps(compare(parser.parse_args()), indent=2))
