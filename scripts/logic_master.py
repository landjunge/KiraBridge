#!/usr/bin/env python3
"""Offline stereo WAV loudness normalization with independent output verification."""

import argparse
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path


def run(cmd, cwd):
    proc = subprocess.run(
        cmd, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace"
    )
    if proc.returncode:
        raise ValueError(proc.stderr[-1200:])
    return proc.stdout


def probe(path, cwd):
    raw = run(
        [
            "/usr/local/bin/ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "wav",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,channels,sample_rate",
            "-of",
            "json",
            str(path),
        ],
        cwd,
    )
    streams = json.loads(raw)["streams"]
    if not streams or streams[0]["channels"] != 2:
        raise ValueError("Eine Stereo-WAV-Datei ist erforderlich.")
    return int(streams[0]["sample_rate"]), streams[0]["codec_name"]


def process(src, cwd, filters, label, destination=None, rate=None):
    stats = label + ".json"
    cmd = [
        "/usr/local/bin/ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-nostats",
        "-v",
        "error",
        "-xerror",
        "-n",
        "-protocol_whitelist",
        "file",
        "-f",
        "wav",
        "-i",
        str(src),
        "-map",
        "0:a:0",
        "-map_metadata",
        "-1",
        "-af",
        filters + ":print_format=json:stats_file=" + stats,
    ]
    if destination:
        cmd.extend(
            [
                "-ar",
                str(rate),
                "-ac",
                "2",
                "-c:a",
                "pcm_s24le",
                "-rf64",
                "auto",
                "-f",
                "wav",
                str(destination),
            ]
        )
    else:
        cmd.extend(["-f", "null", "-"])
    run(cmd, cwd)
    report = json.loads((cwd / stats).read_text())
    fields = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    values = {k: float(report[k]) for k in fields}
    if not all(math.isfinite(v) for v in values.values()):
        raise ValueError("Keine endliche Lautheitsmessung. Stille oder zu kurze Datei prüfen.")
    return values, report["normalization_type"]


def master(args):
    src, dst = args.source.absolute(), args.output.absolute()
    if not src.is_file() or dst.suffix.lower() != ".wav":
        raise ValueError("Eingabedatei und Ausgabe mit Endung .wav erforderlich.")
    if os.path.lexists(dst):
        raise FileExistsError(str(dst) + " existiert bereits.")
    if not (-70 <= args.lufs <= -5 and -9 <= args.tp <= 0 and 1 <= args.lra <= 50):
        raise ValueError("LUFS −70…−5, TP −9…0 dBTP, LRA 1…50 LU.")
    targets = f"loudnorm=I={args.lufs}:TP={args.tp}:LRA={args.lra}"
    with tempfile.TemporaryDirectory(prefix=".logic-master-", dir=str(dst.parent)) as folder:
        cwd = Path(folder)
        tmp = cwd / "master.wav"
        rate, _ = probe(src, cwd)
        before, _ = process(src, cwd, targets, "measure")
        second = targets + (
            ":measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}"
            ":measured_thresh={input_thresh}:offset={target_offset}:linear=true"
        ).format(**before)
        _, mode = process(src, cwd, second, "render", tmp, rate)
        if probe(tmp, cwd) != (rate, "pcm_s24le"):
            raise ValueError("Ausgabeformat weicht von 24 Bit Stereo oder Quellrate ab.")
        after, _ = process(tmp, cwd, targets, "verify")
        result = dict(
            output=str(dst),
            sample_rate=rate,
            channels=2,
            bits=24,
            mode=mode,
            target=dict(lufs=args.lufs, tp=args.tp, lra=args.lra),
            before=before,
            after=after,
        )
        if (
            abs(after["input_i"] - args.lufs) > 0.5
            or after["input_tp"] > args.tp
            or after["input_lra"] > args.lra + 0.5
        ):
            raise ValueError(
                "Zielprüfung fehlgeschlagen, keine Ausgabe. "
                + json.dumps(result, ensure_ascii=False)
            )
        # Same-volume atomic publication, even if a concurrent writer won the race.
        os.link(tmp, dst)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lufs", type=float, default=-14, help="Integrated LUFS ±0.5")
    parser.add_argument("--tp", type=float, default=-1, help="Maximum dBTP")
    parser.add_argument("--lra", type=float, default=11, help="Maximum LU (+0.5 tolerance)")
    try:
        print(json.dumps(master(parser.parse_args()), ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
