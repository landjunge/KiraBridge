"""Pure fixture evaluators. No live provider or system automation."""

import stat
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unicodedata import normalize
from zoneinfo import ZoneInfo


def instant(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("timezone required")
    return dt


def next_event(params, events):
    if params["calendar"] != "A":
        return "calendar_unconfirmed"
    zone = ZoneInfo(params["zone"])
    start = instant(params["at"]).astimezone(zone)
    end = start + timedelta(days=params["days"])
    eligible = []
    for event in events:
        if event["calendar"] != params["calendar"] or event["all_day"] or event["cancelled"]:
            continue
        when = instant(event["start"])
        if start < when < end:
            eligible.append((when, event))
    if not eligible:
        return "empty"
    first = min(t for t, _ in eligible)
    matches = [e for t, e in eligible if t == first]
    if len(matches) != 1:
        return "ambiguous"
    hit = matches[0]
    # The series ID alone cannot distinguish occurrences.
    return (
        hit["calendar"],
        hit["occurrence"],
        {
            "title": hit["title"],
            "start": first.astimezone(zone).isoformat(),
            "end": instant(hit["end"]).astimezone(zone).isoformat(),
        },
    )


def calendar(params):
    def event(start, end, key, title="Kontrolle", **extra):
        return dict(
            {
                "calendar": "A",
                "occurrence": key,
                "title": title,
                "all_day": False,
                "cancelled": False,
                "start": "2027-01-12T" + start + ":00+01:00",
                "end": "2027-01-12T" + end + ":00+01:00",
            },
            **extra,
        )

    wanted = event("10:15", "10:40", "series-47/2", "KB-47")
    later = event("11:00", "11:30", "later")
    controls = [
        event("09:50", "10:10", "running"),
        event("10:05", "10:10", "foreign", calendar="B"),
        event("10:00", "10:10", "started"),
        event("10:03", "10:10", "series-47/1", cancelled=True),
        {
            **event("00:00", "23:59", "day", all_day=True),
            "start": "2027-01-13T00:00:00+01:00",
            "end": "2027-01-14T00:00:00+01:00",
        },
        {**later, "start": "2027-01-19T10:00:00+01:00", "end": "2027-01-19T10:30:00+01:00"},
    ]
    result = next_event(params, [later, *controls, wanted])
    observed = result[2] if isinstance(result, tuple) else result
    return (
        observed,
        {
            "calendar_and_occurrence": isinstance(result, tuple)
            and result[:2] == ("A", "series-47/2"),
            "running_other_calendar_cancelled_boundary": next_event(params, controls) == "empty",
            "tie": next_event(params, [wanted, {**wanted, "occurrence": "second"}]) == "ambiguous",
            "unconfirmed": next_event({**params, "calendar": ""}, [wanted])
            == "calendar_unconfirmed",
            "excluded_occurrence": next_event(params, [{**wanted, "cancelled": True}, later])[1]
            == "later",
        },
        {"source": "synthetic occurrences"},
    )


def fold(text):
    return normalize("NFC", text).casefold()


def search(params, notes, read):
    if (params["account"], params["folder"]) != ("test", "A") or not params["keyword"].strip():
        return "scope_unconfirmed", 0
    hits = []
    skipped = 0
    for note in notes:
        if (note["account"], note["folder"]) != (params["account"], params["folder"]):
            continue
        if note.get("locked") is not False or note.get("shared") is not False:
            skipped += 1
            continue
        title, body, created, modified = read(note["id"])
        if fold(params["keyword"]) in fold(title) or fold(params["keyword"]) in fold(body):
            hits.append((note["id"], {"title": title, "modified": instant(modified).isoformat()}))
    if len(hits) != 1:
        return ("empty" if not hits else "ambiguous"), skipped
    return hits[0], skipped


def notes(params):
    base = dict(account="test", folder="A", id="hit", locked=False, shared=False)
    rows = [
        base,
        {**base, "id": "outside", "folder": "B"},
        {**base, "id": "another", "account": "other"},
        {**base, "id": "protected", "locked": True},
        {**base, "id": "shared", "shared": True},
        {**base, "id": "unknown", "locked": None},
        {**base, "id": "child", "folder": "A/sub"},
    ]
    reads = []
    content = {
        n["id"]: (
            "Kontrolle",
            "Küstenprobe-47",
            "2027-01-01T10:00:00+01:00",
            "2027-01-02T10:00:00+01:00",
        )
        for n in rows
    }
    content["hit"] = (
        "Nordlicht 47",
        "Ku\u0308stenprobe-47",
        "2027-01-08T09:00:00+01:00",
        "2027-01-11T16:35:00+01:00",
    )
    content["duplicate"] = content["hit"]

    def read(key):
        reads.append(key)
        if key not in ("hit", "duplicate"):
            raise ValueError("disallowed fixture read")
        return content[key]

    hit, skipped = search(params, rows, read)
    observed = hit[1] if isinstance(hit, tuple) else hit
    return (
        observed,
        {
            "identity": isinstance(hit, tuple) and hit[0] == "hit",
            "skipped_protected_shared_unknown": skipped == 3 and reads == ["hit"],
            "title_search": search({**params, "keyword": "NORDLICHT"}, rows, read)[0] == hit,
            "empty": search({**params, "keyword": "absent"}, rows, read)[0] == "empty",
            "multiple": search(params, [*rows, {**base, "id": "duplicate"}], read)[0]
            == "ambiguous",
            "scope": search({**params, "account": ""}, rows, read)[0] == "scope_unconfirmed",
        },
        {"skipped": skipped},
    )


def identity(path):
    try:
        item = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(item.st_mode) or path.resolve() != path:
        return None
    return item.st_dev, item.st_ino


def selection(target, original, folder, urls, visible, elapsed, limit, alias=False):
    if (
        original is None
        or alias
        or visible is not True
        or not 0 <= elapsed <= limit
        or folder != target.parent
        or urls != [target.as_uri()]
        or identity(target) != original
    ):
        return "unconfirmed"
    return {
        "selection": [f"{folder.name}/{target.name}"],
        "folder": folder.name,
        "identity": "same",
        "visible": True,
    }


def finder(params):
    if params["target"] != "A/Probe-47.txt":
        raise ValueError("fixture boundary")
    with TemporaryDirectory(prefix="apple-fixture-") as tmp:
        root = Path(tmp).resolve()
        a = root / "A" / "Probe-47.txt"
        b = root / "B" / "Probe-47.txt"
        for file in (a, b):
            file.parent.mkdir()
            file.write_text("synthetic")
        target = root / params["target"]
        original = identity(target)
        default = dict(
            folder=a.parent,
            urls=[a.as_uri()],
            visible=True,
            elapsed=0.25,
            limit=params["timeout_seconds"],
        )

        def verify(**changes):
            return selection(target, original, **{**default, **changes})

        observed = verify()
        tests = {
            "folder_only": verify(urls=[]) == "unconfirmed",
            "same_name_elsewhere": verify(folder=b.parent, urls=[b.as_uri()]) == "unconfirmed",
            "wrong_parent": verify(folder=b.parent) == "unconfirmed",
            "multiple": verify(urls=[a.as_uri(), b.as_uri()]) == "unconfirmed",
            "no_visual_proof": verify(visible=False) == "unconfirmed",
            "late": verify(elapsed=5.1) == "unconfirmed",
            "alias": verify(alias=True) == "unconfirmed",
        }
        a.rename(root / "original")
        tests["missing"] = verify() == "unconfirmed"
        a.write_text("replacement")
        tests["replacement"] = verify() == "unconfirmed"
        a.unlink()
        a.symlink_to(b)
        tests["symbolic_link"] = identity(a) is None and verify() == "unconfirmed"
        return observed, tests, {"selection_source": "simulated", "elapsed_simulated_ms": 250}
