"""`kirabridge appcards`: import packages and show what their evidence is worth on this host."""

from pathlib import Path

from . import library, package, runtime, schema, status


def summary(item: dict) -> dict:
    """Status is computed here from receipts and host facts, never taken from the package."""
    card = item["card"]
    unproven = status.missing_evidence(card, item["receipts"])
    result = {
        "id": card["id"],
        "version": card["version"],
        "app": card["app"]["name"],
        "sha256": item["sha256"],
        "actions": len(card["actions"]),
        "with_native_receipt": len(card["actions"]) - len(unproven),
    }
    app, routes = runtime.ranked(item)
    if not routes:
        result["host"] = {"status": "unknown", "reason": "app or language not determined"}
        return result
    counts: dict[str, int] = {}
    for rows in routes.values():
        counts[rows[0]["status"]] = counts.get(rows[0]["status"], 0) + 1
    result["host"] = {
        "version": app["version"],
        "build": app["build"],
        "adapter": runtime.adapter_fingerprint(),
        "actions_by_status": counts,
    }
    return result


def execute(args) -> dict:
    if args.action == "github":
        import tarfile
        import zlib

        import httpx

        from . import github

        try:
            return github.update(runtime.store(), args.commit)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
            EOFError,
            zlib.error,
            tarfile.TarError,
            httpx.HTTPError,
        ) as exc:
            return {"failed": [{"source": github.REPO, "error": str(exc)}]}
    if args.action == "source":
        listed = [str(p) for p in library.sources(runtime.store())]
        for name in args.packages:
            try:
                listed = library.add_source(runtime.store(), Path(name))
            except (OSError, ValueError) as exc:
                return {"sources": listed, "failed": [{"package": name, "error": str(exc)}]}
        return {"sources": listed, "problems": library.sync(runtime.store())}
    if args.action == "list":
        problems = library.sync(runtime.store())
        return {
            "problems": problems,
            "cards": [
                c if "error" in c else summary(c)
                for c in library.cards(runtime.store(), runtime.host_platform())
            ],
        }
    imported, failed = [], []
    for name in args.packages:
        try:
            path = Path(name)
            if path.stat().st_size > package.MAX_TOTAL:
                raise schema.CardError("package too large")
            item = library.add(runtime.store(), path.read_bytes())
            imported.append({**summary(item), "imported": item["imported"]})
        except (OSError, ValueError) as exc:
            failed.append({"package": name, "error": str(exc)})
    return {"cards": imported, "failed": failed}
