"""Compare a displayed duration with an independent, complete PCM frame count."""

import re
import wave

from .profiles import DURATION
from .resolver import Unresolved, normalize, one


def wav_duration(path):
    if (
        path.suffix.lower() != ".wav"
        or not path.is_file()
        or path.stat().st_size > 32 * 1024 * 1024
    ):
        raise Unresolved("unsupported_fixture")
    try:
        with wave.open(str(path), "rb") as wav:
            count, rate = wav.getnframes(), wav.getframerate()
            if rate <= 0 or count <= 0 or count % rate:
                raise Unresolved("non_integral_duration")
            size = wav.getnchannels() * wav.getsampwidth()
            if count * size > 32 * 1024 * 1024 or len(wav.readframes(count)) != count * size:
                raise Unresolved("incomplete")
            return count // rate
    except (wave.Error, EOFError) as exc:
        raise Unresolved("invalid_wave") from exc


async def duration(ax, nodes, expected):
    candidates = []
    for node in nodes.values():
        if node["role"] != "AXStaticText":
            continue
        if node.get("description_truncated") or node.get("title_truncated"):
            raise Unresolved("incomplete")
        labels = {normalize(node.get(attr, "")) for attr in ("description", "title")}
        for lang, label in DURATION.items():
            if normalize(label) in labels:
                candidates.append((node, lang))
    field, language = one(candidates)
    value = (await ax.text(field)).strip()
    if not re.fullmatch(r"(?:[0-9]{1,3}:)?[0-5][0-9]:[0-5][0-9]", value):
        raise Unresolved("invalid_duration")
    seconds = 0
    for part in value.split(":"):
        seconds = seconds * 60 + int(part)
    if seconds != expected:
        raise Unresolved("mismatch")
    return [field], {"language": language, "seconds": seconds, "evidence": "ax_and_pcm"}
