"""Bedienkatalog: Daten, API und Generator (ohne laufendes Logic)."""

from __future__ import annotations

import importlib.util
import json
import plistlib
import re
import struct
from pathlib import Path

import pytest

from kirabridge.logicgen import plugin_controls as pc

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = pc.UNKNOWN
TRI = {"ja", "nein", UNKNOWN}


def _builder():
    spec = importlib.util.spec_from_file_location(
        "logicgen_build_plugin_controls", ROOT / "scripts/logicgen_build_plugin_controls.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------ Daten


def test_index_matches_files_and_ids_are_stable():
    index = pc._index()
    ids = [row["plugin_id"] for row in index["plugins"]]
    assert len(ids) == len(set(ids)) >= 150
    for row in index["plugins"]:
        assert re.fullmatch(r"logic:[a-z0-9]+(-[a-z0-9]+)*", row["plugin_id"]), row["plugin_id"]
        plugin = pc._load(row["file"])
        assert plugin["plugin_id"] == row["plugin_id"]
        assert len(plugin["controls"]) == row["controls"]
    kinds = {row["kind"] for row in index["plugins"]}
    assert kinds == set(pc.KINDS)
    for pid in (
        "logic:compressor",
        "logic:sampler",
        "logic:arpeggiator",
        "logic:channel-eq",
        "logic:chromaverb",
        "logic:gain",
    ):
        assert pid in ids


def test_status_model_never_claims_live_proof():
    for row in pc._index()["plugins"]:
        plugin = pc._load(row["file"])
        keys = [c["key"] for c in plugin["controls"]]
        assert len(keys) == len(set(keys)), row["plugin_id"]
        for ctrl in plugin["controls"]:
            full = pc._full_control(plugin, ctrl)
            assert full["status"] in {"ok", "unverified", "missing", "display"}
            assert set(full["kirabridge"]) == {"readable", "settable", "confirmable"}
            assert set(full["kirabridge"].values()) <= TRI
            if "ja" in full["kirabridge"].values():  # nur mit Live-Beleg zulässig
                assert full.get("kirabridge_evidence"), (row["plugin_id"], full["key"])
            assert full["installed"]["status"] in {"ja", "nein"}
            assert "param_id" in full


def test_compressor_depth():
    plugin = pc._plugin("logic:compressor")
    by_key = {c["key"]: c for c in plugin["controls"]}
    expected = {
        "threshold_db": 0,
        "ratio": 1,
        "attack_ms": 2,
        "release_ms": 3,
        "makeup_db": 4,
        "knee": 5,
        "auto_gain": 7,
        "circuit_type": 9,
        "limiter": 12,
        "limiter_threshold_db": 11,
        "mix_pct": 24,
        "sidechain_freq_hz": 17,
    }
    for key, pid in expected.items():
        assert by_key[key]["param_id"] == pid
        assert by_key[key]["documented"]["status"] == "ja"
        assert by_key[key]["installed"]["status"] == "ja"
    assert by_key["threshold_db"]["default"]["value"] == -20.0
    assert by_key["mix_pct"]["default"]["value"] == 100.0
    labels = [o["label"] for o in by_key["circuit_type"]["choices"]["options"]]
    assert labels[0] == "Platinum Digital" and "Vintage Opto" in labels and len(labels) == 7
    assert by_key["sidechain_source"]["status"] == "missing"
    assert by_key["sidechain_source"]["param_id"] is None
    assert plugin["value_encoding"]["value_layout"].startswith("float32")


# ------------------------------------------------------------------ API


def test_resolve_and_list():
    assert pc.resolve_plugin_id("Logic:Compressor") == "logic:compressor"
    assert pc.resolve_plugin_id("channel eq") == "logic:channel-eq"
    assert pc.resolve_plugin_id("Waves:Compressor") is None
    midi = pc.list_plugins(kind="midi_fx")
    assert midi["total"] == len(midi["plugins"]) >= 9
    hits = pc.list_plugins(query="threshold")
    comp = next(p for p in hits["plugins"] if p["plugin_id"] == "logic:compressor")
    assert "threshold_db" in comp["matched_controls"]
    assert "error" in pc.list_plugins(kind="synth")
    page = pc.list_plugins(limit=10, offset=10)
    assert page["offset"] == 10 and len(page["plugins"]) == 10


def test_every_answer_stays_small():
    for row in pc._index()["plugins"]:
        result = pc.get_plugin(row["plugin_id"])
        assert len(json.dumps(result, ensure_ascii=False)) <= pc.MAX_BYTES, row["plugin_id"]
    assert len(json.dumps(pc.list_plugins(limit=100), ensure_ascii=False)) <= pc.MAX_BYTES


def test_get_plugin_paging_and_control():
    first = pc.get_plugin("logic:alchemy", limit=50)
    assert first["controls_total"] > 100 and first["next_offset"] == 50
    second = pc.get_plugin("logic:alchemy", offset=first["next_offset"], limit=50)
    assert second["controls"][0]["key"] != first["controls"][0]["key"]
    ctrl = pc.get_control("Logic:Compressor", "attack", include_help=False)
    assert ctrl["key"] == "attack_ms" and ctrl["unit"] == "ms"
    assert ctrl["kirabridge"]["settable"] == UNKNOWN
    assert (
        pc.get_control("logic:compressor", "param:9", include_help=False)["key"] == "circuit_type"
    )
    missing = pc.get_control("logic:compressor", "gain", include_help=False)
    assert "error" in missing and len(missing["candidates"]) >= 2


def test_validate_ok_with_codes():
    result = pc.validate_settings(
        "Logic:Compressor",
        {
            "threshold_db": -18,
            "ratio": 4,
            "attack_ms": 10,
            "release_ms": 120,
            "circuit_type": "Vintage Opto",
            "auto_gain": "Off",
            "knee": 0.4,
            "mix_pct": 80,
        },
    )
    assert result["ok"], result["errors"]
    assert result["normalized"]["circuit_type"] == {"param_id": 9, "value": 6}
    assert result["normalized"]["attack_ms"] == {"param_id": 2, "value": 10}
    assert any(w.get("controls") for w in result["warnings"])  # Live-Beleg fehlt


def test_validate_errors():
    result = pc.validate_settings(
        "logic:compressor",
        {
            "threshold_db": 3,
            "ratio": 0.5,
            "bogus": 1,
            "circuit_type": "Tube",
            "sidechain_source": "Bus 1",
            "attack_ms": {"value": 0.01, "unit": "s"},
            "release_ms": "schnell",
            "gain_reduction_meter": 1,
        },
    )
    assert not result["ok"]
    paths = {e["path"] for e in result["errors"]}
    assert paths == {
        f"params.{k}"
        for k in (
            "threshold_db",
            "ratio",
            "bogus",
            "circuit_type",
            "sidechain_source",
            "attack_ms",
            "release_ms",
            "gain_reduction_meter",
        )
    }
    assert result["normalized"] == {}
    assert not pc.validate_settings("logic:nichtda", {})["ok"]
    assert not pc.validate_settings("logic:gain", [1])["ok"]


def test_validate_documented_range_and_unverified():
    arp = pc.validate_settings("logic:arpeggiator", {"note_length_pct": 200, "note_order": "Up"})
    assert [e["path"] for e in arp["errors"]] == ["params.note_length_pct"]
    comp = pc.validate_settings("logic:compressor", {"param_22": 1})
    assert comp["ok"] and any("unbelegt" in w["message"] for w in comp["warnings"])


# ------------------------------------------------------------------ Generator


def test_builder_parsers():
    b = _builder()
    assert b.parse_cs_entry("0 !Compressor Threshold$Threshold") == (
        0,
        "Compressor Threshold",
        "Threshold",
    )
    assert b.parse_cs_entry("-1") is None and b.parse_cs_entry("BYPASS$BYPASS") is None
    assert b.plugin_id("Rawk! Distortion") == "logic:rawk-distortion"
    assert b.plugin_id("Dr. Octave") == "logic:dr-octave"
    data = (
        struct.pack("<III", 36, 1, 3)
        + b"GAMETSPP"
        + struct.pack("<I", 154)
        + struct.pack("<4f", 0.0, -20.0, 2.0, 15.0)
    )
    assert b.pst_floats(data) == ("LE", 154, 1, [0.0, -20.0, 2.0, 15.0])


def test_builder_on_fake_app(tmp_path):
    b = _builder()
    app = tmp_path / "Logic Pro.app"
    folder = app / "Contents/Resources/Plug-In Settings/Compressor"
    folder.mkdir(parents=True)
    (folder / "CSParameterOrder.plist").write_bytes(
        plistlib.dumps(
            {"ControlSurfaceParameterOrder": ["0 Compressor Threshold", "1 Ratio", "-1"]}
        )
    )
    head = struct.pack("<III", 0, 1, 3) + b"GAMETSPP" + struct.pack("<I", 154)
    (folder / "#default.pst").write_bytes(head + struct.pack("<3f", 0.0, -20.0, 2.5))
    for lang, title in (("en", "Ratio knob and field"), ("de", "Drehregler „Ratio“")):
        path = app / f"Contents/Resources/{lang}.lproj/QuickHelp.plist"
        path.parent.mkdir(parents=True)
        path.write_bytes(
            plistlib.dumps(
                {
                    "154_0_2": {"_LOCALIZABLE_": {"Title": title, "Text": "x"}},
                    "154_0_9": {"_LOCALIZABLE_": {"Title": "Mystery knob", "Text": "y"}},
                }
            )
        )
    mapping = app / b.MAPPING_REL
    mapping.parent.mkdir(parents=True)
    mapping.write_bytes(plistlib.dumps({"EMAG|0154|0000": "Compressor"}))
    (app / "Contents/Info.plist").write_bytes(
        plistlib.dumps({"CFBundleShortVersionString": "12.2"})
    )
    curated = tmp_path / "curated.json"
    curated.write_text(
        json.dumps(
            {
                "plugins": {
                    "Compressor": {
                        "kind": "audio_fx",
                        "manual": ["https://example.invalid"],
                        "controls": {
                            "0": {"key": "threshold_db", "unit": "dB"},
                            "x": {"name_en": "Side Chain"},
                        },
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    result = b.build(app, tmp_path / "nolib", curated)
    plugin = result["plugins"]["logic:compressor"]
    by_key = {c["key"]: c for c in plugin["controls"]}
    assert by_key["threshold_db"]["default"]["value"] == -20.0
    assert by_key["ratio"]["quickhelp"]["key"] == "154_0_2"
    assert by_key["ratio"]["type"] == "knob" and by_key["ratio"]["status"] == "ok"
    assert by_key["mystery"]["status"] == "unverified"  # nur QuickHelp, kein CS-Eintrag
    assert by_key["x"]["status"] == "missing" and by_key["x"]["param_id"] is None
    files = b.render(result)
    assert set(files) == {"index.json", "compressor.json"}
    assert json.loads(files["compressor.json"])["plugin_id"] == "logic:compressor"


@pytest.mark.skipif(
    not (pc.APP / "Contents/Resources/Plug-In Settings").is_dir(),
    reason="Logic Pro nicht installiert",
)
def test_data_matches_installed_app(capsys):
    assert _builder().main(["--check"]) == 0, capsys.readouterr().out
