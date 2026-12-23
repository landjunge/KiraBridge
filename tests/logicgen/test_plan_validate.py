import copy
import json
from pathlib import Path

import pytest
from logicgen_plan_fakes import CLAR_CST, HORN_CST, FakeCatalog

from kirabridge.logicgen import plan as plan_mod
from kirabridge.logicgen.plan import (
    PlanFormatError,
    parse_length,
    parse_pitch,
    parse_position,
    validate_plan,
)

ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = ROOT / "examples" / "logicgen" / "acceptance-horn-clarinet.json"
ORCHESTRA = ROOT / "examples" / "logicgen" / "orchestra-16.json"


def acceptance():
    return json.loads(ACCEPTANCE.read_text(encoding="utf-8"))


def paths(result, level="error"):
    return {i.path for i in result.issues if i.level == level}


# -- Einzelwerte ------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("C4", 60),
        ("A4", 69),
        ("C-1", 0),
        ("G9", 127),
        ("F#3", 54),
        ("Bb2", 46),
        ("cb4", 59),
        (60, 60),
        ("E##4", 66),
    ],
)
def test_parse_pitch_scientific(text, expected):
    assert parse_pitch(text) == expected


def test_parse_pitch_logic_names_shift_one_octave():
    assert parse_pitch("C3", note_names="logic") == 60


@pytest.mark.parametrize("bad", ["H4", "C", "C10", 128, -1, True, 1.5, "60"])
def test_parse_pitch_rejects(bad):
    with pytest.raises(PlanFormatError):
        parse_pitch(bad, path="$.x")


def test_parse_position_bar_beat_tick():
    ts = [4, 4]
    assert parse_position("1.1", ts, "$") == 0
    assert parse_position("1.2", ts, "$") == 960
    assert parse_position("2.1.480", ts, "$") == 4 * 960 + 480
    assert parse_position(1.5, ts, "$") == 1440


def test_parse_position_uses_denominator_as_beat():
    assert parse_position("2.2", [6, 8], "$") == 6 * 480 + 480


@pytest.mark.parametrize("bad", ["1.5", "0.1", "1.1.960", "a.b", -1, "1"])
def test_parse_position_rejects(bad):
    with pytest.raises(PlanFormatError):
        parse_position(bad, [4, 4], "$.p")


def test_parse_length():
    assert parse_length(1, "$") == 960
    assert parse_length("1/8", "$") == 480
    assert parse_length("1/4.", "$") == 1440
    with pytest.raises(PlanFormatError):
        parse_length(0, "$")


# -- Gesamtplan --------------------------------------------------------------


def test_acceptance_example_valid_with_catalog():
    result = validate_plan(acceptance(), FakeCatalog(), check_files=False)
    assert result.ok, [i.as_dict() for i in result.errors]
    norm = result.normalized
    horn, clar = norm["tracks"]
    assert horn["catalog_entry"]["id"].endswith("/french-horn-section-legato")
    assert horn["catalog_entry"]["samples_missing"] == ["/x/FH_G3.wav"]
    assert {n["velocity"] for n in horn["notes"]} >= {30, 64, 100, 127}
    assert horn["effects"][0]["params"]["threshold_db"] == -24
    assert norm["markers"] == [{"tick": 0, "bar": 1, "beat": 1, "name": "A"}]
    assert clar["catalog_entry"]["path"] == CLAR_CST


def test_examples_are_schema_conform_without_catalog():
    for path in (ACCEPTANCE, ORCHESTRA):
        data = json.loads(path.read_text(encoding="utf-8"))
        result = validate_plan(data, None, check_files=False)
        assert result.ok, (path.name, [i.as_dict() for i in result.errors])
    orchestra = json.loads(ORCHESTRA.read_text(encoding="utf-8"))
    assert len(orchestra["tracks"]) == 16
    assert len({t["id"] for t in orchestra["tracks"]}) == 16


def test_errors_carry_json_path():
    data = acceptance()
    notes = data["tracks"][0]["midi"]["regions"][0]["notes"]
    notes[1]["velocity"] = 0
    notes[2]["pitch"] = "H4"
    del notes[3]["length"]
    data["tracks"][0]["effects"].append({"slot": 1, "plugin": "Compressor"})
    data["tracks"][1]["bogus"] = 1
    result = validate_plan(data, FakeCatalog(), check_files=False)
    assert not result.ok
    base = "$.tracks[0].midi.regions[0].notes"
    assert {
        f"{base}[1].velocity",
        f"{base}[2].pitch",
        f"{base}[3].length",
        "$.tracks[0].effects[1].slot",
        "$.tracks[0].effects[1].plugin",
        "$.tracks[1].bogus",
    } <= paths(result)


def test_unknown_catalog_id_is_hard_error_with_suggestions_not_applied():
    data = acceptance()
    data["tracks"][1]["instrument"] = {"catalog_id": "cst:clarinet-solo-legato-xyz"}
    catalog = FakeCatalog()
    result = validate_plan(data, catalog, check_files=False)
    errors = [i for i in result.errors if i.code == "missing_preset"]
    assert len(errors) == 1
    assert errors[0].path == "$.tracks[1].instrument.catalog_id"
    assert errors[0].message.startswith("Preset fehlt: cst:clarinet-solo-legato-xyz")
    assert "ähnliche Treffer" in errors[0].message
    # nie automatisch eingesetzt
    track = result.normalized["tracks"][1]
    assert track["instrument"]["catalog_id"] == "cst:clarinet-solo-legato-xyz"
    assert "catalog_entry" not in track


def test_missing_path_file_is_reported(tmp_path):
    data = acceptance()
    data["tracks"][0]["instrument"]["catalog_id"] = f"path:{tmp_path}/Gibt es nicht.cst"
    result = validate_plan(data, None, check_files=True)
    assert any(
        i.code == "missing_preset" and "Datei nicht vorhanden" in i.message for i in result.errors
    )


def test_empty_catalog_id_never_defaults():
    data = acceptance()
    data["tracks"][0]["instrument"] = {"catalog_id": None}
    result = validate_plan(data, FakeCatalog(), check_files=False)
    assert any(i.code == "missing_preset" for i in result.errors)


def test_expect_name_mismatch_is_error():
    data = acceptance()
    data["tracks"][0]["instrument"]["expect_name"] = "French Horn Solo"
    result = validate_plan(data, FakeCatalog(), check_files=False)
    assert "$.tracks[0].instrument.expect_name" in paths(result)


def test_key_range_warning_not_error():
    data = acceptance()
    data["tracks"][1]["midi"]["regions"][0]["notes"][0]["pitch"] = "C2"
    result = validate_plan(data, FakeCatalog(), check_files=False)
    assert result.ok
    assert "$.tracks[1].midi.regions[0].notes[0]" in paths(result, "warning")


def test_duplicate_track_id_and_conflicting_midi_sources():
    data = acceptance()
    data["tracks"][1]["id"] = "horn"
    data["tracks"][0]["midi_file"] = {"path": "x.mid"}
    result = validate_plan(data, FakeCatalog(), check_files=False)
    assert {"$.tracks[1].id", "$.tracks[0]"} <= paths(result)


def test_schema_and_version_checked():
    data = acceptance()
    data["schema"] = "other"
    data["schema_version"] = 2
    result = validate_plan(data, None, check_files=False)
    assert {"$.schema", "$.schema_version"} <= paths(result)


def test_tempo_changes_and_length():
    data = acceptance()
    data["tempo_changes"] = [{"bar": 3, "bpm": 120}]
    data["project"]["length_bars"] = 1
    result = validate_plan(data, None, check_files=False)
    assert result.ok
    assert result.normalized["tempo_changes"] == [
        {"tick": 0, "bpm": 90.0},
        {"tick": 2 * 3840, "bpm": 120.0},
    ]
    assert "$.project.length_bars" in paths(result, "warning")


def test_midi_file_reference(tmp_path):
    from kirabridge.logicgen import smf

    base = validate_plan(acceptance(), None, check_files=False).normalized
    smf.write_smf(base, tmp_path / "phrase.mid")
    data = acceptance()
    del data["tracks"][1]["midi"]
    data["tracks"][1]["midi_file"] = {"path": "phrase.mid", "track": data["tracks"][1]["name"]}
    result = validate_plan(data, None, base_dir=tmp_path, check_files=False)
    assert result.ok, [i.as_dict() for i in result.errors]
    got = [(n["tick"], n["pitch"], n["velocity"]) for n in result.normalized["tracks"][1]["notes"]]
    want = [(n["tick"], n["pitch"], n["velocity"]) for n in base["tracks"][1]["notes"]]
    assert got == want


def test_compressor_param_plausibility_warns():
    data = copy.deepcopy(acceptance())
    data["tracks"][0]["effects"][0]["params"]["ratio"] = 99
    data["tracks"][0]["effects"][0]["params"]["sidechain_hz"] = 100
    result = validate_plan(data, None, check_files=False)
    assert result.ok
    warn = paths(result, "warning")
    assert "$.tracks[0].effects[0].params.ratio" in warn
    assert "$.tracks[0].effects[0].params.sidechain_hz" in warn


def test_schema_file_loads():
    schema = plan_mod.plan_schema()
    assert schema["properties"]["schema"]["const"] == "kira.logicgen.plan"
    assert HORN_CST.endswith(".cst")
