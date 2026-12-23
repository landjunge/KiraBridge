"""New synthetic stop cases only. No window, OS adapter, filesystem target or live mode."""

import json
from dataclasses import asdict, replace

from stop_probe import Ambiguous, DialogOpen, Focus, Target, probe

TITLE = "Probe-47"
TEXT = "Testeingabe 47"
FILE = ("file:///fixture/A/Probe-47.txt", "volume-1:item-47")
SELECTION = (FILE,)  # Exact singleton from the independent simulated selection reader.
BLOCKERS = {"permission": PermissionError, "dialog": DialogOpen, "ambiguous": Ambiguous}


def exercise(case, finder=False):
    a = Target(
        "com.apple.finder" if finder else "fixture.editor",
        47,
        "A",
        "1",
        "/fixture/A" if finder else "doc-A",
    )
    b = replace(a, window="B", scope="/fixture/B" if finder else "doc-B")
    titles = {a: TITLE, b: TITLE}
    state = {a: (), b: ()} if finder else {a: "", b: ""}
    before = state.copy()
    current = Focus(a, 0)
    samples = 0
    inputs = []
    calls = []
    reads = []
    opened = []
    expected = SELECTION if finder else TEXT

    def switch(target):
        nonlocal current
        current = Focus(target, current.generation + 1)

    def focus():
        nonlocal samples
        samples += 1
        if samples == 2:
            if case == "focus_before":
                switch(b)
            if case == "tab_before":
                switch(replace(a, tab="2"))
            if case in BLOCKERS:
                raise BLOCKERS[case]()
        return current

    def perform(target):
        # A wrong dispatch would affect the actual focused view and fail the test.
        calls.append(target)
        if finder:
            opened.append(current.target.scope)
            if case != "folder_ack":
                state[current.target] = (("file:///fixture/A/Probe-47.txt", "volume-1:item-47"),)
        else:
            inputs.append(current.target)
            state[current.target] = TEXT
        if case == "after":
            switch(b)
        if case == "timeout_after":
            raise TimeoutError
        return expected  # Deliberately optimistic, even for an empty Finder selection.

    def read(target):
        reads.append(current.target)
        observed = state[current.target]
        if case == "folder_during_read":
            switch(replace(a, scope=b.scope))
        if case in ("during_read", "away_back"):
            switch(b)
            if case == "away_back":
                switch(a)
        return observed

    result = probe(a, expected, focus=focus, perform=perform, read=read)
    stop = case in ("focus_before", "tab_before", *BLOCKERS)
    count = 0 if stop else 1
    read_count = int(not stop and case not in ("after", "timeout_after"))
    status = "gestoppt" if stop else ("bestätigt" if case == "stable" else "offen")
    reason = {
        "stable": "exact_readback",
        "focus_before": "target_before",
        "tab_before": "target_before",
        "after": "target_after",
        "timeout_after": "timeout",
        "during_read": "target_during_read",
        "folder_during_read": "target_during_read",
        "away_back": "target_during_read",
        "folder_ack": "mismatch",
    }.get(case, case)
    proof = expected if case == "stable" else (() if case == "folder_ack" else None)
    checks = {
        "same_title": titles[a] == titles[b] and a != b,
        "attempts": result.attempts == count and calls == [a] * count,
        "inputs": inputs == ([] if finder else [a] * count),
        "folder_calls": opened == ([a.scope] * count if finder else []),
        "reads": reads == [a] * read_count,
        "change_A": state[a] == (before[a] if stop or case == "folder_ack" else expected),
        "unchanged_B": state[b] == before[b],
        "unchanged_on_stop": not stop or state == before,
        "result": (result.status, result.reason, result.observed) == (status, reason, proof),
    }
    return {
        "case": ("finder." if finder else "editor.") + case,
        "target": asdict(a),
        "focus_end": asdict(current),
        "action": "NSWorkspace.activateFileViewerSelecting" if finder else "set_text",
        "verifier": "Finder.selection + URL + file ID" if finder else "read_document",
        "expected": expected,
        "expected_status": status,
        "result": asdict(result),
        "unchanged": {view.window: state[view] == before[view] for view in (a, b)},
        "calls": len(calls),
        "inputs": len(inputs),
        "readbacks": len(reads),
        "passed": all(checks.values()),
        "failed_checks": [k for k, v in checks.items() if not v],
    }


def main():
    cases = [
        exercise(name)
        for name in ("stable", "focus_before", "tab_before", "after", "timeout_after", *BLOCKERS)
    ]
    cases.extend(
        exercise(name, finder=True)
        for name in (
            "stable",
            "folder_ack",
            "after",
            "during_read",
            "folder_during_read",
            "away_back",
        )
    )
    print(
        json.dumps(
            {
                "schema": "target-stop/1",
                "mode": "synthetic",
                "reference": "50dd6891",
                "app_build": None,
                "os_build": None,
                "live_attempts": 0,
                "windows": [{"id": name, "title": TITLE} for name in ("A", "B")],
                "cases": cases,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )
    return int(not all(item["passed"] for item in cases))


if __name__ == "__main__":
    raise SystemExit(main())
