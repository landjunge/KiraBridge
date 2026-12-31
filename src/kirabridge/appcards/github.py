"""Explicit, data-only update from the official Atlas. No network during lookup."""

import gzip
import io
import json
import os
import re
import tarfile
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

import httpx

from kirabridge.private_files import write_private
from kirabridge.windows_package import package_lock

from . import library, package, runtime, schema, search, status

REPO = "landjunge/KiraBridge-App-Atlas"
HEAD = f"https://api.github.com/repos/{REPO}/commits/main"
MAX_DOWNLOAD = 64 * 1024**2
MAX_EXPANDED = 256 * 1024**2


def require(ok, message):
    if not ok:
        raise schema.CardError(message)


def fetch(client, url, limit, accept):
    with client.stream(
        "GET", url, headers={"Accept": accept, "Accept-Encoding": "identity"}
    ) as response:
        response.raise_for_status()
        require(
            response.headers.get("content-encoding", "identity") == "identity",
            "unexpected encoding",
        )
        data = bytearray()
        for chunk in response.iter_bytes():
            require(len(data) + len(chunk) <= limit, "Atlas download too large")
            data.extend(chunk)
        return bytes(data)


def extract(raw, commit, platform, stage):
    prefix = f"KiraBridge-App-Atlas-{commit}/dist/{platform}/"
    (stage / "search").mkdir(mode=0o700)
    # Bound expanded bytes, including skipped drafts. Never extract paths from the tar.
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        expanded = stream.read(MAX_EXPANDED + 1)
    require(len(expanded) <= MAX_EXPANDED, "expanded Atlas archive too large")
    seen = set()
    with tarfile.open(fileobj=io.BytesIO(expanded), mode="r:") as archive:
        for member in archive:
            if not member.name.startswith(prefix):
                continue
            name = member.name[len(prefix) :]
            if member.isdir() and name == "search":
                continue
            match = re.fullmatch(
                r"(?:search/)?([a-zA-Z0-9._-]+)-([1-9][0-9]*)\.(kbcard|json)", name
            )
            if name not in ("SHA256SUMS", "search/index.json"):
                require(
                    match and name.startswith("search/") == name.endswith(".json"),
                    "unexpected Atlas path",
                )
                schema.ident(match[1], "Atlas card id")
            require(
                member.isreg() and not member.sparse and name.casefold() not in seen,
                "invalid or duplicate Atlas file",
            )
            seen.add(name.casefold())
            limit = search.MAX_COMPANION if name.endswith(".json") else package.MAX_TOTAL
            require(0 <= member.size <= limit, "Atlas file too large")
            write_private(stage / name, archive.extractfile(member).read())


def pack(stage):
    # Deterministic, stored (uncompressed) data. No repository sources or scripts.
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for path in sorted(stage.rglob("*"), key=lambda p: p.relative_to(stage).as_posix()):
            if path.is_file():
                info = zipfile.ZipInfo(path.relative_to(stage).as_posix())
                info.create_system = 3
                archive.writestr(info, path.read_bytes())
    return data.getvalue()


@lru_cache(maxsize=3)
def generation(path, stamp, platform):
    """Observe one file per generation, validating the bytes again after any disk change.

    Returns the usable cards and the reasons for packages this KiraBridge cannot run yet.
    Those stay in the generation: a later KiraBridge picks them up without a new download.
    """
    require(stamp[-1] <= MAX_EXPANDED, "Atlas generation too large")
    raw = path.read_bytes()
    require(schema.digest(raw) == path.name[41:], "changed Atlas generation")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            require(
                all(
                    i.compress_type == zipfile.ZIP_STORED
                    and i.file_size <= package.MAX_TOTAL
                    and i.file_size == i.compress_size
                    for i in archive.infolist()
                ),
                "invalid Atlas storage",
            )
            lines = archive.read("SHA256SUMS").decode("utf-8").splitlines()
            library.parse_manifest(path, lines, platform)  # refuses malformed or repeated names
            listed = [
                pair
                for line in lines
                for pair in library.parse_manifest(path, [line], platform).items()
            ]
            index = json.loads(archive.read("search/index.json"))
            rows = {row["package"]: row for row in index["entries"]}
            names = ["SHA256SUMS", "search/index.json"]
            require(
                listed
                and index["format"] == search.FORMAT
                and len(listed) == len(rows) == len(index["entries"]),
                "incomplete Atlas manifest",
            )
            entries, skipped = {}, {}
            for cid, entry in sorted(listed, key=lambda pair: pair[1].version):
                filename = entry.path.name
                raw_card = archive.read(filename)
                require(schema.digest(raw_card) == entry.digest, f"{cid}: checksum mismatch")
                try:
                    item = entry.check(package.load(raw_card))
                except schema.UnsupportedCard as exc:
                    item = None
                    skipped[cid] = {"card_id": cid, "version": entry.version, "reason": str(exc)}
                card = item and item["card"]
                require(
                    item is None
                    or card["format"] == schema.FORMAT_2
                    and not status.missing_evidence(card, item["receipts"]),
                    f"{cid}: missing native evidence",
                )
                row = rows[filename]
                side = entry.path.with_suffix(".json").name
                names.extend([filename, "search/" + side])
                data = archive.read("search/" + side)
                require(
                    len(data) <= search.MAX_COMPANION
                    and row["package_sha256"] == entry.digest
                    and row["search"] == side
                    and row["search_sha256"] == schema.digest(data),
                    f"{cid}: invalid search binding",
                )
                if item is None:
                    continue
                doc = json.loads(data)
                require(
                    doc["format"] == search.FORMAT
                    and doc["card"]
                    == {
                        "id": cid,
                        "version": entry.version,
                        "platform": platform,
                        "package_sha256": entry.digest,
                    }
                    and doc["app"]["id"] == card["app"]["id"],
                    f"{cid}: wrong search identity",
                )
                actions = search.enrichment(card, doc)
                require(
                    len(actions) == len(card["actions"]) == len(doc["actions"]),
                    f"{cid}: invalid action digest",
                )
                entries[cid] = entry._replace(packed=(item, doc))
                skipped.pop(cid, None)
            require(sorted(names) == sorted(archive.namelist()), "unexpected Atlas files")
            return entries, list(skipped.values())
    except (
        zipfile.BadZipFile,
        RuntimeError,
        KeyError,
        AttributeError,
        TypeError,
        IndexError,
    ) as exc:
        raise schema.CardError("invalid Atlas generation") from exc


def carry_over(stage, previous, skipped):
    """Keep the version in use when its successor needs functions this KiraBridge lacks."""
    kept = [previous[row["card_id"]] for row in skipped if row["card_id"] in previous]
    if not kept:
        return False
    manifest = stage / "SHA256SUMS"
    index_path = stage / "search" / "index.json"
    lines = manifest.read_text(encoding="utf-8").splitlines()
    index = json.loads(index_path.read_bytes())
    for entry in kept:
        name, side = entry.path.name, entry.path.with_suffix(".json").name
        if (stage / name).exists():
            continue
        # entry.path is <generation file>/<package name>; the generation was just validated.
        with zipfile.ZipFile(entry.path.parent) as archive:
            data, companion = archive.read(name), archive.read("search/" + side)
        require(schema.digest(data) == entry.digest, "changed Atlas generation")
        write_private(stage / name, data)
        write_private(stage / "search" / side, companion)
        lines.append(f"{entry.digest}  {name}")
        index["entries"].append(
            {
                "package": name,
                "package_sha256": entry.digest,
                "search": side,
                "search_sha256": schema.digest(companion),
            }
        )
    manifest.unlink()
    index_path.unlink()
    write_private(manifest, "\n".join(lines) + "\n")
    write_private(index_path, schema.canonical(index))
    return True


def prepare(tmp, stage, pin, platform):
    raw = pack(stage)
    token = pin + "-" + schema.digest(raw)
    path = Path(tmp) / token
    write_private(path, raw)
    return raw, token, path, *generation(path, library.regular_stamp(path), platform)


def compare(root, platform, items):
    previous = library.imported(root, platform)
    require(previous.keys() <= items.keys(), "Atlas update would remove installed cards")
    public = library.published(root, platform)
    expected = {cid: item["sha256"] for cid, item in items.items()}
    counts = dict(added=0, updated=0, unchanged=0, local=0)
    for cid, item in items.items():
        card = item["card"]
        if cid in public:
            old = public[cid].read()
            version = old["card"]["version"]
            require(
                card["version"] >= version and old["card"]["app"]["id"] == card["app"]["id"],
                f"{cid}: downgrade or identity change",
            )
            if card["version"] == version:
                require(library._covers(item, old), f"{cid}: conflicting version or lost evidence")
        folder = root / platform / cid
        local = max(folder.glob("*.kbcard"), key=library._order, default=None)
        if local:
            local_item = package.read(local)
            require(
                local_item["card"]["app"]["id"] == card["app"]["id"]
                and local_item["card"]["id"] == cid
                and local_item["card"]["platform"] == platform
                and local_item["card"]["version"] == library._order(local),
                f"{cid}: local identity conflict",
            )
            if library._order(local) >= card["version"]:
                expected[cid] = local_item["sha256"]
                counts["local"] += 1
                continue
        if cid not in public and not local:
            counts["added"] += 1
        elif cid in public and public[cid].digest == item["sha256"]:
            counts["unchanged"] += 1
        else:
            counts["updated"] += 1
    return counts, expected


def update(root: Path, expected=None):
    platform = runtime.host_platform()
    require(platform in ("macos", "windows"), "no published Atlas distribution for this platform")
    base = library.github_root(root, platform)
    require(not base.parent.is_symlink() and not base.is_symlink(), "linked Atlas root")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (
        package_lock(base),
        httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client,
    ):
        pin = fetch(client, HEAD, 256, "application/vnd.github.sha").decode("ascii").strip()
        require(
            re.fullmatch("[0-9a-f]{40}", pin) and (expected is None or pin == expected),
            "unexpected Atlas main commit",
        )
        raw = fetch(
            client,
            f"https://codeload.github.com/{REPO}/tar.gz/{pin}",
            MAX_DOWNLOAD,
            "application/octet-stream",
        )
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            stage = Path(tmp) / "candidate"
            stage.mkdir(mode=0o700)
            extract(raw, pin, platform, stage)
            names = [p.name.rpartition("-")[0] for p in stage.glob("*.kbcard")]
            require(len(names) == len(set(names)), "Atlas lists a card more than once")
            raw_pack, token, prepared, candidate, skipped = prepare(tmp, stage, pin, platform)
            if carry_over(stage, library.imported(root, platform), skipped):
                raw_pack, token, prepared, candidate, skipped = prepare(tmp, stage, pin, platform)
            skipped = [
                row | {"kept_version": candidate[row["card_id"]].version}
                if row["card_id"] in candidate
                else row
                for row in skipped
            ]
            require(candidate, "no Atlas card fits this KiraBridge")
            dest = base / token
            items = {cid: entry.packed[0] for cid, entry in candidate.items()}
            counts, expected_active = compare(root, platform, items)
            # Exercise the actual selector and RAM postings before publishing any change.
            revision = search._Revision()
            _, catalog = search._build(root, platform, revision, None, True, candidate)
            require(
                revision.unchanged()
                and all(
                    catalog.by_id.get(cid, {}).get("sha256") == digest
                    for cid, digest in expected_active.items()
                ),
                "Atlas catalog changed or incomplete before activation",
            )
            if dest.exists():
                require(
                    library.regular_stamp(dest)[-1] == len(raw_pack)
                    and dest.read_bytes() == raw_pack,
                    "modified Atlas generation",
                )
            else:
                prepared.rename(dest)
            pointer = base / "current"
            if not pointer.exists() or pointer.read_bytes() != token.encode():
                temp = Path(tmp) / "current"
                write_private(temp, token)
                os.replace(temp, pointer)
        return {
            "repository": REPO,
            "commit": pin,
            "platform": platform,
            "verified": len(items),
            "indexed": len(catalog.by_id),
            "skipped": skipped,
            **counts,
        }
