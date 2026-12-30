"""Offline search benchmark. Point PYTHONPATH at either source revision, never a live catalog."""

import argparse
import json
import math
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from kirabridge.appcards import library, package, runtime, search
from kirabridge.browser import finding

# Fixed before measuring. No query responses or user data are kept by the index.
QUERIES = (
    "Finder Dateigröße",
    "Bitte im Finder eine Datei umbenennen",
    "Notizen nach einem Stichwort durchsuchen",
    "Kalender Termin anlegen",
    "How big is the file in Finder?",
    "Notizordner erstellen",
    "Erinnerung Fälligkeit ändern",
    "Logic Pro Spuren",
    "Audio in WAV umwandeln",
    "UnbekanntesProdukt Projekt öffnen",
)


def stats(samples):
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 3),
        "max_ms": round(ordered[-1], 3),
    }


def lookup(root, case):
    query = case["query"]
    if case["platform"] == "web":
        site = case.get("app")
        hits = finding.find(f"{site} {query}" if site else query)
        return [f"{h['website']}/{h['id']}" for h in hits]
    response = search.find(root, query, app=case.get("app"), catalog_only=True, limit=3)
    return [f"{h['card_id']}/{h['action_id']}" for h in response["results"]]


def evaluate(root, cases):
    details = []
    for case in cases:
        with patch.object(runtime, "host_platform", return_value=case["platform"]):
            start = time.perf_counter_ns()
            hits = lookup(root, case)
            elapsed = (time.perf_counter_ns() - start) / 1e6
        expected = case["expected"]
        rank = next((i + 1 for i, key in enumerate(hits) if key in expected), 0)
        details.append({**case, "actual": hits, "rank": rank, "ms": round(elapsed, 3)})
    positives = [d for d in details if d["expected"]]
    negatives = [d for d in details if not d["expected"]]
    return {
        "positive": len(positives),
        "top1": sum(d["rank"] == 1 for d in positives),
        "top3": sum(bool(d["rank"]) for d in positives),
        "negative": len(negatives),
        "abstained": sum(not d["actual"] for d in negatives),
        "details": details,
    }


def benchmark(root, rounds):
    with patch.object(runtime, "host_platform", return_value="macos"):
        start = time.perf_counter_ns()
        size = search.find(root, catalog_only=True)["total"]
        cold = (time.perf_counter_ns() - start) / 1e6
        samples = []
        for query in QUERIES * rounds:
            start = time.perf_counter_ns()
            search.find(root, query, catalog_only=True, limit=5)
            samples.append((time.perf_counter_ns() - start) / 1e6)
        return {"actions": size, "first_catalog_ms": round(cold, 3), "warm": stats(samples)}


def populate(atlas, root):
    # Synthetic load only. Same vocabulary with distinct action IDs, no receipt transfer.
    # Keep the real 1,166 actions and add four times that many in separate packages.
    for path in sorted((atlas / "dist/macos").glob("*.kbcard")):
        card = package.read(path)["card"]
        if " " in card["app"]["id"]:
            continue
        extra = {**card, "id": "scale." + card["id"], "version": 1}
        extra["actions"] = [
            {**a, "id": a["id"] + ".scale" + str(copy)}
            for copy in range(4)
            for a in card["actions"]
        ]
        library.add(root, package.build(extra))


def run(atlas, cases, rounds, delta=None):
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(runtime, "store", side_effect=lambda: Path(tmp)),
    ):
        root = Path(tmp)
        if delta:
            (root / "evolution.json").write_bytes(delta.read_bytes())
        for platform in ("macos", "windows"):
            library.add_source(root, atlas / "dist" / platform)
        normal = benchmark(root, rounds)
        web = []
        for path in sorted((atlas / "sites").glob("*/site.json")):
            site = json.loads(path.read_text(encoding="utf-8"))
            for f in site["funktionen"]:
                for sentence in f["probe"]["auftraege"]:
                    web.append(
                        {
                            "platform": "web",
                            "query": sentence,
                            "app": site["id"],
                            "expected": [site["id"] + "/" + f["id"]],
                        }
                    )
        finding.functions()
        quality = evaluate(root, cases)
        probes = evaluate(root, web)
        web_times = stats([x["ms"] for x in probes["details"]])
        populate(atlas, root)
        scale = benchmark(root, rounds)
        return {
            "normal": normal,
            "scaled": scale,
            "web_ms": web_times,
            "quality": quality,
            "web_probes": probes,
            "source_problems": len(search.sync(root)),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("atlas", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--rounds", default=10, type=int)
    parser.add_argument("--delta", type=Path, help="read-only robot improve discovery delta")
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                args.atlas.resolve(),
                json.loads(args.cases.read_text("utf-8")),
                args.rounds,
                args.delta,
            ),
            ensure_ascii=False,
            indent=2,
        )
    )
