"""Bounded PCM WAV metering. No audio leaves the caller's process."""

import math
import struct

MAX_BYTES = 64 * 1024 * 1024
MAX_FRAMES = 2_000_000


def _pcm(data):
    if not isinstance(data, bytes) or not 44 <= len(data) <= MAX_BYTES:
        raise ValueError("Expected WAV bytes up to 64 MiB")
    tag, size, kind = struct.unpack_from("<4sI4s", data)
    if tag != b"RIFF" or kind != b"WAVE" or size + 8 != len(data):
        raise ValueError("Invalid RIFF/WAVE length or signature")
    chunks = {}
    pos = 12
    for _ in range(1024):
        if pos == len(data):
            break
        if pos + 8 > len(data):
            raise ValueError("Truncated WAV chunk")
        name, length = struct.unpack_from("<4sI", data, pos)
        pos += 8
        end = pos + length
        if end > len(data) or name in chunks:
            raise ValueError("Truncated or duplicate WAV chunk")
        if name in (b"fmt ", b"data"):
            chunks[name] = memoryview(data)[pos:end]
        pos = end + (length % 2 if end < len(data) else 0)
    if pos != len(data) or len(chunks.get(b"fmt ", ())) < 16 or not chunks.get(b"data"):
        raise ValueError("Missing or excessive WAV chunks")
    fmt, audio = chunks[b"fmt "], chunks[b"data"]
    code, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", fmt)
    if code == 65534 and len(fmt) >= 40:
        extra, valid = struct.unpack_from("<HH", fmt, 16)
        if (
            extra == 22
            and valid == bits
            and fmt[24:40] == bytes.fromhex("0100000000001000800000aa00389b71")
        ):
            code = 1
    if code != 1 or channels not in (1, 2) or bits not in (8, 16, 24, 32):
        raise ValueError("Expected mono or stereo integer PCM at 8, 16, 24 or 32 bits")
    if not rate or align != channels * (bits // 8) or byte_rate != rate * align:
        raise ValueError("Invalid PCM format")
    if len(audio) % align or len(audio) // align > MAX_FRAMES:
        raise ValueError("Incomplete frames or more than 2000000 frames. Supply a shorter excerpt.")
    return audio, channels, rate, bits, len(audio) // align


def _db(linear):
    return round(20 * math.log10(linear), 4) if linear else None


def analyze(data: bytes) -> dict:
    """Measure all frames. Null levels represent silence, null ratios undefined values."""
    audio, channels, rate, bits, frames = _pcm(data)
    scale = 1 << (bits - 1)
    peak, rails, squares, sums = ([0, 0] for _ in range(4))
    cross = left = 0
    if bits == 24:
        samples = (
            int.from_bytes(audio[i : i + 3], "little", signed=True) for i in range(0, len(audio), 3)
        )
    else:
        fmt = {8: "<B", 16: "<h", 32: "<i"}[bits]
        offset = 128 if bits == 8 else 0
        samples = (v - offset for (v,) in struct.iter_unpack(fmt, audio))
    for index, value in enumerate(samples):
        c = index % channels
        peak[c] = max(peak[c], abs(value))
        rails[c] += value == -scale or value == scale - 1
        squares[c] += value * value
        sums[c] += value
        if c:
            cross += left * value
        else:
            left = value
    readings = [
        {
            "channel": "mono" if channels == 1 else ("L", "R")[c],
            "peak_dbfs": _db(peak[c] / scale),
            "rms_dbfs": _db(math.sqrt(squares[c] / frames) / scale),
            "full_scale_samples": rails[c],
        }
        for c in range(channels)
    ]
    balance = correlation = None
    mix, master = [], []
    if channels == 2:
        if all(squares):
            balance = _db(math.sqrt(squares[0] / squares[1]))
        elif any(squares):
            mix.append("Ein Kanal ist stumm. Routing und Panorama prüfen.")
        x, y = (frames * squares[i] - sums[i] ** 2 for i in range(2))
        if x and y:
            correlation = round((frames * cross - sums[0] * sums[1]) / math.sqrt(x * y), 6)
        if balance is not None and abs(balance) >= 3:
            mix.append("Pegelunterschied ab 3 dB. Stereobild und Panorama gegenhören.")
        if correlation is not None and correlation < 0:
            mix.append("Negative Korrelation. Monosumme auf Auslöschungen prüfen.")
    if not any(peak):
        mix.append("Stille. Exportbereich, Mute und Routing prüfen.")
    if any(rails):
        master.append("Vollaussteuerung erreicht. Signalweg auf Übersteuerung prüfen.")
    elif max(peak) / scale > 10 ** (-1 / 20):
        master.append("Weniger als 1 dB Spitzenreserve. True Peak vor Ausgabe messen.")
    if any(peak):
        master.append("LUFS und True Peak für das Ausgabeziel separat messen.")
    return {
        "sample_rate": rate,
        "bits_per_sample": bits,
        "channels": channels,
        "frames": frames,
        "duration_seconds": frames / rate,
        "peak_dbfs": _db(max(peak) / scale),
        "rms_dbfs": _db(math.sqrt(sum(squares) / (frames * channels)) / scale),
        "full_scale_samples": sum(rails),
        "possible_clipping": any(rails),
        "per_channel": readings,
        "balance_db_left_minus_right": balance,
        "correlation": correlation,
        "mix_recommendations": mix,
        "master_recommendations": master,
        "limitations": [
            "Nur übergebene WAV-Daten. Sample-Peak und RMS einschließlich Gleichanteil.",
            "Vollaussteuerung allein beweist kein Clipping.",
            "Keine LUFS- oder True-Peak-Messung. Null bei Stille oder undefiniertem Verhältnis.",
            "Pearson-Korrelation. Kurze Phasenprobleme können unentdeckt bleiben.",
        ],
    }
