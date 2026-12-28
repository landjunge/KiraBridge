"""Offline local sync markers. No access to the user's apps or databases."""

import datetime
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS desktop")
def test_only_new_successful_family_sync_markers_pulse(tmp_path):
    desktop = Path(__file__).resolve().parents[1] / "integrations/desktop"
    source = tmp_path / "main.swift"
    source.write_text("""
import Foundation
let home = URL(fileURLWithPath: CommandLine.arguments[1])
let end = Date(timeIntervalSince1970: 1800000000)
let products = FamilySyncActivity.completed(home: home, since: end.addingTimeInterval(-3),
    until: end, installed: Set(CommandLine.arguments.dropFirst(2)))
precondition(products.values.allSatisfy { $0 == end.addingTimeInterval(-1) })
print(products.keys.sorted().joined(separator: ","))
""")
    binary = tmp_path / "sync-test"
    subprocess.run(
        ["xcrun", "swiftc", source, desktop / "FamilySyncActivity.swift", "-o", binary], check=True
    )
    status = tmp_path / ".threaddesk/server-sync-private/test.status.json"
    database = tmp_path / ".tollgate/User/provider.db"
    status.parent.mkdir(parents=True)
    database.parent.mkdir(parents=True)

    def markers(state, seconds, failures=0, **extra):
        stamp = 1800000000 - seconds
        status.write_text(json.dumps(dict(state=state, config_id="fixture", **extra)))
        value = datetime.datetime.fromtimestamp(stamp, datetime.timezone.utc).isoformat(
            timespec="microseconds"
        )
        db = sqlite3.connect(database)
        db.execute(
            "CREATE TABLE IF NOT EXISTS sync_state(id PRIMARY KEY,last_ok_at,consecutive_failures)"
        )
        db.execute("INSERT OR REPLACE INTO sync_state VALUES (1,?,?)", (value, failures))
        db.commit()
        db.close()
        for file in (status, database):
            os.utime(file, (stamp, stamp))

    def observed(*apps):
        return subprocess.check_output([binary, tmp_path, *apps], text=True).strip()

    apps = ("threaddesk", "tollgate")
    assert not observed(*apps)
    markers("ready", 1)
    assert observed(*apps) == "threaddesk,tollgate"
    assert not observed()
    markers("ready", 10)
    assert not observed(*apps)
    markers("metadata_only", 1, failures=1)
    assert observed(*apps) == "threaddesk"
    markers("disconnected", 1)
    assert observed(*apps) == "tollgate"
    markers("ready", 1, failures=1, local_issues=["conflict"])
    assert not observed(*apps)
    assert list(database.parent.iterdir()) == [database]
