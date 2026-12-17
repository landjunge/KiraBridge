import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from logicgen_plan_fakes import FakeCatalog

from kirabridge.logicgen import api, cli

ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = ROOT / "examples" / "logicgen" / "acceptance-horn-clarinet.json"


@pytest.fixture
def fake_catalog():
    catalog = FakeCatalog()
    api.set_catalog(catalog)
    yield catalog
    api.set_catalog(None)


@pytest.fixture
def no_catalog(monkeypatch):
    api.set_catalog(None)
    real = api._module

    def module(name):
        if name in ("catalog", "writer"):
            raise api.ModuleUnavailable(
                f"noch nicht verfügbar (Modul kirabridge.logicgen.{name} fehlt)"
            )
        return real(name)

    monkeypatch.setattr(api, "_module", module)


def test_validate_ok(fake_catalog, capsys):
    assert cli.main(["validate", str(ACCEPTANCE)]) == 0
    assert "gültig" in capsys.readouterr().out


def test_validate_missing_preset_exit_2(fake_catalog, tmp_path, capsys):
    data = json.loads(ACCEPTANCE.read_text(encoding="utf-8"))
    data["tracks"][1]["instrument"]["catalog_id"] = "cst:clarinet-gibtsnicht"
    plan = tmp_path / "p.json"
    plan.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(["validate", str(plan)]) == 2
    out = capsys.readouterr().out
    assert "Preset fehlt: cst:clarinet-gibtsnicht" in out
    assert "$.tracks[1].instrument.catalog_id" in out


def test_preview_text_and_json(fake_catalog, capsys):
    assert cli.main(["preview", str(ACCEPTANCE)]) == 0
    text = capsys.readouterr().out
    assert "[horn] French Horn Section Legato" in text
    assert "Velocity 30–127" in text
    assert "Effekt 1: Logic:Compressor" in text and "threshold_db=-24" in text
    assert "Sample fehlt: /x/FH_G3.wav" in text
    assert "gefunden=ja" in text
    assert cli.main(["preview", str(ACCEPTANCE), "--json"]) == 0
    view = json.loads(capsys.readouterr().out)
    horn = view["tracks"][0]
    assert horn["sound"]["catalog_id"].endswith("/french-horn-section-legato")
    assert horn["playing"]["note_count"] == 6
    assert horn["effects"][0]["slot"] == 1
    assert horn["status"]["found"] is True


def test_generate_dry_run_writes_nothing(fake_catalog, tmp_path, capsys):
    out = tmp_path / "neu.logicx"
    assert cli.main(["generate", str(ACCEPTANCE), "--out", str(out), "--dry-run"]) == 0
    assert not out.exists()
    assert "Trockenlauf ok" in capsys.readouterr().out


def test_generate_refuses_existing_target(fake_catalog, tmp_path):
    out = tmp_path / "alt.logicx"
    out.mkdir()
    report = api.generate(json.loads(ACCEPTANCE.read_text(encoding="utf-8")), str(out))
    assert not report["ok"] and "existiert bereits" in report["error"]


def test_generate_reports_missing_writer(no_catalog, tmp_path, capsys):
    code = cli.main(["generate", str(ACCEPTANCE), "--out", str(tmp_path / "x.logicx")])
    assert code == 3
    assert "noch nicht verfügbar" in capsys.readouterr().err


def test_generate_with_fake_writer_separates_requested_written(fake_catalog, tmp_path, monkeypatch):
    calls = {}

    def generate_project(plan, seed, out, catalog=None, *, strict=False):
        assert strict
        calls["plan"] = plan
        Path(out).mkdir()
        return SimpleNamespace(
            applied=[{"kind": "instrument", "track": "horn"}],
            from_template=[{"kind": "channel_strip", "track": "horn"}],
            rejected=[],
        )

    real = api._module
    monkeypatch.setattr(
        api,
        "_module",
        lambda name: (
            SimpleNamespace(generate_project=generate_project) if name == "writer" else real(name)
        ),
    )
    out = tmp_path / "neu.logicx"
    smf_out = tmp_path / "beleg.mid"
    report = api.generate(
        json.loads(ACCEPTANCE.read_text(encoding="utf-8")), str(out), smf_out=str(smf_out)
    )
    assert report["ok"], report.get("error")
    assert report["written"] == [{"kind": "instrument", "track": "horn"}]
    assert any(r["kind"] == "effect" for r in report["requested"])
    assert report["loaded_in_logic"].startswith("unbestätigt")
    assert report["audible"].startswith("unbestätigt")
    assert calls["plan"]["tracks"][0]["notes"]
    assert smf_out.exists()
    json.dumps(report)


def test_api_returns_error_dicts_without_catalog(no_catalog):
    assert "error" in api.catalog_search("horn")
    assert "error" in api.catalog_get("x")
    assert "noch nicht verfügbar" in api.catalog_samples("x")["error"]
    assert api.plan_schema()["title"].startswith("kira.logicgen.plan")


def test_catalog_samples_lists_missing(fake_catalog, capsys):
    result = api.catalog_samples("cst:instrument/orchestral/brass/french-horn-section-legato")
    assert result["samples_total"] == 2 and result["missing"] == ["/x/FH_G3.wav"]
    assert cli.main(["samples", "cst:instrument/orchestral/brass/french-horn-section-legato"]) == 2
    assert "FEHLT  /x/FH_G3.wav" in capsys.readouterr().out


def test_catalog_get_unknown_gives_suggestions_only(fake_catalog):
    result = api.catalog_get("cst:clarinet")
    assert result["error"].startswith("Preset fehlt")
    assert result["suggestions"] and "entry" not in result


def test_orchestra_map_conversion(tmp_path, capsys):
    mapping = {
        "schema": "kira.logic.orchestra-patch-map",
        "name": "Test",
        "tracks": [
            {
                "track": 11,
                "role": "Hörner",
                "preset": "French Horns Legato",
                "file": "/L/French Horns Legato.exs",
                "mix": {"compressor": "aus als Ausgangspunkt"},
            },
            {
                "track": 14,
                "role": "Tiefe Trommeln",
                "preset": "Orchestral Kit",
                "file": "/L/Kit.exs",
                "mix": {
                    "compressor": "Logic Compressor",
                    "ratio_start": 2,
                    "attack_ms_start": 25,
                    "release_ms_start": 120,
                    "auto_gain": "aus",
                    "threshold": "nach Pegel",
                },
            },
            {
                "track": 15,
                "role": "Synth – Subbass",
                "preset": "Pulse Bass",
                "file": None,
                "mix": {"compressor": "aus"},
            },
        ],
    }
    src = tmp_path / "map.json"
    src.write_text(json.dumps(mapping), encoding="utf-8")
    out = tmp_path / "plan.json"
    assert cli.main(["orchestra-map", str(src), "--out", str(out)]) == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    horn, drums, bass = plan["tracks"]
    assert horn["id"] == "hoerner" and horn["effects"] == []
    assert horn["instrument"]["catalog_id"] == "path:/L/French Horns Legato.exs"
    assert drums["effects"] == [
        {
            "slot": 1,
            "plugin": "Logic:Compressor",
            "params": {"ratio": 2, "attack_ms": 25, "release_ms": 120, "auto_gain": "off"},
        }
    ]
    assert bass["id"] == "synth-subbass" and bass["instrument"]["catalog_id"] is None
    assert cli.main(["orchestra-map", str(src), "--out", str(out)]) == 1  # nie überschreiben
