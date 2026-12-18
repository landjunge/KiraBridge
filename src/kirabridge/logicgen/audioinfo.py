"""Audio-Header lesen (nur Standardbibliothek, nur Lesen).

Unterstützt WAV (RIFF/RF64/WAVE_FORMAT_EXTENSIBLE), AIFF/AIFC (auch Space-Designer-.SDIR,
die intern AIFF sind) und CAF. Gelesen werden nur die Header-Chunks, nie die Audiodaten.
Erkennt Formate am Inhalt (Magic), nicht an der Dateiendung – Logic-Samples liegen teils
ohne Endung vor.

Rückgabe von ``read_audio_info`` ist immer ein JSON-serialisierbares dict. Bei einem nicht
lesbaren Format enthält es ``readable: False`` und einen konkreten ``error``.
"""

from __future__ import annotations

import math
import os
import struct
from typing import Any

_WAV_CODECS = {
    0x0001: "pcm",
    0x0003: "float",
    0x0006: "alaw",
    0x0007: "ulaw",
    0x0002: "adpcm",
    0x0011: "ima-adpcm",
    0x0055: "mp3",
    0xFFFE: "extensible",
}

_CAF_CODECS = {
    b"lpcm": "pcm",
    b"aac ": "aac",
    b"alac": "alac",
    b"ima4": "ima-adpcm",
    b"ulaw": "ulaw",
    b"alaw": "alaw",
    b"MAC3": "mace3",
    b"MAC6": "mace6",
    b".mp3": "mp3",
}


def _ext80(b: bytes) -> float:
    """IEEE 754 80-bit extended (big-endian) -> float (AIFF-Samplerate)."""
    exp, hi, lo = struct.unpack(">HII", b)
    sign = -1.0 if exp & 0x8000 else 1.0
    exp &= 0x7FFF
    if exp == 0 and hi == 0 and lo == 0:
        return 0.0
    if exp == 0x7FFF:
        return float("inf")
    mant = (hi << 32) | lo
    return sign * mant * math.pow(2.0, exp - 16383 - 63)


def sniff_format(head: bytes) -> str | None:
    if len(head) < 12:
        return None
    if head[:4] in (b"RIFF", b"RF64", b"BW64") and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"FORM" and head[8:12] in (b"AIFF", b"AIFC"):
        return "aifc" if head[8:12] == b"AIFC" else "aiff"
    if head[:4] == b"caff":
        return "caf"
    if head[:4] == b"AAZ\x11" or head[:3] == b"AAZ":
        return "alchemy-aaz"
    if head[:4] == b"fLaC":
        return "flac"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:3] == b"ID3" or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "mp3"
    if head[4:8] in (b"TBOS", b"SOBT") or head[16:20] in (b"TBOS", b"SOBT", b"JBOS", b"SOBJ"):
        return "exs-like"
    return None


def _result(path: str, fmt: str, **kw: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "format": fmt,
        "readable": True,
        "codec": None,
        "sample_rate": None,
        "channels": None,
        "bit_depth": None,
        "frames": None,
        "duration_s": None,
        "root_note": None,
        "loops": [],
        "error": None,
    }
    out.update(kw)
    if out["frames"] is not None and out["sample_rate"]:
        out["duration_s"] = round(out["frames"] / out["sample_rate"], 6)
    return out


def _parse_wav(f, size: int, path: str) -> dict[str, Any]:
    head = f.read(12)
    rf64 = head[:4] in (b"RF64", b"BW64")
    pos = 12
    fmt_info: dict[str, Any] = {}
    data_size = None
    ds64_data = None
    root = None
    loops: list[dict[str, Any]] = []
    for _ in range(256):
        if pos + 8 > size:
            break
        f.seek(pos)
        ch = f.read(8)
        if len(ch) < 8:
            break
        cid, csz = ch[:4], struct.unpack("<I", ch[4:])[0]
        if cid == b"ds64":
            body = f.read(min(csz, 64))
            if len(body) >= 16:
                ds64_data = struct.unpack("<Q", body[8:16])[0]
        elif cid == b"fmt ":
            body = f.read(min(csz, 64))
            if len(body) < 16:
                raise ValueError("fmt-Chunk zu kurz")
            tag, chans, rate, _br, align, bits = struct.unpack("<HHIIHH", body[:16])
            codec_tag = tag
            if tag == 0xFFFE and len(body) >= 26:
                # SubFormat-GUID: erste 2 Bytes sind der eigentliche Formatcode
                codec_tag = struct.unpack("<H", body[24:26])[0]
            fmt_info = {
                "codec": _WAV_CODECS.get(codec_tag, f"wav-0x{codec_tag:04x}"),
                "channels": chans,
                "sample_rate": rate,
                "bit_depth": bits,
                "_align": align,
            }
        elif cid == b"data":
            data_size = ds64_data if (rf64 and csz == 0xFFFFFFFF and ds64_data) else csz
            if fmt_info:
                # Nach data stehen evtl. noch smpl-Chunks; weiterlesen, aber Daten überspringen
                pass
        elif cid == b"smpl":
            body = f.read(min(csz, 36 + 24 * 32))
            if len(body) >= 36:
                unity = struct.unpack("<I", body[12:16])[0]
                root = unity if unity < 128 else None
                n = struct.unpack("<I", body[28:32])[0]
                for i in range(min(n, 32)):
                    o = 36 + 24 * i
                    if o + 24 > len(body):
                        break
                    _cue, ltype, start, end, _frac, count = struct.unpack(
                        "<IIIIII", body[o : o + 24]
                    )
                    loops.append({"start": start, "end": end, "type": ltype, "count": count})
        pos += 8 + csz + (csz & 1)
    if not fmt_info:
        raise ValueError("WAV ohne fmt-Chunk")
    align = fmt_info.pop("_align") or 0
    frames = (data_size // align) if (data_size is not None and align) else None
    return _result(path, "wav", frames=frames, root_note=root, loops=loops, **fmt_info)


def _parse_aiff(f, size: int, path: str, fmt: str) -> dict[str, Any]:
    f.seek(12)
    pos = 12
    info: dict[str, Any] = {}
    root = None
    loops: list[dict[str, Any]] = []
    markers: dict[int, int] = {}
    inst = None
    while pos + 8 <= size:
        f.seek(pos)
        ch = f.read(8)
        if len(ch) < 8:
            break
        cid, csz = ch[:4], struct.unpack(">I", ch[4:])[0]
        if cid == b"COMM":
            body = f.read(min(csz, 64))
            chans, frames, bits = struct.unpack(">hIh", body[:8])
            rate = _ext80(body[8:18])
            codec = "pcm"
            if fmt == "aifc" and len(body) >= 22:
                ctype = body[18:22]
                codec = {
                    b"NONE": "pcm",
                    b"sowt": "pcm-le",
                    b"fl32": "float",
                    b"FL32": "float",
                    b"fl64": "float",
                    b"ima4": "ima-adpcm",
                    b"ulaw": "ulaw",
                    b"alaw": "alaw",
                }.get(ctype, ctype.decode("latin-1").strip())
            info = {
                "channels": chans,
                "frames": frames,
                "bit_depth": bits,
                "sample_rate": int(rate) if rate == int(rate) else rate,
                "codec": codec,
            }
        elif cid == b"INST":
            body = f.read(min(csz, 20))
            if len(body) >= 20:
                base = body[0]
                root = base if base < 128 else None
                sus_mode, sus_b, sus_e = struct.unpack(">hhh", body[8:14])
                inst = (sus_mode, sus_b, sus_e)
        elif cid == b"MARK":
            body = f.read(min(csz, 65536))
            if len(body) >= 2:
                n = struct.unpack(">H", body[:2])[0]
                o = 2
                for _ in range(n):
                    if o + 7 > len(body):
                        break
                    mid, mpos = struct.unpack(">hI", body[o : o + 6])
                    slen = body[o + 6]
                    markers[mid] = mpos
                    o += 6 + 1 + slen
                    if (1 + slen) % 2:
                        o += 1
        elif cid == b"SSND":
            pass
        pos += 8 + csz + (csz & 1)
    if not info:
        raise ValueError(f"{fmt.upper()} ohne COMM-Chunk")
    if inst and inst[0] in (1, 2):
        loops.append(
            {
                "start": markers.get(inst[1]),
                "end": markers.get(inst[2]),
                "type": "forward" if inst[0] == 1 else "pingpong",
            }
        )
    return _result(path, fmt, root_note=root, loops=loops, **info)


def _parse_caf(f, size: int, path: str) -> dict[str, Any]:
    f.seek(8)
    pos = 8
    info: dict[str, Any] = {}
    data_size = None
    packets = None
    valid_frames = None
    while pos + 12 <= size:
        f.seek(pos)
        ch = f.read(12)
        if len(ch) < 12:
            break
        ctype = ch[:4]
        csz = struct.unpack(">q", ch[4:12])[0]
        if ctype == b"desc":
            body = f.read(32)
            rate, fid, _flags, bpp, fpp, cpf, bpc = struct.unpack(">d4sIIIII", body)
            info = {
                "sample_rate": int(rate) if rate == int(rate) else rate,
                "codec": _CAF_CODECS.get(fid, fid.decode("latin-1")),
                "channels": cpf,
                "bit_depth": bpc or None,
                "_bpp": bpp,
                "_fpp": fpp,
            }
        elif ctype == b"pakt":
            body = f.read(24)
            if len(body) >= 24:
                packets, valid_frames, _prime, _rem = struct.unpack(">qqii", body)
        elif ctype == b"data":
            data_size = (size - pos - 12) if csz == -1 else csz
            data_size -= 4  # edit count
            if csz == -1:
                break
        if csz < 0:
            break
        pos += 12 + csz
    if not info:
        raise ValueError("CAF ohne desc-Chunk")
    bpp = info.pop("_bpp")
    fpp = info.pop("_fpp")
    frames = None
    if valid_frames is not None and valid_frames > 0:
        frames = valid_frames
    elif bpp and fpp and data_size is not None:
        frames = (data_size // bpp) * fpp
    elif packets is not None and fpp:
        frames = packets * fpp
    return _result(path, "caf", frames=frames, **info)


def read_audio_info(path: str) -> dict[str, Any]:
    """Liest nur den Header einer Audiodatei. Wirft nie; Fehler stehen in ``error``."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(32)
            fmt = sniff_format(head)
            f.seek(0)
            if fmt == "wav":
                return _parse_wav(f, size, path)
            if fmt in ("aiff", "aifc"):
                return _parse_aiff(f, size, path, fmt)
            if fmt == "caf":
                return _parse_caf(f, size, path)
    except (OSError, ValueError, struct.error) as exc:
        return {
            "format": None,
            "readable": False,
            "error": f"Header nicht lesbar: {type(exc).__name__}: {exc}",
        }
    reason = {
        "alchemy-aaz": "Alchemy-.aaz (proprietäres Apple-Format, Header nicht dokumentiert)",
        "flac": "FLAC wird nicht ausgewertet",
        "mp4": "MPEG-4/M4A wird nicht ausgewertet (optional afinfo)",
        "mp3": "MP3 wird nicht ausgewertet",
        "exs-like": "Kein Audio: EXS/Ultrabeat-Datenblock",
    }.get(fmt or "", "Unbekanntes Format (keine WAV/AIFF/CAF-Signatur)")
    return {"format": fmt, "readable": False, "error": reason}


def read_audio_info_afinfo(path: str) -> dict[str, Any]:
    """Optionaler Rückfall über /usr/bin/afinfo (nur auf Anforderung, nicht im Scan)."""
    import re
    import subprocess

    try:
        out = subprocess.run(
            ["/usr/bin/afinfo", path], capture_output=True, text=True, timeout=20, check=False
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return {"format": None, "readable": False, "error": f"afinfo fehlgeschlagen: {exc}"}
    m_rate = re.search(r"(\d+) ch, (\d+) Hz, '(\w+)'", out)
    m_dur = re.search(r"estimated duration: ([\d.]+) sec", out)
    if not m_rate:
        return {"format": None, "readable": False, "error": "afinfo: keine Formatzeile"}
    return {
        "format": "afinfo",
        "readable": True,
        "codec": m_rate.group(3),
        "channels": int(m_rate.group(1)),
        "sample_rate": int(m_rate.group(2)),
        "bit_depth": None,
        "frames": None,
        "duration_s": float(m_dur.group(1)) if m_dur else None,
        "root_note": None,
        "loops": [],
        "error": None,
    }
