"""Writer "Vorlage + Splice" gegen das echte 12.2-Orchesterprojekt (nur Kopien)."""

from __future__ import annotations

import hashlib
import shutil

import pytest
from logicgen_format_fixtures import (
    CLAR_CST,
    CURRENT_PD,
    FIXTURE_PROJECT,
    HORN_CST,
    TOY_CELESTA_PATCH,
    need,
)

from kirabridge.logicgen import plan as plan_mod
from kirabridge.logicgen import projectdata as P
from kirabridge.logicgen import writer

CELLOS_EXS = (
    "/Library/Application Support/Logic/Sampler Instruments/Studio Strings/"
    "Single Instruments/Studio Cellos.exs"
)


def _plan(tracks, markers=None, tempo=96):
    return {
        "schema": "kira.logicgen.plan",
        "schema_version": 1,
        "project": {"name": "Test", "tempo_bpm": tempo, "time_signature": [4, 4]},
        "markers": markers or [{"bar": 1, "name": "A"}],
        "tracks": tracks,
    }


def _payload(p):
    res = plan_mod.validate_plan(p)
    assert res.ok, [i.as_dict() for i in res.errors]
    return dict(res.normalized, source_plan=p)


@pytest.fixture()
def seed(tmp_path):
    need(CURRENT_PD)
    dst = tmp_path / "seed.logicx"
    shutil.copytree(FIXTURE_PROJECT, dst)
    return dst


def _digest(root):
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode() + p.read_bytes())
    return h.hexdigest()


def test_generate_from_seed_writes_notes_compressor_tempo_marker(seed, tmp_path):
    need(TOY_CELESTA_PATCH)
    before = _digest(seed)
    p = _plan(
        [
            {
                "id": "cello",
                "name": "Celli",
                "instrument": {"catalog_id": "path:" + CELLOS_EXS},
                "midi": {
                    "channel": 1,
                    "regions": [
                        {
                            "name": "Cello Linie",
                            "start_bar": 1,
                            "notes": [
                                {"pitch": 48, "start": 0, "length": 1, "velocity": 20},
                                {"pitch": 55, "start": 1, "length": 2, "velocity": 110},
                            ],
                        }
                    ],
                },
                "effects": [
                    {
                        "slot": 1,
                        "plugin": "Logic:Compressor",
                        "params": {
                            "threshold_db": -24,
                            "ratio": 4,
                            "attack_ms": 12,
                            "release_ms": 120,
                            "makeup_db": 3,
                        },
                    }
                ],
            },
            {
                "id": "cel",
                "name": "Celesta",
                "instrument": {"catalog_id": "path:" + str(TOY_CELESTA_PATCH)},
                "midi": {
                    "channel": 2,
                    "regions": [
                        {
                            "start_bar": 1,
                            "notes": [{"pitch": 72, "start": 0, "length": 0.5, "velocity": 64}],
                        }
                    ],
                },
            },
        ],
        markers=[{"bar": 1, "name": "Anfang"}, {"bar": 3, "name": "Mitte ä"}],
    )
    out = tmp_path / "neu.logicx"
    rep = writer.generate_project(_payload(p), seed, out)
    assert _digest(seed) == before  # Seed unverändert
    assert out.exists()
    alt = out / "Alternatives" / "000"
    assert not (alt / "Project File Backups").exists()
    assert not (alt / "WindowImage.jpg").exists()
    rb = rep["read_back"]
    assert [c["notes_match"] for c in rb["verification"]] == [True, True]
    assert rb["tempo"] == [{"position": P.BAR1_TICK, "bpm": 96.0, "aux": 0, "bar": 1.0}]
    assert [m["name"] for m in rb["markers"]] == ["Anfang", "Mitte ä"]
    assert rb["metadata"]["BeatsPerMinute"] == 96.0
    cello = next(
        t
        for t in P.tracks(P.ProjectData.load(alt / "ProjectData"))
        if t["patch_name"] == "Studio Cellos"
    )
    comp = next(s for s in cello["slots"] if s.get("plugin_name") == "Compressor")
    vals = {k: v["value"] for k, v in comp["parameters"].items()}
    assert (vals["threshold_db"], vals["ratio"], vals["attack_ms"], vals["makeup_db"]) == (
        -24,
        4,
        12,
        3,
    )
    items = {w["item"]: w for w in rep["written"]}
    assert items["Spur 'Celli': Regionsname"]["evidence"] == "belegt"
    rejected = {x["item"] for x in rep["not_written"]}
    assert "Spur 'Celli': Compressor.release_ms" in rejected  # ID nur vermutet
    assert rep["ok"] is False  # es gibt ehrlich gemeldete Lücken

    strict_out = tmp_path / "strict.logicx"
    strict = writer.generate_project(_payload(p), seed, strict_out, strict=True)
    assert not strict["ok"]
    assert strict["rejected"]
    assert not strict["written"]
    assert not strict_out.exists()


def test_refuses_existing_target(seed, tmp_path):
    out = tmp_path / "x.logicx"
    out.mkdir()
    with pytest.raises(writer.WriterError, match="existiert"):
        writer.generate_project(
            _payload(
                _plan(
                    [
                        {
                            "id": "c",
                            "name": "C",
                            "instrument": {"catalog_id": "path:" + CELLOS_EXS},
                            "midi": {"regions": [{"start_bar": 1, "notes": []}]},
                        }
                    ]
                )
            ),
            seed,
            out,
        )


def test_missing_instrument_is_rejected_not_replaced(seed, tmp_path):
    need(HORN_CST, CLAR_CST)
    p = _plan(
        [
            {
                "id": "horn",
                "name": "Waldhorn",
                "instrument": {"catalog_id": "path:" + str(HORN_CST)},
                "midi": {
                    "regions": [
                        {
                            "start_bar": 1,
                            "notes": [{"pitch": 53, "start": 0, "length": 1, "velocity": 30}],
                        }
                    ]
                },
            },
            {
                "id": "cl",
                "name": "Klarinette",
                "instrument": {"catalog_id": "path:" + str(CLAR_CST)},
                "midi": {
                    "regions": [
                        {
                            "start_bar": 1,
                            "notes": [{"pitch": 62, "start": 0, "length": 1, "velocity": 127}],
                        }
                    ]
                },
            },
        ]
    )
    out = tmp_path / "horn.logicx"
    with pytest.raises(writer.WriterError) as exc:
        writer.generate_project(_payload(p), seed, out)
    assert "French Horns Legato.exs" in str(exc.value)
    assert "Clarinet Solo Legato.exs" in str(exc.value)
    assert not out.exists()

    p["tracks"][1]["instrument"] = {"catalog_id": "path:" + CELLOS_EXS}
    with pytest.raises(writer.WriterError, match="French Horns Legato"):
        writer.generate_project(_payload(p), seed, out)
    assert not out.exists()


def test_read_back_is_plan_independent(seed):
    rb = P.read_back(seed)
    assert rb["last_saved_from"].startswith("Logic Pro 12.2")
    assert len(rb["regions"]) == 16
    assert "nicht nachgewiesen" in rb["evidence"]
