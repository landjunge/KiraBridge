import json
from pathlib import Path

import pytest

from kirabridge.logicgen import smf
from kirabridge.logicgen.plan import validate_plan

ROOT = Path(__file__).resolve().parents[2]


def normalized(name):
    data = json.loads((ROOT / "examples" / "logicgen" / name).read_text(encoding="utf-8"))
    data.setdefault("tempo_changes", []).append({"bar": 2, "bpm": 100})
    data["markers"].append({"bar": 2, "beat": 3, "name": "Schluss ä"})
    result = validate_plan(data, None, check_files=False)
    assert result.ok
    return result.normalized


@pytest.mark.parametrize("name", ["acceptance-horn-clarinet.json", "orchestra-16.json"])
def test_roundtrip_identical(tmp_path, name):
    song = normalized(name)
    path = smf.write_smf(song, tmp_path / "out.mid")
    back = smf.read_smf(path)
    assert back["format"] == 1 and back["ppq"] == 960
    assert back["name"] == song["project"]["name"]
    assert back["time_signatures"] == [
        {
            "tick": 0,
            "numerator": song["project"]["time_signature"][0],
            "denominator": song["project"]["time_signature"][1],
        }
    ]
    assert [m["name"] for m in back["markers"]] == [m["name"] for m in song["markers"]]
    assert smf.compare_with_plan(song, back) == []
    assert back["program_changes"] == []
    for track, got in zip(song["tracks"], back["tracks"], strict=True):
        assert got["name"] == track["name"]
        assert [n["channel"] for n in got["notes"]] == [track["midi_channel"]] * len(track["notes"])


def test_never_overwrites(tmp_path):
    song = normalized("acceptance-horn-clarinet.json")
    target = tmp_path / "x.mid"
    target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        smf.write_smf(song, target)
    assert target.read_bytes() == b"keep"


def test_compare_detects_velocity_change(tmp_path):
    song = normalized("acceptance-horn-clarinet.json")
    back = smf.read_smf(smf.build_smf(song))
    back["tracks"][0]["notes"][0]["velocity"] = 31
    assert any("Noten" in p for p in smf.compare_with_plan(song, back))


def test_reader_handles_running_status_and_repeated_pitch():
    # Typ 0, PPQ 96: zwei gleiche Noten direkt hintereinander, Running Status, Note-On vel 0 als Off
    body = bytes(
        [
            0x00,
            0x90,
            60,
            100,
            0x60,
            60,
            0,
            0x00,
            60,
            50,
            0x60,
            60,
            0,
            0x00,
            0xC0,
            5,
            0x00,
            0xFF,
            0x2F,
            0x00,
        ]
    )
    data = (
        b"MThd"
        + (6).to_bytes(4, "big")
        + (0).to_bytes(2, "big")
        + (1).to_bytes(2, "big")
        + (96).to_bytes(2, "big")
        + b"MTrk"
        + len(body).to_bytes(4, "big")
        + body
    )
    back = smf.read_smf(data)
    notes = back["tracks"][0]["notes"]
    assert [(n["tick"], n["length"], n["velocity"]) for n in notes] == [(0, 96, 100), (96, 96, 50)]
    assert back["program_changes"] == [{"track": 0, "tick": 192, "program": 5}]


def test_rejects_non_midi():
    with pytest.raises(smf.SMFError):
        smf.read_smf(b"RIFF....")
