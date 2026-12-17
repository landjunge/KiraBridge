"""Dateigenerator "Vorlage + Splice" für Logic Pro 12.2 (Projektformat 2512).

Grundsatz: Der Writer trifft keine Klangentscheidung. Instrumente und Effektketten
kommen ausschließlich aus einer von Logic gespeicherten Vorlage (Seed), in der der
geforderte Kanalzug bereits steckt. Der Writer setzt nur die im Plan verlangten Werte
(Noten, Velocity, Regionsnamen, Compressor-Parameter, Tempo, Marker) und meldet
alles, was er nicht belegbar schreiben kann, unter ``not_written`` mit Grund.

Evidenzstufen je geschriebenem Eintrag:

* ``belegt``      – Feld und Kodierung durch Logic-Vergleichspaar nachgewiesen.
* ``strukturell`` – Kodierung aus mehreren Logic-Dateien abgeleitet, Öffnen in Logic
                    für genau diese Änderung noch nicht nachgewiesen.
* ``experimentell`` – nur mit ``experimental=True``; Logic-Test ausstehend.

Bestehende Dateien werden nie überschrieben; der Seed bleibt unverändert.
"""

from __future__ import annotations

import ctypes
import errno
import math
import os
import plistlib
import shutil
import struct
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import cst as cst_mod
from . import projectdata as P

#: Nicht in das neue Projekt kopieren (Undo, Autosave, alte Stände, Vorschaubild).
EXCLUDE_NAMES = {
    "Undo Data.nosync",
    "Autosave",
    "Project File Backups",
    "WindowImage.jpg",
    ".DS_Store",
}
SUPPORTED_VERSION_PREFIX = "Logic Pro 12.2"
#: Tempo-Kopien im Song-Chunk (Payload-Offsets). Belegt: in Einzeltempo-Projekten
#: (kira-style 120, Kira-test 120) tragen alle vier den Wert BPM*10000.
SONG_TEMPO_COPIES = (0x6E, 0x72, 0xC6, 0x382)


@dataclass
class Report:
    out: str
    seed: str | None
    requested: list[dict[str, Any]] = field(default_factory=list)
    written: list[dict[str, Any]] = field(default_factory=list)
    from_template: list[dict[str, Any]] = field(default_factory=list)
    not_written: list[dict[str, Any]] = field(default_factory=list)
    read_back: dict[str, Any] | None = None
    ok: bool = False

    def write(self, item: str, value: Any, evidence: str, **proof: Any) -> None:
        self.written.append({"item": item, "value": value, "evidence": evidence, **proof})

    def reject(self, item: str, reason: str, **extra: Any) -> None:
        self.not_written.append({"item": item, "reason": reason, **extra})

    def template(self, item: str, value: Any, **extra: Any) -> None:
        self.from_template.append({"item": item, "value": value, **extra})

    def as_dict(self) -> dict[str, Any]:
        return {
            "out": self.out,
            "seed": self.seed,
            "requested": self.requested,
            "written": self.written,
            "applied": self.written,
            "from_template": self.from_template,
            "not_written": self.not_written,
            "rejected": self.not_written,
            "read_back": self.read_back,
            "ok": self.ok,
            "loaded_in_logic": "unbestätigt",
            "audible": "unbestätigt",
        }


class WriterError(RuntimeError):
    pass


# ---------------------------------------------------------------- Hilfen


def known_effect_params(plugin: str) -> dict[str, Any]:
    """Vom Writer unterstützte Parameter für ein eingebautes Logic-Plug-in."""
    if plugin.casefold() != "logic:compressor":
        return {}
    return {
        key: value for key, value in P.COMPRESSOR_PARAMS.items() if value["evidence"] == "belegt"
    }


def _publish_bundle(staged: Path, out: Path) -> None:
    if sys.platform == "darwin":
        # RENAME_EXCL publishes the complete bundle in one filesystem operation.
        # The flag also refuses an existing empty directory or dangling symlink.
        rename = ctypes.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
        rename.restype = ctypes.c_int
        if rename(os.fsencode(staged), os.fsencode(out), 0x00000004):
            code = ctypes.get_errno()
            if code == errno.EEXIST:
                raise WriterError(f"Ziel existiert bereits: {out}")
            raise OSError(code, os.strerror(code), str(out))
        return
    out.mkdir()
    try:
        for child in staged.iterdir():
            child.rename(out / child.name)
    except OSError:
        shutil.rmtree(out)
        raise


def _copy_bundle(seed: Path, out: Path) -> None:
    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in EXCLUDE_NAMES}

    shutil.copytree(seed, out, ignore=ignore, symlinks=True)
    alt = out / "Alternatives" / "000"
    (alt / "Undo Data.nosync").mkdir(exist_ok=True)


def _expected_identity(track: dict[str, Any], catalog: Any) -> dict[str, Any]:
    """Was der Plan als Instrument verlangt: Name, .exs, Quellformat."""
    inst = track.get("instrument") or {}
    cid = inst.get("catalog_id", "")
    if catalog is not None:
        path = (track.get("catalog_entry") or {}).get("path")
    else:
        path = inst.get("path") or (cid[5:] if cid.startswith("path:") else None)
    ident: dict[str, Any] = {
        "catalog_id": cid,
        "path": path,
        "expect_name": inst.get("expect_name"),
        "names": set(),
        "exs": None,
        "format": None,
        "error": None,
    }
    if not path:
        ident["error"] = "Katalogeintrag ohne Dateipfad – Identität nicht prüfbar"
        return ident
    p = Path(path)
    suffix = p.suffix.lower()
    try:
        if suffix == ".exs":
            ident["exs"] = p.name
            ident["format"] = "exs"
        elif suffix in (".cst", ".patch"):
            info = cst_mod.read_channel_strip(p)
            ident["exs"] = info.get("sampler_instrument")
            ident["names"].add(info["name"])
            ident["format"] = info["format"]
            ident["cst"] = {
                k: info.get(k)
                for k in ("name", "instrument_plugin", "sampler_instrument", "format")
            }
        else:
            ident["error"] = f"Dateityp {suffix} wird nicht unterstützt"
    except (OSError, P.ProjectDataError) as exc:
        ident["error"] = f"Kanalzug nicht lesbar: {exc}"
    ident["names"].add(p.stem)
    if ident["expect_name"]:
        ident["names"].add(ident["expect_name"])
    return ident


def _matches(seed_track: dict[str, Any], ident: dict[str, Any]) -> str | None:
    inst = seed_track.get("instrument") or {}
    if ident.get("exs"):
        if inst.get("exs") == ident["exs"]:
            return f"Sampler-Instrument {ident['exs']} im Seed-Kanalzug"
        return None
    pname = seed_track.get("patch_name")
    if pname and pname in ident["names"]:
        return f"Patch-Name '{pname}' im Seed-Kanalzug"
    return None


def _seed_summary(t: dict[str, Any]) -> dict[str, Any]:
    inst = t.get("instrument") or {}
    return {
        "track_no": t["track_no"],
        "region": t["region_name"],
        "channel": t["channel_name"],
        "patch": t.get("patch_name"),
        "plugin": inst.get("plugin_name"),
        "exs": inst.get("exs"),
        "effects": [s.get("plugin_name") for s in t["slots"] if s.get("kind") == "audio_fx"],
    }


# ---------------------------------------------------------------- Kern


def generate_project(
    plan: dict[str, Any],
    seed: Path | None,
    out: Path,
    catalog: Any = None,
    *,
    experimental: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Erzeugt ``out`` (.logicx) aus ``seed`` und dem normalisierten Plan.

    Rückgabe: Report-Dict (``requested``/``written``/``from_template``/``not_written``,
    ``read_back`` = planunabhängige Auswertung der fertigen Datei).
    """
    out = Path(out)
    rep = Report(out=str(out), seed=str(seed) if seed else None)
    for t in plan.get("tracks", []):
        rep.requested.append(
            {
                "track": t.get("name"),
                "instrument": (t.get("instrument") or {}).get("catalog_id"),
                "notes": len(t.get("notes", [])),
                "effects": [e.get("plugin") for e in t.get("effects", [])],
            }
        )
    if seed is None:
        raise WriterError(
            "Ohne Seed-Projekt (von Logic 12.2 gespeichert) kein belegter Weg; "
            "Neuaufbau aus dem Nichts ist nicht belegt"
        )
    seed = Path(seed)
    if out.exists():
        raise WriterError(f"Ziel existiert bereits, wird nicht überschrieben: {out}")
    if out.suffix != ".logicx":
        raise WriterError("Ziel muss auf .logicx enden")
    if out.resolve().is_relative_to(seed.resolve()):
        raise WriterError("Ziel liegt im Seed-Projekt")
    for member in (
        "Alternatives",
        "Alternatives/000",
        "Alternatives/000/ProjectData",
        "Alternatives/000/MetaData.plist",
    ):
        if (seed / member).is_symlink():
            raise WriterError(f"Seed-Bestandteil darf kein symbolischer Link sein: {member}")
    info_path = seed / "Resources" / "ProjectInformation.plist"
    saved_from = (
        plistlib.loads(info_path.read_bytes()).get("LastSavedFrom", "")
        if info_path.exists()
        else ""
    )
    if not str(saved_from).startswith(SUPPORTED_VERSION_PREFIX):
        raise WriterError(
            f"Seed wurde mit '{saved_from}' gespeichert; nur {SUPPORTED_VERSION_PREFIX} ist belegt"
        )
    seed_pd = seed / "Alternatives" / "000" / "ProjectData"
    pd = P.ProjectData.load(seed_pd)
    seed_tracks = P.tracks(pd)

    # Taktursprung des Seeds prüfen (Takt 1 = 0x9600, belegt im Orchester-Seed)
    tempo_chunk = next(
        (
            i
            for i, c in enumerate(pd.chunks)
            if c.name == "EvSq" and any(e.status == P.TEMPO_STATUS for e in P.parse_events(c.data))
        ),
        None,
    )
    tempos = P.tempo_events(pd.chunks[tempo_chunk].data) if tempo_chunk is not None else []
    if not tempos or tempos[0]["position"] != P.BAR1_TICK:
        raise WriterError(
            "Seed hat keinen Taktursprung bei 0x9600 (erstes Tempo-Event); "
            "Positionsumrechnung wäre nicht belegt"
        )

    # --- Spuren zuordnen
    used: set[int] = set()
    assignments: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for t in plan.get("tracks", []):
        ident = _expected_identity(t, catalog)
        label = f"Spur '{t.get('name')}'"
        entry = t.get("catalog_entry") or {}
        if entry.get("missing") or entry.get("samples_missing"):
            rep.reject(f"{label}: Instrument", "Preset- oder Sample-Dateien fehlen")
            continue
        if ident["error"]:
            rep.reject(f"{label}: Instrument", ident["error"], catalog_id=ident["catalog_id"])
            continue
        forced = t.get("x_seed_track") or (t.get("source_track") or {}).get("x_seed_track")
        cand = None
        for st in seed_tracks:
            if st["track_no"] in used:
                continue
            if forced is not None and forced not in (st["track_no"], st["region_name"]):
                continue
            why = _matches(st, ident)
            if why:
                cand = (st, why)
                break
        if cand is None:
            rep.reject(
                f"{label}: Instrument",
                "Kein Seed-Kanalzug mit dem verlangten Klang "
                f"({ident.get('exs') or ', '.join(sorted(ident['names']))}). Kein Ersatz "
                "gewählt. Seed-Spuren: "
                + "; ".join(
                    f"{s['track_no']}={s.get('patch_name')}/"
                    f"{(s.get('instrument') or {}).get('exs')}"
                    for s in seed_tracks
                ),
                catalog_id=ident["catalog_id"],
                expected=ident.get("cst") or ident.get("exs"),
                needs="Vergleichsdatei V1 (Seed mit diesem Kanalzug, in Logic gespeichert)",
            )
            if experimental:
                st_x = _experimental_transplant(pd, t, ident, seed_tracks, used, rep)
                if st_x is not None:
                    assignments.append((t, st_x))
            continue
        st, why = cand
        used.add(st["track_no"])
        assignments.append((t, st))
        rep.template(
            f"{label}: Instrument",
            _seed_summary(st),
            matched_by=why,
            state="Plug-in-Zustand unverändert aus Logic-gespeichertem Seed",
        )

    if len(assignments) != len(plan.get("tracks", [])) or not assignments:
        raise WriterError(
            "Seed enthält nicht alle verlangten Kanalzüge; nichts "
            "geschrieben. Gründe: "
            + " | ".join(f"{x['item']}: {x['reason']}" for x in rep.not_written)
        )

    if strict:
        # ProjectData 2512 uses object 4 for the main arrange folder. Global and
        # empty track-automation regions live in separate sequences.
        arrange_id = 4
        expected = sorted(pd.chunks[st["mseq_index"]].obj_id for _, st in assignments)
        actual = sorted(
            pl["region_id"]
            for pl in P.region_placements(pd)
            if pd.chunks[pl["folder_chunk"]].obj_id == arrange_id
        )
        if actual != expected:
            rep.reject("Vorlagenregionen", "Erwartet wird genau eine MIDI-Region pro Plan-Spur")
            return rep.as_dict()

    # --- Noten, Regionsnamen, Effekte
    source = plan.get("source_plan") or {}
    for t, st in assignments:
        src = {}
        if (
            isinstance(source.get("tracks"), list)
            and isinstance(t.get("plan_index"), int)
            and t["plan_index"] < len(source["tracks"])
        ):
            src = source["tracks"][t["plan_index"]] or {}
        regions = ((src.get("midi") or {}).get("regions") or []) if isinstance(src, dict) else []
        t = dict(t, regions=t.get("regions") or regions)
        _write_track(pd, t, st, rep, plan.get("project", {}).get("time_signature", [4, 4]))

    # Nicht verwendete Seed-Spuren leeren (keine fremden Noten im neuen Projekt)
    for st in seed_tracks:
        if st["track_no"] in used:
            continue
        evs = P.parse_events(pd.chunks[st["evsq_index"]].data)
        keep = [e for e in evs if e.kind != 0x90 and e.kind not in (0xB0, 0xC0, 0xE0, 0xD0, 0xA0)]
        pd.replace_data(st["evsq_index"], P.serialize_events(keep))
        rep.write(
            f"Seed-Spur {st['track_no']} ('{st['region_name']}') geleert",
            0,
            "strukturell",
            chunk=st["evsq_index"],
            note="Spur selbst bleibt (Löschen von Spuren nicht belegt)",
        )

    # --- Tempo
    project = plan.get("project", {})
    changes = plan.get("tempo_changes") or [{"tick": 0, "bpm": project.get("tempo_bpm")}]
    if len(changes) > 1:
        rep.reject(
            "Tempowechsel",
            f"{len(changes) - 1} weitere Tempo-Events anlegen ist nicht "
            "belegt (nur erstes Tempo gesetzt)",
        )
    bpm = changes[0].get("bpm")
    if bpm:
        data = P.set_tempo_event(pd.chunks[tempo_chunk].data, 0, float(bpm))
        extra = [e for e in P.parse_events(data) if e.status == P.TEMPO_STATUS][1:]
        if extra:
            evs = [
                e
                for e in P.parse_events(data)
                if not (e.status == P.TEMPO_STATUS and e.position != P.BAR1_TICK)
            ]
            data = P.serialize_events(evs)
            rep.write(
                f"{len(extra)} Seed-Tempowechsel entfernt",
                len(extra),
                "strukturell",
                chunk=tempo_chunk,
            )
        pd.replace_data(tempo_chunk, data)
        song = pd.chunks[0]
        if song.name == "Song" and len(song.data) >= max(SONG_TEMPO_COPIES) + 4:
            sd = bytearray(song.data)
            for off in SONG_TEMPO_COPIES:
                struct.pack_into("<I", sd, off, int(round(float(bpm) * 10000)))
            pd.replace_data(0, bytes(sd))
        rep.write(
            "Tempo",
            float(bpm),
            "strukturell",
            chunk=tempo_chunk,
            encoding="u32 BPM*10000 im Tempo-Event + 4 Kopien im Song-Chunk "
            "(Payload 0x6e/0x72/0xc6/0x382)",
            note="Feld 'aux' des ersten Tempo-Events unverändert (Bedeutung offen)",
        )

    # --- Taktart
    ts = project.get("time_signature")
    meta_path = seed / "Alternatives" / "000" / "MetaData.plist"
    meta = plistlib.loads(meta_path.read_bytes()) if meta_path.exists() else {}
    seed_ts = [meta.get("SongSignatureNumerator"), meta.get("SongSignatureDenominator")]
    if ts and seed_ts != list(ts):
        rep.reject("Taktart", f"Seed hat {seed_ts[0]}/{seed_ts[1]}, Plan {ts[0]}/{ts[1]}")
    elif ts:
        rep.template("Taktart", f"{ts[0]}/{ts[1]}")

    sample_rate = project.get("sample_rate")
    if sample_rate is not None:
        if sample_rate == meta.get("SampleRate"):
            rep.template("Samplerate", sample_rate)
        else:
            rep.reject("Samplerate", f"Vorlage hat {meta.get('SampleRate')}, Plan {sample_rate}")

    # --- Marker
    _write_markers(pd, plan.get("markers") or [], rep)

    # --- Mix (nicht belegt)
    for t in plan.get("tracks", []):
        mix = t.get("mix") or {}
        for key in ("volume_db", "pan"):
            if key in mix:
                rep.reject(
                    f"Spur '{t.get('name')}': {key}",
                    "Kodierung im OCuA-Kanalzug nicht belegt (Vergleichspaar V4 fehlt)",
                )

    if strict and rep.not_written:
        rep.written.clear()
        return rep.as_dict()

    # --- Schreiben
    raw = pd.to_bytes()
    P.ProjectData.parse(raw)  # Selbstprüfung: lesbar und konsistent
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".logicgen-", dir=out.parent) as stage:
        tmp = Path(stage) / "project.logicx"
        _copy_bundle(seed, tmp)
        (tmp / "Alternatives" / "000" / "ProjectData").write_bytes(raw)
        if meta:
            if bpm:
                meta["BeatsPerMinute"] = float(bpm)
            binary = meta_path.read_bytes().startswith(b"bplist")
            fmt = plistlib.FMT_BINARY if binary else plistlib.FMT_XML
            (tmp / "Alternatives" / "000" / "MetaData.plist").write_bytes(
                plistlib.dumps(meta, fmt=fmt)
            )
        rep.read_back = P.read_back(tmp)
        rep.read_back["project"] = str(out)
        _verify(rep, assignments)
        if strict and rep.not_written:
            rep.written.clear()
            return rep.as_dict()
        _publish_bundle(tmp, out)
    rep.ok = not rep.not_written
    return rep.as_dict()


def _write_track(
    pd: P.ProjectData, t: dict[str, Any], st: dict[str, Any], rep: Report, time_signature: list[int]
) -> None:
    label = f"Spur '{t.get('name')}'"
    ch = max(0, int(t.get("midi_channel") or 1) - 1)
    offset = st["region_position"] - P.REGION_ORIGIN  # Regionsstart relativ zu Takt 1
    bar = 4 * P.PPQ * time_signature[0] // time_signature[1]
    regions = t.get("regions") or []
    if len(regions) > 1:
        rep.reject(f"{label}: Regionen", "Writer unterstützt eine Region pro Plan-Spur")
    region = regions[0] if regions else {}
    if region and (region["start_bar"] - 1) * bar != offset:
        rep.reject(f"{label}: Regionsstart", "Plan und Vorlage beginnen verschieden")
    early = [n for n in t.get("notes", []) if int(n["tick"]) < offset]
    if early:
        rep.reject(
            f"{label}: {len(early)} Noten vor Regionsbeginn",
            "Seed-Region beginnt später; Verschieben der Region nicht belegt",
        )
    notes = [
        P.Note(
            position=P.BAR1_TICK + int(n["tick"]) - offset,
            pitch=int(n["pitch"]),
            velocity=int(n["velocity"]),
            length=int(n["length"]),
            channel=ch,
        )
        for n in t.get("notes", [])
        if int(n["tick"]) >= offset
    ]
    old = P.parse_events(pd.chunks[st["evsq_index"]].data)
    dropped = sorted(
        {f"{e.status:#04x}" for e in old if e.status != P.END_STATUS and e.kind != 0x90}
    )
    data = P.build_note_events(notes)
    pd.replace_data(st["evsq_index"], data)
    if notes:
        end = max(n.position + n.length for n in notes) - P.BAR1_TICK
        bars = region.get("length_bars")
        length = bars * bar if bars else -(-end // bar) * bar
        if length < end:
            rep.reject(f"{label}: Regionslänge", "Noten reichen über das gewünschte Regionsende")
            length = -(-end // bar) * bar
        mseq = pd.chunks[st["mseq_index"]]
        old_len = P.region_length(mseq)
        pd.chunks[st["mseq_index"]] = P.set_region_length(mseq, length)
        rep.write(
            f"{label}: Regionslänge",
            length,
            "strukturell",
            chunk=st["mseq_index"],
            previous=old_len,
            note="Feld an 5 Seed-Regionen belegt, Schreiben "
            "nicht durch Logic-Vergleichspaar geprüft",
        )
    rep.write(
        f"{label}: Noten",
        len(notes),
        "strukturell",
        chunk=st["evsq_index"],
        bytes=len(data),
        velocities=sorted({n.velocity for n in notes}),
        note="Velocity-Byte belegt (Vergleichspaar); neue Notenanzahl = nur "
        "Chunklänge/Dateilänge angepasst",
        removed_seed_events=dropped,
    )
    # Regionsname (belegt: Logic hat im Vergleichspaar genau dieses Feld verlängert)
    rname = region.get("name") or t.get("name")
    if rname:
        pd.chunks[st["mseq_index"]] = P.set_region_name(pd.chunks[st["mseq_index"]], rname)
        rep.write(f"{label}: Regionsname", rname, "belegt", chunk=st["mseq_index"])
    if t.get("name") and t["name"] != st.get("env_name"):
        rep.reject(
            f"{label}: Spurname",
            f"Spur heißt im Seed '{st.get('env_name')}'; "
            "Umbenennen des Environment-Objekts nicht belegt (Regionsname gesetzt)",
        )
    # Effekte
    fx_slots = {s["slot"]: s for s in st["slots"] if s.get("kind") == "audio_fx"}
    wanted = set()
    for eff in t.get("effects", []):
        slot_no = P.SLOT_FIRST_AUDIO_FX - 1 + int(eff.get("slot", 0))
        wanted.add(slot_no)
        plugin = str(eff.get("plugin", ""))
        vendor, _, name = plugin.partition(":")
        if vendor.casefold() != "logic":
            rep.reject(f"{label}: Effekt {plugin}", "Nur interne Logic-Effekte sind unterstützt")
            continue
        have = fx_slots.get(slot_no)
        if have is None or str(have.get("plugin_name", "")).casefold() != name.casefold():
            rep.reject(
                f"{label}: Effekt Slot {eff.get('slot')} {plugin}",
                f"Seed-Slot enthält {have.get('plugin_name') if have else 'nichts'}; "
                "Einfügen/Tauschen von Plug-ins nicht belegt (Vergleichspaar V2)",
            )
            continue
        if eff.get("preset_catalog_id"):
            rep.reject(f"{label}: Effekt-Preset", "Preset-Laden in Effekt nicht belegt")
        if eff.get("bypass"):
            rep.reject(f"{label}: Bypass", "Bypass-Feld nicht belegt (Vergleichspaar V3)")
        params = dict(eff.get("params") or {})
        if name.casefold() != "compressor":
            if params:
                rep.reject(
                    f"{label}: {name}-Parameter", "Parameterlayout nur für Logic Compressor belegt"
                )
            rep.template(f"{label}: Effekt Slot {eff.get('slot')}", name)
            continue
        idx = have["chunk_index"]
        rec = pd.chunks[idx].data
        blob = P.parse_plugin_record(rec).blob
        supported = known_effect_params(plugin)
        ok_params = {k: v for k, v in params.items() if k in supported}
        for k in params:
            if k not in ok_params:
                meta = P.COMPRESSOR_PARAMS.get(k)
                rep.reject(
                    f"{label}: Compressor.{k}",
                    "unbekannter Parameter"
                    if meta is None
                    else f"Parameter-ID {meta['id']} {meta['evidence']} – nicht geschrieben "
                    "(Vergleichspaar V2)",
                )
        new_blob, bad = P.set_compressor_params(blob, ok_params)
        pd.replace_data(idx, P.replace_plugin_blob(rec, new_blob))
        for k, v in ok_params.items():
            if k in bad:
                rep.reject(f"{label}: Compressor.{k}", "Wert konnte nicht geschrieben werden")
                continue
            meta = P.COMPRESSOR_PARAMS[k]
            rep.write(
                f"{label}: Compressor.{meta['name']}",
                v,
                "strukturell",
                chunk=idx,
                param_id=meta["id"],
                unit=meta["unit"],
                blob_offset=0x18 + 4 * (meta["id"] + 1),
                encoding="float32 LE",
                note="Blob-Layout belegt (.pst = Projekt-Blob); Öffnen in Logic mit "
                "geändertem Wert noch nicht nachgewiesen",
            )
        if not eff.get("bypass"):
            rep.template(f"{label}: Compressor Bypass", "unverändert aus Seed (Bit nicht belegt)")
    for slot_no, s in fx_slots.items():
        if slot_no not in wanted:
            rep.reject(
                f"{label}: Seed-Effekt {s.get('plugin_name')} (Slot "
                f"{slot_no - P.SLOT_FIRST_AUDIO_FX + 1})",
                "nicht im Plan, Entfernen nicht belegt – bleibt aus Seed aktiv",
            )


def _write_markers(pd: P.ProjectData, markers: list[dict[str, Any]], rep: Report) -> None:
    idx = next(
        (
            i
            for i, c in enumerate(pd.chunks)
            if c.name == "EvSq" and any(e.status == P.MARKER_STATUS for e in P.parse_events(c.data))
        ),
        None,
    )
    if idx is None:
        for m in markers:
            rep.reject(
                f"Marker '{m.get('name')}'",
                "Seed hat keine Marker; Anlegen eines "
                "Marker-Tracks nicht belegt (Seed mit einem Marker verwenden)",
            )
        return
    events = P.parse_events(pd.chunks[idx].data)
    mevs = [e for e in events if e.status == P.MARKER_STATUS]
    texts = {c.obj_id: i for i, c in enumerate(pd.chunks) if c.name == "TxSq"}
    for k, m in enumerate(markers):
        if k >= len(mevs):
            rep.reject(
                f"Marker '{m.get('name')}'",
                f"Seed hat nur {len(mevs)} Marker; zusätzliche Marker anlegen nicht belegt",
            )
            continue
        ev = mevs[k]
        head = bytearray(ev.records[0])
        struct.pack_into("<I", head, 4, P.BAR1_TICK + int(m.get("tick", 0)))
        ev.records[0] = bytes(head)
        tid = struct.unpack_from("<I", ev.records[1], 0)[0]
        if tid in texts:
            ti = texts[tid]
            pd.chunks[ti] = P.marker_text_set(pd.chunks[ti], str(m.get("name", "")))
            rep.write(
                f"Marker {k + 1}",
                {"name": m.get("name"), "tick": m.get("tick", 0)},
                "strukturell",
                chunk=idx,
                text_chunk=ti,
            )
        else:
            rep.reject(f"Marker '{m.get('name')}' Text", f"Text-Objekt {tid} nicht gefunden")
    surplus = mevs[len(markers) :]
    if surplus:
        keep = [e for e in events if e not in surplus]
        rep.write(
            f"{len(surplus)} Seed-Marker entfernt",
            len(surplus),
            "strukturell",
            chunk=idx,
            note="qSxT-Texte bleiben als verwaiste Objekte stehen",
        )
        events = keep
    pd.replace_data(idx, P.serialize_events(events))


def _verify(rep: Report, assignments: list) -> None:
    """Prüft die Noten, Instrumente und Effektparameter aus der erzeugten Datei."""
    rb = rep.read_back or {}
    regions = {r["evsq_index"]: r for r in rb.get("regions", [])}
    strips = {strip["channel"]: strip["slots"] for strip in rb.get("channel_strips", [])}
    checks = []
    for t, st in assignments:
        r = regions.get(st["evsq_index"])
        off = st["region_position"] - P.REGION_ORIGIN
        channel = t.get("midi_channel") or 1
        want = sorted(
            (P.BAR1_TICK + int(n["tick"]) - off, n["pitch"], n["velocity"], n["length"], channel)
            for n in t.get("notes", [])
            if int(n["tick"]) >= off
        )
        got = sorted(
            (n["position"], n["pitch"], n["velocity"], n["length"], n["channel"])
            for n in (r or {}).get("notes", [])
        )
        slots = {slot["slot"]: slot for slot in strips.get(st["channel"], [])}
        seed_instrument = st["instrument"]
        instrument_matches = bool(
            seed_instrument and slots.get(seed_instrument["slot"]) == seed_instrument
        )
        effects_match = True
        for effect in t.get("effects", []):
            index = P.SLOT_FIRST_AUDIO_FX - 1 + effect["slot"]
            slot = slots.get(index, {})
            expected = effect["plugin"].split(":", 1)[-1].casefold()
            if str(slot.get("plugin_name", "")).casefold() != expected:
                effects_match = False
                continue
            actual = slot.get("parameters", {})
            for key, value in effect["params"].items():
                read_value = actual.get(key, {}).get("value")
                if (
                    read_value is None
                    or not isinstance(value, (int, float))
                    or not math.isclose(read_value, value, abs_tol=0.0001)
                ):
                    effects_match = False
        checks.append(
            {
                "track": t.get("name"),
                "notes_match": want == got,
                "notes": len(got),
                "instrument_matches": instrument_matches,
                "effects_match": effects_match,
            }
        )
        if want != got or not instrument_matches or not effects_match:
            rep.reject(f"Spur '{t.get('name')}': Rücklesen", "Datei weicht von den Sollwerten ab")
    rb["verification"] = checks


# ---------------------------------------------------------------- experimentell


def _experimental_transplant(
    pd: P.ProjectData,
    t: dict[str, Any],
    ident: dict[str, Any],
    seed_tracks: list[dict[str, Any]],
    used: set[int],
    rep: Report,
) -> dict[str, Any] | None:
    """EXPERIMENTELL: Instrument-Record aus Patch-#Root.cst (Chunk-Format) in einen
    freien Seed-Kanal übertragen. Nur der Instrument-Slot; Effektkette/bplists bleiben.

    Unbelegt: Felder @0x4c, @0x74, @0x92/@0x96 des Records (aus dem Patch übernommen),
    UUID-Neuvergabe, Environment-/MetaData-Konsistenz. Logic-Test ausstehend (V1).
    """
    path = ident.get("path")
    if ident.get("format") != "chunk" or not path:
        rep.reject(
            f"Spur '{t.get('name')}': experimenteller Transfer",
            "nur für Patch-Kanalzüge im Chunk-Format (Logic 11/12-.patch) möglich; "
            f"Quelle ist {ident.get('format')}",
        )
        return None
    rec = cst_mod.instrument_record(path)
    free = next((s for s in seed_tracks if s["track_no"] not in used and s.get("instrument")), None)
    if rec is None or free is None:
        rep.reject(
            f"Spur '{t.get('name')}': experimenteller Transfer",
            "kein Instrument-Record oder keine freie Seed-Spur",
        )
        return None
    idx = free["instrument"]["chunk_index"]
    new = bytearray(rec)
    struct.pack_into("<I", new, 0, 0x1A8)
    new += uuid.uuid1().bytes + bytes(4)
    pd.replace_data(idx, bytes(new))
    used.add(free["track_no"])
    rep.write(
        f"Spur '{t.get('name')}': Instrument (EXPERIMENTELL)",
        ident.get("exs") or path,
        "experimentell",
        chunk=idx,
        seed_track=free["track_no"],
        note="Patch-Blob byte-gleich übernommen; Logic-Öffnung ungeprüft",
    )
    return free
