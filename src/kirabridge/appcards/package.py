"""`.kbcard`: a small deterministic zip with manifest, optional icon and receipts."""

import copy
import io
import json
import re
import zipfile
import zlib
from functools import lru_cache
from pathlib import Path

from . import schema

MAX_FILE = 1_000_000
MAX_TOTAL = 8_000_000
MEMBER = re.compile(r"manifest\.json|icon\.png|receipts/[0-9a-f]{64}\.json")


def build(card, receipts=(), icon=None):
    schema.validate(card)
    members = {"manifest.json": schema.canonical(card)}
    for receipt in receipts:
        raw = schema.canonical(receipt)
        members[f"receipts/{schema.digest(raw)}.json"] = raw
    if icon:
        members["icon.png"] = icon
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name in sorted(members):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3  # same bytes on every platform
            info.external_attr = 0o100644 << 16
            archive.writestr(info, members[name])
    data = out.getvalue()
    load(data)  # never emit a package the importer would reject
    return data


def load(data):
    """Parse untrusted package bytes in memory. Nothing is extracted to disk."""
    if len(data) > MAX_TOTAL:
        raise schema.CardError("package too large")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            names = [i.filename for i in infos]
            if len(names) != len(set(names)) or len(names) > 1000:
                raise schema.CardError("duplicate or too many members")
            if not all(MEMBER.fullmatch(n) for n in names):
                raise schema.CardError("unexpected member")
            sizes = [i.file_size for i in infos]
            if any(s > MAX_FILE for s in sizes) or sum(sizes) > MAX_TOTAL:
                raise schema.CardError("member too large")
            files = {n: archive.read(n) for n in names}
        card = schema.validate(json.loads(files["manifest.json"]))
        receipts = []
        for name, raw in files.items():
            if name.startswith("receipts/"):
                if name != f"receipts/{schema.digest(raw)}.json":
                    raise schema.CardError("receipt checksum mismatch")
                receipts.append(json.loads(raw))
    except schema.CardError:
        raise
    except (
        zipfile.BadZipFile,
        zlib.error,
        NotImplementedError,
        RuntimeError,
        KeyError,
        ValueError,
        RecursionError,
        TypeError,
        AttributeError,
    ) as exc:
        raise schema.CardError(f"unreadable package: {type(exc).__name__}") from exc
    return {
        "card": card,
        "receipts": receipts,
        "icon": files.get("icon.png"),
        "sha256": schema.digest(data),
    }


def read(path):
    path = Path(path)
    if path.stat().st_size > MAX_TOTAL:
        raise schema.CardError("package too large")
    return load(path.read_bytes())


@lru_cache(maxsize=1)
def _active(data: bytes):
    return load(data)


def read_active(path):
    """Reuse validation only for identical bytes. Never reuse a grant or plan."""
    path = Path(path)
    if path.stat().st_size > MAX_TOTAL:
        raise schema.CardError("package too large")
    data = path.read_bytes()
    if len(data) > 256_000:
        return load(data)
    item = _active(data)
    try:
        # Callers may mutate a plan, including nested parameters and receipts.
        return copy.deepcopy(item)
    except RecursionError:
        return load(data)
