"""Private, paired macOS trials. Never target a window outside the fixture process."""

import argparse
import asyncio
import json
import math
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from appatlas import schema, survey, window_service

from kirabridge.appcards import execute, library, runtime, search
from kirabridge.filesystem_manager import PathScope

TASKS = {
    "Flip horizontal": ("flip-horizontal", "-f", "horizontal"),
    "Flip vertical": ("flip-vertical", "-f", "vertical"),
    "Rotate 90": ("rotate-90", "-r", "90"),
    "Rotate 180": ("rotate-180", "-r", "180"),
}
APP = "org.example.AtlasFixture"


class Panel:
    def __init__(self, path):
        self.process = subprocess.Popen(
            [path.resolve()],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            encoding="utf-8",
            bufsize=1,
        )
        self.closed = False

    def request(self, op, **args):
        p = self.process
        p.stdin.write(json.dumps({"op": op, **args}) + "\n")
        p.stdin.flush()
        result = json.loads(p.stdout.readline())
        if "error" in result:
            raise RuntimeError(result["error"])
        return result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            self.closed = self.request("close").get("closed") is True
        finally:
            self.process.stdin.close()
            self.process.wait(timeout=10)
        if not self.closed:
            raise RuntimeError("Panel teardown unconfirmed")


def elapsed(start):
    return round((time.perf_counter_ns() - start) / 1e6, 3)


def summary(rows):
    result = {}
    for method in sorted({r["method"] for r in rows}):
        group = [r for r in rows if r["method"] == method]
        durations = sorted(r["ms"] for r in group if r["ok"])
        result[method] = {
            "n": len(group),
            "success": len(durations),
            "wrong": sum(r["wrong"] for r in group),
            "no_action": sum(not r["attempted"] for r in group),
            "p50_success_ms": round(statistics.median(durations), 3) if durations else None,
            "p95_success_ms": durations[math.ceil(0.95 * len(durations)) - 1]
            if durations
            else None,
            "all_ms": round(sum(r["ms"] for r in group), 3),
        }
    return result


def normalized(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def visual(panel, label, trial):
    result = panel.request("visual")
    for key in ("capture_ms", "ocr_ms"):
        trial[key] = round(result[key], 3)
    hits = [w for w in result["words"] if normalized(w["text"]) == normalized(label)]
    if len(hits) != 1:
        return None
    return hits[0]["center"]


def learn(panel):
    controls = panel.request("controls")
    return {
        "format": "kb-surface/1",
        "id": "test.panel",
        "version": 1,
        "flaeche": {"art": "fenster", "id": APP, "name": "Private test panel"},
        "zustand": "tools",
        "erfasst": "test",
        "darstellung": {
            "breite": controls["bounds"][2],
            "hoehe": controls["bounds"][3],
            "dpr": 2,
            "zoom": 1,
            "bildschirm": None,
        },
        "elemente": [
            dict(
                id=e["id"],
                art="knopf",
                name=e["id"],
                funktion="macos.sips/" + e["id"],
                wirkung="bedienen",
                relativ=e["relativ"],
            )
            for e in controls["elements"]
        ],
    }


def panel_center(panel, mask, action, *, prefix="macos.sips/", anchor=None):
    # This non-activating panel accepts only private NSEvents on its own event queue.
    # Measure geometry here. Production system input separately requires foreground focus.
    survey.controls(mask, APP, "fenster")
    anchors = [
        e
        for e in mask["elemente"]
        if e["funktion"] == prefix + action and (anchor is None or e["id"] == anchor)
    ]
    if len(anchors) != 1:
        return None
    before = panel.request("windows")
    read = panel.request("controls")
    after = panel.request("windows")
    if (
        read["app_id"] != APP
        or read["state"] != mask["zustand"]
        or read["pid"] != panel.process.pid
        or read["dialog"]
        or read["focused"]
    ):
        return None
    frame = window_service.frame(read, before)
    if (
        frame != window_service.frame(read, after)
        or frame[0] != read["bounds"]
        or before["displays"] != after["displays"]
    ):
        return None
    hits = [e for e in read["elements"] if e["id"] == anchors[0]["id"]]
    if len(hits) != 1 or not hits[0]["frei"] or not hits[0]["enabled"]:
        return None
    control = survey.project_relative(frame[0], hits[0]["relativ"])
    return window_service.geometry(control, before, after, frame[2])["center"]


async def progress(_):
    pass


async def trial(panel, mask, method, layout, label, root, source, expected, target):
    task, _, _ = TASKS[label]
    row = dict(method=method, layout=layout, task=task, ok=False, wrong=False, attempted=False)
    start = time.perf_counter_ns()
    try:
        if method == "vision":
            center = visual(panel, label, row)
        else:
            result = search.find(root, label, app="com.apple.sips", catalog_only=True, limit=2)
            if result["ambiguous"] or not result["results"]:
                return row
            action = result["results"][0]["action_id"]
            row["lookup_ms"] = elapsed(start)
            if method == "direct":
                if action not in {a for a, _, _ in TASKS.values()}:
                    return row
                args = execute.AppCardRunInput(
                    card_id="macos.sips",
                    action_id=action,
                    params={"source": str(source), "target": str(target)},
                )
                row.update(attempted=True, selected=action, wrong=action != task)
                reply = await execute.execute_appcard(
                    args, PathScope([str(source.parent)]), progress
                )
                row["card_status"] = reply.get("card_status")
                if not reply.get("success"):
                    return row
            else:
                center = panel_center(panel, mask, action)
        if method != "direct":
            if center is None:
                return row
            row.update(point_ms=elapsed(start), attempted=True)
            clicked = panel.request("click", center=center)
            selected = clicked["selected"]
            row.update(
                selected=selected,
                clicks=clicked["clicks"],
                wrong=clicked["clicks"] != 1 or selected != task,
            )
            args = [(op, arg) for name, op, arg in TASKS.values() if name == selected]
            if len(args) != 1 or clicked["clicks"] != 1:
                return row
            # Identical local application handler for both UI paths. No card for Vision.
            await asyncio.to_thread(
                subprocess.run,
                ["/usr/bin/sips", *args[0], str(source), "--out", str(target)],
                check=True,
                stdout=subprocess.DEVNULL,
                timeout=10,
            )
        from PIL import Image

        with Image.open(target) as im:
            row["ok"] = (
                not row["wrong"]
                and im.size == expected.size
                and im.convert("RGB").tobytes() == expected.tobytes()
            )
        return row
    finally:
        row["ms"] = elapsed(start)


async def compare(args):
    from PIL import Image

    rows = []
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work).resolve()
        source = folder / "test.png"
        # Deterministic asymmetric pattern, independent byte oracle for each operation.
        data = bytes((i * 37 + i // 43) % 256 for i in range(321 * 213 * 3))
        image = Image.frombytes("RGB", (321, 213), data)
        image.save(source)
        original = source.read_bytes()
        op = Image.Transpose
        oracle = [op.FLIP_LEFT_RIGHT, op.FLIP_TOP_BOTTOM, op.ROTATE_270, op.ROTATE_180]
        store = folder / "store"
        methods = ["mask", "vision", "direct"]
        with patch.object(runtime, "store", return_value=store), Panel(args.binary) as panel:
            start = time.perf_counter_ns()
            library.add_source(store, args.atlas / "dist/macos")
            size = search.find(store, catalog_only=True)["total"]
            catalog_ms = elapsed(start)
            panel.request("reset", layout=0)
            start = time.perf_counter_ns()
            mask = learn(panel)
            mask_ms = elapsed(start)
            for n in range(args.rounds):
                for i, label in enumerate(TASKS):
                    expected = image.transpose(oracle[i])
                    for j in range(len(methods)):
                        method = methods[(n + i + j) % len(methods)]
                        panel.request("reset", layout=n % 4)
                        target = folder / f"{len(rows)}.png"
                        row = await trial(
                            panel, mask, method, n % 4, label, store, source, expected, target
                        )
                        rows.append(row)
                        if source.read_bytes() != original:
                            raise RuntimeError("Source changed")
        return {
            "catalog_actions": size,
            "catalog_setup_ms": catalog_ms,
            "mask_setup_ms": mask_ms,
            "mask_digest": schema.digest(mask),
            "summary": summary(rows),
            "trials": rows,
            "closed": panel.closed,
            "source_unchanged": True,
            "retries": 0,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--rounds", default=4, type=int)
    print(json.dumps(asyncio.run(compare(parser.parse_args())), indent=2))
