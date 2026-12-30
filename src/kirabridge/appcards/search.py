"""Find and describe card actions on the stored catalog.

This is an index over the card packages, not a second registry: parameters, effect, routes
and status always come from the card. Companion files (`search/*.json`, `kb-cardsearch/1`)
in a chosen card source only add texts. They are bound to the package digest and to the
action digest; anything that does not match is ignored.
"""

import json
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

from . import advice, card_state, library, optimal, package, runtime, schema, words
from .status import PROVEN

FORMAT = "kb-cardsearch/1"
MAX_COMPANION = 1_000_000
PAGE = 25
WEIGHTS = {
    "intents": 8,
    "title": 6,
    "thing": 5,
    "capability": 4,
    "app": 4,
    "id": 3,
    "description": 2,
    "parameters": 1,
}
# Only conversational framing may be absent from a partial read match. Never
# drop a requested app, object or operation just because no card mentions it.
_REQUEST_WORDS = frozenset("bitte mir zeig zeige kannst du please me can you could".split())
PATH_APPS = ("com.apple.finder", "com.apple.systemevents")

_lock = threading.Lock()
_index_lock = threading.Lock()
_warm_lock = threading.Lock()
_warming = {}
_catalogs = OrderedDict()  # most recent four (directory, platform) snapshots
_synced: dict = {}  # store -> (signature of the source folders, problems of that sync)


def fold(text: str) -> str:
    text = unicodedata.normalize("NFC", text).casefold()
    for plain, spelled in (("ä", "ae"), ("ö", "oe"), ("ü", "ue")):
        text = text.replace(plain, spelled)
    return text


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", fold(text))


def _nouns(table: dict) -> frozenset:
    return frozenset(fold(german) for german, _ in table.values() if " " not in german)


_THINGS = _nouns(words.THINGS)
_PROPERTIES = _nouns(words.PROPERTIES)


def query_words(text: str) -> list[str]:
    """Search words: without fillers, "Dateigröße" as "datei" and "groesse"."""
    things, properties = _THINGS, _PROPERTIES
    raw = tokens(text)
    found = [t for t in raw if t not in words.FILLERS] or raw
    if "wie" in raw and "gross" in found:
        found = ["groesse" if token == "gross" else token for token in found]
    result = []
    for token in found:
        parts = next(
            (
                (token[:cut], token[cut:])
                for cut in range(3, len(token) - 2)
                if token[cut:] in properties
                and (token[:cut] in things or token[:cut].removesuffix("s") in things)
            ),
            None,
        )
        result += [parts[0].removesuffix("s"), parts[1]] if parts else [token]
    return result


def _stamp(path, stat=os.stat):
    found = stat(path)
    return found.st_dev, found.st_ino, found.st_ctime_ns, found.st_mtime_ns, found.st_size


class _Revision:
    """Track inputs while loading. A hot read checks metadata, never a timer or just the root."""

    def __init__(self):
        self.files = {}
        self.complete = True

    def observe(self, path, stat=os.stat):
        try:
            stamp = _stamp(path, stat)
        except FileNotFoundError:
            stamp = None
        except OSError:
            self.complete = False
            return None
        self.files.setdefault((str(path), stat), stamp)
        return stamp

    def unchanged(self):
        for (path, stat), expected in self.files.items():
            try:
                if _stamp(path, stat) != expected:
                    return False
            except FileNotFoundError:
                if expected is not None:
                    return False
            except OSError:
                return False
        return True


@lru_cache(maxsize=2048)
def _members(folder, stamp):
    """Reuse directory listings only. Check individual file stamps even on in-place edits."""
    with os.scandir(folder) as entries:
        return tuple(sorted((Path(e.path), e.is_dir()) for e in entries))


def members(folder, revision=None):
    try:
        stamp = revision.observe(folder) if revision else _stamp(folder)
        return _members(folder, stamp) if stamp is not None else ()
    except OSError:
        if revision:
            revision.complete = False
        return ()


def files(folder, suffix, revision=None):
    for path, directory in members(folder, revision):
        if not directory and path.name.endswith(suffix):
            try:
                stamp = revision.observe(path) if revision else _stamp(path)
                if stamp is not None:
                    yield path, stamp
            except OSError:
                continue


def sync(root, revision=None, *, configured=None) -> list:
    """Check all sources, including corrected checksums, before using an active card."""
    signature = []
    if configured is None:
        configured = library.sources(root)
    for folder in (root / "incoming", *configured):
        signature.append(folder)
        signature.extend(files(folder, ".kbcard", revision))
        for path, directory in members(folder, revision):
            if directory and path.name != "search":
                signature.extend(files(path, ".kbcard", revision))
        try:
            path = folder / "SHA256SUMS"
            stamp = revision.observe(path) if revision else _stamp(path)
            if stamp is not None:
                signature.append(stamp)
        except OSError:
            pass
    kept = _synced.get(str(root))
    if not kept or kept[0] != signature:
        problems, complete = library.sync_sources(root, configured)
        if not complete:
            _synced.pop(str(root), None)
            if revision:
                revision.complete = False
            return problems
        kept = _synced[str(root)] = (signature, problems)
    return kept[1]


@lru_cache(maxsize=1024)
def _companion(path, stamp, digest=None):
    raw = path.read_bytes()
    if digest is not None and schema.digest(raw) != digest:
        raise schema.CardError("bundled search checksum mismatch")
    return json.loads(raw)


def _wheel_companions(public, revision=None):
    """Bind each generation to its own index, including mixed wheel/Atlas catalogs."""
    groups = {}
    result = {}
    for cid, pair in public.items():
        entry = pair[0]
        if entry.packed:
            result[entry.digest] = (pair[1], entry.packed[1])
            continue
        groups.setdefault(pair[0].path.parent, {})[cid] = pair
    for group in groups.values():
        result.update(_generation_companions(group, revision))
    return result


def _generation_companions(public, revision):
    if not public:
        return {}
    directory = next(iter(public.values()))[0].path.parent / "search"
    index = directory / "index.json"
    if revision:
        revision.observe(directory, os.lstat)
        if revision.observe(index, os.lstat) is None:
            return {}
    try:
        stamp = library.regular_stamp(index)
        if stamp[-1] > MAX_COMPANION or directory.is_symlink():
            return {}
        data = _companion(index, stamp)
        if data.get("format") != FORMAT or not isinstance(data.get("entries"), list):
            return {}
        rows = {r["package"]: r for r in data["entries"]}
        if len(rows) != len(data["entries"]):
            return {}
    except OSError:
        if revision:
            revision.complete = False
        return {}
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return {}
    found = {}
    for cid, (entry, _) in public.items():
        path = directory / entry.path.with_suffix(".json").name
        if revision:
            revision.observe(path, os.lstat)
        try:
            row = rows[entry.path.name]
            if row["package_sha256"] != entry.digest or row["search"] != path.name:
                continue
            stamp = library.regular_stamp(path)
            digest = row["search_sha256"]
            if stamp[-1] > MAX_COMPANION or not isinstance(digest, str):
                continue
            data = _companion(path, stamp, digest)
            if data.get("format") != FORMAT or data.get("card") != {
                "id": cid,
                "platform": entry.platform,
                "version": entry.version,
                "package_sha256": entry.digest,
            }:
                continue
            found[entry.digest] = ((str(path), *stamp, digest), data)
        except OSError:
            if revision:
                revision.complete = False
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            continue
    return found


def companions(root, revision=None, *, configured=None) -> dict:
    """package digest -> (file stamp, data) of every readable companion file."""
    found = {}
    for folder in library.sources(root) if configured is None else configured:
        for path, stamp in files(folder / "search", ".json", revision):
            try:
                if stamp[-1] > MAX_COMPANION:
                    continue
                data = _companion(path, stamp)
                if data.get("format") == FORMAT:
                    found[data["card"]["package_sha256"]] = ((str(path), *stamp), data)
            except OSError:
                if revision:
                    revision.complete = False
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def texts(value) -> dict:
    """{"de": str, "en": str} from untrusted companion data, or nothing."""
    if not isinstance(value, dict):
        return {}
    return {k: v[:400] for k, v in value.items() if k in ("de", "en") and isinstance(v, str)}


def readable(card: dict, action: dict) -> dict:
    """A title for people when neither card nor companion offers a better one."""
    route = action["routes"][0]
    if route["kind"] != "apple_event":
        return {"de": action["title"], "en": action["title"]}
    german, english = words.THINGS.get(route["class"], (route["class"], route["class"]))
    verb = words.VERBS.get(route["command"], (route["command"], route["command"]))
    prop = route.get("property")
    if not prop:
        return {"de": f"{german} {verb[0]}", "en": f"{verb[1].capitalize()} {english}"}
    de_prop, en_prop = words.PROPERTIES.get(prop, (prop, prop))
    return {
        "de": f"{german}: {de_prop} {verb[0]}",
        "en": f"{verb[1].capitalize()} {en_prop} of {english}",
    }


def enrichment(card: dict, data: dict | None) -> dict:
    """action id -> companion entry whose digest matches this card's action."""
    if not data or not isinstance(data.get("actions"), list):
        return {}
    # Older companions supply just the package hash. Explicit identity fields
    # must agree too, even if a different companion copied the route digest.
    origin, app = data.get("card", {}), data.get("app", {})
    if (
        not isinstance(origin, dict)
        or not isinstance(app, dict)
        or any(k in origin and origin[k] != card[k] for k in ("id", "version", "platform"))
        or app.get("id", card["app"]["id"]) != card["app"]["id"]
    ):
        return {}
    actions = {a["id"]: a for a in card["actions"]}
    result = {}
    for entry in data.get("actions", []):
        try:
            action = actions[entry["id"]]
            # The files name no route: the digest must be the one of a route of this card.
            if entry["digest"] in {
                schema.action_digest(card, action, route) for route in action["routes"]
            }:
                result[action["id"]] = entry
        except (KeyError, TypeError):
            continue
    return result


def document(card: dict, action: dict, entry: dict) -> dict:
    title = {**readable(card, action), **texts(entry.get("title"))}
    route = action["routes"][0]
    keywords = entry.get("keywords") if isinstance(entry.get("keywords"), dict) else {}
    intents = [
        phrase
        for source in (action.get("intents", {}), keywords)
        for phrases in source.values()
        if isinstance(phrases, list)
        for phrase in phrases
        if isinstance(phrase, str)
    ]
    # Keep the vocabulary on the specific route. A keyword search is not a
    # synonym for reading, changing or deleting an arbitrary note.
    if route.get("adapter") == "macos.notes":
        intents.append("Notizen Notiz")
        if route["operation"] == "find":
            intents.append("Stichwort Stichwörter Suchbegriff nach durchsuchen suchen finden")
        elif route["operation"] == "edit":
            intents.append("bearbeiten ändern")
    if card["app"]["id"] == "com.apple.iCal":
        if route.get("class") == "event":
            intents.append("Ereignis")
        if route.get("command") == "exists":
            intents.append("existiert vorhanden")
    thing = [route.get("class", ""), route.get("property", ""), route.get("tool", "")]
    thing += words.THINGS.get(route.get("class"), ())
    thing += words.PROPERTIES.get(route.get("property"), ())
    fields = {
        "intents": " ".join(intents),
        "title": f"{action['title']} {title['de']} {title['en']}",
        "thing": " ".join(thing),
        "capability": action.get("capability") or "",
        "app": f"{card['app']['name']} {card['app']['id']}",
        "id": action["id"],
        "description": " ".join(texts(entry.get("description")).values()),
        "parameters": " ".join(action["params"]),
    }
    return {
        "action": action,
        "title": title,
        "entry": entry,
        "words": {name: set(tokens(value)) for name, value in fields.items()},
    }


@lru_cache(maxsize=1024)
def _package(path, stamp):
    return package.read(path)


class Catalog(list):
    """One local snapshot. Posting lists cross package boundaries, never devices."""

    def __init__(self, pairs, version=None, *, revision=None):
        super().__init__(pairs)
        from .retrieval import Index

        self.revision = None
        self.version = version
        try:
            changes = advice.read(version, strict=True)
        except OSError:
            changes = {}
            self.version = None
            if revision:
                revision.complete = False
        self.review = {}
        self.package_states = {}

        def phrases(item, doc):
            key = item["card"]["id"] + "/" + doc["action"]["id"]
            if key not in changes:
                return []
            details = advice.project(changes, item=item, doc=doc).get("advice", {})
            if details.get("review"):
                self.review[key] = tuple(details["review"])
            return details.get("discovery_terms", [])

        self.lookup = Index(self, enrichment=phrases if changes else None)
        self.by_id = {item["card"]["id"]: item for item, _ in self}
        self.actions = {
            (item["card"]["id"], doc["action"]["id"]): doc for item, doc, _ in self.lookup.rows
        }


def _active(folder, revision):
    for directory, is_dir in members(folder, revision):
        if not is_dir:
            continue
        latest = max(
            (
                path
                for path, nested in members(directory, revision)
                if not nested and path.name.endswith(".kbcard")
            ),
            key=library._order,
            default=None,
        )
        if latest is not None and (stamp := revision.observe(latest)) is not None:
            yield directory, latest, stamp


def _wheel(platform, problems, revision=None, *, root, candidate=None):
    if revision and platform == "macos":
        revision.observe(library._BUNDLED.parent, os.lstat)
        revision.observe(library._BUNDLED, os.lstat)
    result = {}
    entries = library.published(root, platform, problems, revision, candidate)
    if revision and problems:
        # library.bundled reports manifest I/O errors through the same list.
        revision.complete = False
    for cid, entry in entries.items():
        if entry.packed:
            result[cid] = (entry, (entry.path.parent.name, entry.digest))
            continue
        if revision:
            revision.observe(entry.path, os.lstat)
        try:
            stamp = library.regular_stamp(entry.path)
            entry.check(_package(entry.path, stamp))
            result[cid] = (entry, stamp)
        except (OSError, ValueError) as exc:
            problems.append(f"{entry.path.name}: {exc}")
            if revision and isinstance(exc, OSError):
                revision.complete = False
    return result


def _selected(folder, revision, public):
    """Use the same newest-version rule as library.card, with local ties."""
    pending = dict(public)
    for directory, path, stamp in _active(folder, revision):
        cid = directory.name
        if cid in public and public[cid][0].version > library._order(path):
            continue
        pending.pop(cid, None)
        yield cid, path, stamp, False
    for cid, (entry, stamp) in pending.items():
        yield cid, entry.path, stamp, True


def prewarm(root=None):
    """Start one read-only background load per store. A normal lookup can always retry."""
    root = Path(runtime.store() if root is None else root)
    key = root, runtime.host_platform()

    def load():
        try:
            index(root, warm=True)
        except Exception:  # noqa: BLE001 - optional optimization, no private paths in logs
            return
        finally:
            with _warm_lock:
                _warming.pop(key, None)

    with _warm_lock:
        if key in _warming:
            return _warming[key]
        thread = threading.Thread(target=load, name="atlas-prewarm", daemon=True)
        _warming[key] = thread
        try:
            thread.start()
        except RuntimeError:
            del _warming[key]
            return None
        return thread


def index(root, *, warm=False) -> Catalog:
    """Share one index between readers. Never hold the execution sync lock while ranking."""
    root = Path(root).resolve()
    platform = runtime.host_platform()
    key = root, platform, library._BUNDLED
    with _index_lock:
        old = _catalogs.get(key)
        if old is not None and old[1].revision.complete and old[1].revision.unchanged():
            _catalogs.move_to_end(key)
            return old[1]
        # An edit during decoding must not bind old bytes to a new snapshot.
        for _ in range(2):
            revision = _Revision()
            packages, catalog = _build(root, platform, revision, old, warm)
            if revision.unchanged():
                catalog.revision = revision
                _catalogs[key] = packages, catalog
                _catalogs.move_to_end(key)
                while len(_catalogs) > 4:
                    _catalogs.popitem(last=False)
                return catalog
        raise schema.CardError("Card catalog changed during lookup. Read the cards again.")


def _build(root, platform, revision, old, warm, candidate=None):
    sources = revision.observe(root / "sources.json")
    revision.observe(root / "evolution.json", os.lstat)
    try:
        configured = library.sources(root, strict=True)
    except OSError:
        revision.complete = False
        configured = []
    if warm:
        # Importing incoming cards can write to the user's store. Only a foreground
        # lookup may do that. Still warm the installed packages and the postings.
        incoming = revision.observe(root / "incoming")
        revision.complete = sources is None and incoming is None and revision.complete
    else:
        with _lock:
            sync(root, revision, configured=configured)
    extra = companions(root, revision, configured=configured)
    public = _wheel(platform, [], revision, root=root, candidate=candidate)
    exported = _wheel_companions(public, revision)
    version = advice.stamp(root)
    packages = {}
    for cid, path, stamp, bundled in _selected(root / platform, revision, public):
        try:
            entry = public[cid][0] if bundled else None
            item = entry.packed[0] if entry and entry.packed else _package(path, stamp)
            card = item["card"]
            if card["platform"] != platform or card["id"] != cid:
                continue
            sha = item["sha256"]
            side, data = exported.get(sha, (None, None))
            if not bundled:
                side, data = extra.get(sha, (side, data))
            prior = old[0].get(path) if old else None
            if prior and prior[:2] == (stamp, side):
                packages[path] = prior
                continue
            found = enrichment(card, data)
            docs = Documents(document(card, a, found.get(a["id"], {})) for a in card["actions"])
            packages[path] = (stamp, side, item, docs)
        except OSError:
            revision.complete = False
        except (ValueError, TypeError, AttributeError):
            continue
    if (
        not old
        or old[1].version != version
        or len(packages) != len(old[0])
        or any(old[0].get(p) is not value for p, value in packages.items())
    ):
        catalog = Catalog([(v[2], v[3]) for v in packages.values()], version, revision=revision)
    else:
        catalog = old[1]
    return packages, catalog


def expansions(token: str) -> set:
    """The token and, at lower weight, what means the same."""
    return {word for group in words.SYNONYMS if token in group for word in group} - {token}


class Documents(list):
    """Build token postings once per package revision. No user queries are cached."""

    def __init__(self, docs):
        super().__init__(docs)
        self.postings = {}
        for number, doc in enumerate(self):
            for field, bag in doc["words"].items():
                for word in bag:
                    self.postings.setdefault(word, []).append((number, field))

    def scores(self, terms):
        totals = {}
        for token, synonyms in terms:
            best = {}
            # Whole words only: "arbeiten" is not "bearbeiten", nor "app" "apple".
            for word in synonyms | {token}:
                factor = 1.5 if word == token else 0.6
                for number, field in self.postings.get(word, ()):
                    candidate = (WEIGHTS[field] * factor, -FIELD_ORDER[field], field)
                    if number not in best or candidate > best[number]:
                        best[number] = candidate
            for number, (value, _, field) in best.items():
                total, matched, why = totals.setdefault(number, (0.0, set(), set()))
                matched.add(token)
                why.add(field)
                totals[number] = total + value, matched, why
        required = {token for token, _ in terms} - _REQUEST_WORDS
        for number, (total, matched, why) in totals.items():
            doc = self[number]
            if len(matched) == len(terms) or (
                doc["action"].get("effect", "read") == "read"
                and len(required) >= 2
                and required <= matched
            ):
                yield doc, total, len(matched), sorted(why)


FIELD_ORDER = {name: i for i, name in enumerate(WEIGHTS)}


def status_of(ranked_routes: dict, action_id: str) -> str:
    return next((r["status"] for r in ranked_routes.get(action_id, [])), "unknown")


def route_info(card, action, app, routes):
    """Report the runner that prepare would actually select. No permission prompts."""
    chosen, route = runtime.run_route(action, routes)
    state = next(
        (r["status"] for r in routes.get(action["id"], []) if r["route"] == chosen), "unknown"
    )
    if chosen is None:
        usable, reason = False, "unsupported_route"
    else:
        usable, reason = available(app, {**action, "routes": [route]})
        if card["platform"] != "macos" and app is None:
            reason = "platform_runner_unavailable"
    return {
        "available": usable,
        **({"unavailable_reason": reason} if reason else {}),
        "selected_route": chosen,
        "status": state,
        "route_proven": state in PROVEN,
        "permission_status": "not_checked",
    }


def available(app, action: dict) -> tuple[bool, str | None]:
    """Whether this computer has what it takes to try the action. No permission is checked."""
    if app is None:
        return False, "app_not_installed"
    if any(r["kind"] == "cli" for r in action["routes"]):
        modules = runtime.atlas_modules()
        if modules is None:
            return False, "tool_runner_missing"
        if not any(
            runtime.companion_available(modules[0], route["tool"])
            for route in action["routes"]
            if route["kind"] == "cli"
        ):
            return False, "app_helper_missing"
    elif adapter := next((r for r in action["routes"] if r["kind"] == "adapter"), None):
        why = runtime.adapter_runner(adapter["adapter"])[0]
        if why is not None:
            return False, why
    elif runtime.adapter_modules() is None:
        return False, "adapter_library_missing"
    return True, None


def exact_find(
    root, query="", *, app=None, effect=None, language="de", limit=10, offset=0, catalog_only=False
) -> dict:
    cards = index(root)
    language = "en" if language == "en" else "de"
    wanted = dict.fromkeys(query_words(query))
    # "Ermitteln" asks to read a property, even when absent from the title.
    read_property = "ermitteln" in wanted and len(wanted) > 1
    if read_property:
        del wanted["ermitteln"]
    chosen = fold(app) if app else ""
    translated = None
    if chosen in {"notizen", "apple notizen", "apple notes"}:
        chosen = "com.apple.notes"
    elif chosen in {"kalender", "apple kalender", "apple calendar"}:
        chosen = "com.apple.ical"
    elif chosen and not chosen.startswith(("macos.", "com.", "windows.")):
        # Use the same localized names as appcard.run. Keep literal card and
        # bundle identifiers intact and match translations as complete names.
        pathway = runtime.atlas_pathway()
        aliases = getattr(getattr(pathway, "search", None), "GERMAN_APPS", {})
        for name, localized in aliases.items():
            if chosen in {fold(localized), "apple " + fold(localized)}:
                translated = fold(name)
                break
    cards = [
        (item, docs)
        for item, docs in cards
        if not chosen
        or translated == fold(item["card"]["app"]["name"].split(" (")[0])
        or (
            not translated
            and chosen in fold(f"{item['card']['app']['name']} {item['card']['app']['id']}")
        )
        or item["card"]["id"] == app
    ]
    apps = [
        {
            "card_id": item["card"]["id"],
            "app": item["card"]["app"]["name"],
            "actions": len(docs),
        }
        for item, docs in cards
    ]
    if not wanted and not chosen and not effect:
        return {"apps": apps, "total": sum(a["actions"] for a in apps), "results": []}
    terms = [(token, expansions(token)) for token in wanted]
    # Calendar appears in the keywords of every event. Never infer a
    # calendar mutation from an event request, or the reverse.
    calendar_target = None
    if wanted.keys() & {"termin", "event", "ereignis"}:
        calendar_target = "event"
    elif wanted.keys() & {"kalender", "calendar"}:
        calendar_target = "calendar"
    scored = []
    for item, docs in cards:
        candidates = docs.scores(terms) if terms else ((d, 0.0, 0, []) for d in docs)
        for doc, total, matched, why in candidates:
            if (
                calendar_target
                and item["card"]["app"]["id"] == "com.apple.iCal"
                and doc["action"]["routes"][0].get("class") != calendar_target
                and doc["action"]["routes"][0].get("command") in {"delete", "exists", "make"}
            ):
                continue
            if read_property and doc["action"].get("effect", "read") != "read":
                continue
            if effect and doc["action"].get("effect", "read") != effect:
                continue
            if not wanted or matched:
                scored.append((matched, total, item, doc, why))
    # Actions that match every word come alone; only without any, partial matches are shown.
    complete = [row for row in scored if row[0] == len(wanted)]
    rows = complete or scored
    # Among equal matches reading comes first, then the plainer title:
    # "size" before "physical size".
    rows.sort(
        key=lambda r: (
            -r[0],
            # Without a title request prefer a passage edit over a rename.
            set(wanted) in ({"notiz", "aendern"}, {"notizen", "aendern"})
            and r[3]["action"]["routes"][0].get("operation") == "rename",
            # An action that takes names works without looking anything up first.
            -r[1] - (8 if r[3]["action"]["routes"][0].get("adapter") in runtime.SCRIPTED else 0),
            r[3]["action"].get("effect", "read") != "read",
            len(r[3]["words"]["title"]),
            r[2]["card"]["id"],
            r[3]["action"]["id"],
        )
    )
    limit, offset = max(1, min(int(limit), PAGE)), max(0, int(offset))
    ranked, results = {}, []
    for _, total, item, doc, why in rows[offset : offset + limit]:
        card, action = item["card"], doc["action"]
        if catalog_only:
            usable, reason, status = None, None, "not_probed"
        else:
            if card["id"] not in ranked:
                ranked[card["id"]] = runtime.ranked(item)
            installed, routes = ranked[card["id"]]
            usable, reason = available(installed, action)
            status = status_of(routes, action["id"])
        results.append(
            {
                "card_id": card["id"],
                "action_id": action["id"],
                "title": doc["title"][language],
                "app": card["app"]["name"],
                "effect": action.get("effect", "read"),
                "status": status,
                "available": usable,
                **({"unavailable_reason": reason} if reason else {}),
                "parameters": sorted(action["params"]),
                "matched_in": why,
                "score": round(total, 1),
            }
        )
    return {
        "total": len(rows),
        "offset": offset,
        "partial_match": bool(wanted) and not complete and bool(rows),
        "results": results,
        "next_offset": offset + limit if offset + limit < len(rows) else None,
    }


def _function(card, doc, language, pathway):
    """Conservative catalog signature. Only a selected route can relax more inputs."""
    action = doc["action"]
    names = sorted(action["params"])
    optional = set(names) if card["app"]["id"] not in PATH_APPS else set()
    for route in action["routes"]:
        if not optional:
            break
        optional.intersection_update(optimal.may_omit(pathway, action, route))
    return {
        "action_id": action["id"],
        "title": doc["title"][language],
        "effect": action.get("effect", "read"),
        "parameters": names,
        "required": [name for name in names if name not in optional],
    }


def _identity(item):
    card = item["card"]
    return {
        "card_id": card["id"],
        "card_version": card["version"],
        "package_sha256": item["sha256"],
        "app": card["app"]["name"],
    }


def card_details(root, card_id, *, language="de", limit=PAGE, offset=0):
    """One exact card and its paginated functions. No permission, app or device probe."""
    catalog = index(root)
    item = catalog.by_id.get(card_id)
    if item is None:
        raise schema.CardError("card not installed")
    card = item["card"]
    numbers = catalog.lookup.by_card[card_id]
    limit, offset = max(1, min(int(limit), PAGE)), max(0, int(offset))
    language = "en" if language == "en" else "de"
    pathway = runtime.atlas_pathway()
    return {
        **_identity(item),
        "app_id": card["app"]["id"],
        "platform": card["platform"],
        "status": "not_probed",
        "total": len(numbers),
        "offset": offset,
        "next_offset": offset + limit if offset + limit < len(numbers) else None,
        "actions": [
            _function(card, catalog.lookup.rows[i][1], language, pathway)
            for i in numbers[offset : offset + limit]
        ],
    }


def find(
    root,
    query="",
    *,
    app=None,
    effect=None,
    language="de",
    limit=10,
    offset=0,
    catalog_only=False,
    surface=None,
    compact=False,
    _snapshot=None,
) -> dict:
    """Discovery only. Dispatch by intent deliberately uses the narrower exact_find contract."""
    cards = index(root) if _snapshot is None else _snapshot
    catalog = cards if isinstance(cards, Catalog) else Catalog(cards)
    lookup = catalog.lookup
    lang = "en" if language == "en" else "de"
    platform = runtime.host_platform()
    if not query.strip() and not (app or effect or surface):
        return {
            "platform": platform,
            "apps": [dict(row) for row in lookup.apps],
            "total": lookup.count,
            "results": [],
        }
    hits, partial = lookup.matches(query, app, effect, surface)
    limit, offset = max(1, min(int(limit), PAGE)), max(0, int(offset))
    results, ranked = [], {}
    pathway = runtime.atlas_pathway() if compact and hits else None
    for score, number, why in hits[offset : offset + limit]:
        item, doc, masks = lookup.rows[number]
        card, action = item["card"], doc["action"]
        warnings = catalog.review.get(card["id"] + "/" + action["id"])
        if compact:
            results.append(
                {
                    **_identity(item),
                    **_function(card, doc, lang, pathway),
                    "status": "not_probed",
                    **({"review": list(warnings)} if warnings else {}),
                }
            )
            continue
        if number not in catalog.package_states:
            projected = advice.project(advice.read(catalog.version), item=item, doc=doc)
            catalog.package_states[number] = card_state.package_state(item, doc, projected)
        installed, routes = None, {}
        details = {
            "available": None,
            "status": "not_probed",
            "permission_status": "not_checked",
            "selected_route": None,
            "route_proven": None,
        }
        if not catalog_only:
            if card["id"] not in ranked:
                ranked[card["id"]] = runtime.ranked(item)
            installed, routes = ranked[card["id"]]
            details = route_info(card, action, installed, routes)
        results.append(
            {
                "card_id": card["id"],
                "action_id": action["id"],
                "title": doc["title"][lang],
                "app": card["app"]["name"],
                "app_id": card["app"]["id"],
                "platform": platform,
                "effect": action.get("effect", "read"),
                **details,
                "card_state": card_state.desktop(
                    catalog.package_states[number], details, installed, routes.get(action["id"], ())
                ),
                **({"surfaces": deepcopy(masks)} if masks else {}),
                **({"review": list(warnings)} if warnings else {}),
                "parameters": sorted(action["params"]),
                "matched_in": why,
                "score": round(score, 3),
            }
        )
    return {
        "platform": platform,
        "total": len(hits),
        "offset": offset,
        "partial_match": partial,
        "ambiguous": len(hits) > 1 and hits[0][0] == hits[1][0],
        "results": results,
        "next_offset": offset + limit if offset + limit < len(hits) else None,
    }


def workflow(root, query, *, language, limit, offset):
    """Offer ordered discovery candidates only. Never turn prose into executable steps."""
    from . import retrieval, task_language

    parts = task_language.clauses(query)
    if len(parts) < 2:
        return None
    # Conditions, alternatives and quoted payloads are not instructions to split.
    if (
        set(tokens(query)) & (retrieval._NEGATED | {"if", "unless", "wenn", "falls", "oder", "or"})
        or "'" in query
        or any(mark in query for mark in '"„“”«»‚‘’')
    ):
        return {"workflow": [], "requires_clarification": True, "executed": False}
    snapshot = index(root)
    app = None
    subject = None
    sequence = []
    for number, part in enumerate(parts, 1):
        if not tokens(part):
            return {"workflow": [], "requires_clarification": True, "executed": False}
        _, explicit = snapshot.lookup.scoped(query_words(part), None)
        exact = "/" in part and fold(part.strip()) in snapshot.lookup.ids
        inherited = app if not explicit and not exact else None
        # Carry only a noun into discovery, never a path, target or grant.
        words_in_step = set(tokens(part))
        nouns = words_in_step & {"file", "datei", "folder", "ordner"}
        if (
            inherited
            and not nouns
            and subject
            and words_in_step
            & {"it", "its", "sie", "ihn", "ihre", "ihren", "seine", "seinen", "dessen", "deren"}
        ):
            part = f"{part} {subject}"
        answer = find(
            root,
            part,
            app=inherited,
            language=language,
            limit=limit,
            offset=offset,
            catalog_only=True,
            compact=True,
            _snapshot=snapshot,
        )
        hits = answer["results"]
        app = None
        if not inherited or nouns:
            subject = next(iter(nouns)) if len(nouns) == 1 else None
        if (
            hits
            and not answer.get("ambiguous")
            and not answer.get("partial_match")
            and answer.get("next_offset") is None
            and not offset
            and len({snapshot.by_id[h["card_id"]]["card"]["app"]["id"] for h in hits}) == 1
        ):
            app = snapshot.by_id[hits[0]["card_id"]]["card"]["app"]["id"]
        sequence.append({"step": number, "inherited_app": inherited, **answer})
    return {
        "workflow": sequence,
        "requires_clarification": any(
            not row["results"]
            or row.get("ambiguous")
            or row.get("partial_match")
            or row.get("next_offset") is not None
            or row["inherited_app"]
            or row["offset"]
            or row["total"] != 1
            for row in sequence
        ),
        "executed": False,
    }


def addressing(card: dict, action: dict, route: dict) -> dict:
    """How each app object is named, read off the tested translator, never guessed.
    Plain texts that name a container (a calendar) are recognised the same way.
    """
    names = [n for n, s in action["params"].items() if s["type"] in ("app_object", "text")]
    if not names or route["kind"] != "apple_event":
        return {}
    app_id = card["app"]["id"]
    if app_id in PATH_APPS:
        return {
            n: {"by": "posix_path"} for n in names if action["params"][n]["type"] == "app_object"
        }
    translator = runtime.atlas_apple_translation()
    if translator is None:
        return {}
    marks = {name: f"97531{position}" for position, name in enumerate(action["params"])}
    values = {}
    for name, spec in action["params"].items():
        if spec["type"] == "integer":
            values[name] = spec.get("min", 1)
        elif spec["type"] == "boolean":
            values[name] = True
        elif spec["type"] == "choice":
            values[name] = spec["choices"][0]
        else:
            values[name] = marks[name]
    try:
        _, step = translator.translate(app_id, route, values)
    except (KeyError, ValueError, translator.Blocked):
        return {}
    result = {}

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                # Only an object reference carries a class; new properties do not.
                for name in names:
                    if (
                        "class" in node
                        and key in ("name", "id", "uid")
                        and str(value) == marks[name]
                    ):
                        result[name] = {"by": key, "class": node["class"]}
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(step)
    return result


def parameters(card: dict, action: dict, entry: dict, language: str, route: dict) -> list:
    extra = {
        p.get("name"): p for p in entry.get("params", []) if isinstance(p, dict) and p.get("name")
    }
    targets = addressing(card, action, route)
    omitted = optimal.may_omit(runtime.atlas_pathway(), action, route)
    german = language == "de"
    result = []
    for name, spec in action["params"].items():
        side = extra.get(name, {})
        label = texts(side.get("label")).get(language)
        if not label:
            label = words.PARAMETERS.get(name, (name, name))[0 if german else 1]
        row = {
            "name": name,
            "label": label,
            "type": spec["type"],
            "required": name not in omitted or card["app"]["id"] in PATH_APPS,
        }
        for key in ("choices", "min", "max", "unit", "kind"):
            if key in spec:
                row[key] = spec[key]
        target = targets.get(name)
        if target:
            row["target"] = target
        said = side.get("target")
        source = said.get("from_action") if isinstance(said, dict) else None
        # Where valid values come from: only an action this card really has.
        if any(a["id"] == source for a in card["actions"]):
            row["values_from_action"] = source
        by = target and target["by"]
        if spec["type"] in ("input_file", "output_file") or by == "posix_path":
            row["hint"] = "Absoluter Pfad" if german else "Absolute path"
        elif by == "name":
            row["hint"] = "Genauer Name in der App" if german else "Exact name in the app"
        elif by in ("id", "uid"):
            row["hint"] = "Kennung aus der App" if german else "Identifier from the app"
        elif spec["type"] == "app_object":
            row["hint"] = "Objekt in der App" if german else "Object in the app"
        result.append(row)
    return result


def feedback_document(root, card_id: str, action_id: str):
    """Recheck the chosen package and companion without indexing unrelated apps."""
    root = Path(root).resolve()
    platform = runtime.host_platform()
    with _lock:
        sync(root)
        folder = root / platform / schema.ident(card_id, "id")
        local = max(folder.glob("*.kbcard"), key=library._order, default=None)
        entry = library.published(root, platform).get(card_id)
        public = {}
        if entry:
            try:
                if entry.packed:
                    stamp = (entry.path.parent.name, entry.digest)
                    item = entry.read()
                else:
                    stamp = library.regular_stamp(entry.path)
                    item = entry.check(_package(entry.path, stamp))
                public[card_id] = (entry, stamp)
            except (OSError, ValueError):
                if not local:
                    raise
        use_local = local and (not public or library._order(local) >= entry.version)
        if use_local:
            item = _package(local, _stamp(local))
        elif not public:
            raise schema.CardError("card not installed")
        card = item["card"]
        if card["id"] != card_id or card["platform"] != platform:
            raise schema.CardError("package identity mismatch")
        sha = item["sha256"]
        side = companions(root).get(sha) if use_local else None
        side = side or _wheel_companions(public).get(sha)
        action = next(a for a in card["actions"] if a["id"] == action_id)
        found = enrichment({**card, "actions": [action]}, side[1] if side else None)
        return item, document(card, action, found.get(action_id, {}))


def locate(root, card_id: str, action_id: str):
    catalog = index(root)
    item = catalog.by_id.get(card_id)
    if item is None:
        raise schema.CardError("card not installed")
    doc = catalog.actions.get((card_id, action_id))
    if doc is None:
        raise schema.CardError("card has no such action")
    return item, doc


def describe(root, card_id: str, action_id: str, *, language="de") -> dict:
    from . import surfaces

    item, doc = locate(root, card_id, action_id)
    card, action, entry = item["card"], doc["action"], doc["entry"]
    language = "en" if language == "en" else "de"
    app, routes = runtime.ranked({**item, "card": {**card, "actions": [action]}})
    # Targets and omissions are those of the route that would run.
    route = runtime.run_route(action, routes)[1]
    permissions = entry.get("requires", {})
    permissions = permissions.get("permissions") if isinstance(permissions, dict) else None
    if not isinstance(permissions, list):
        permissions = [f"automation:{card['app']['id']}"] if route["kind"] == "apple_event" else []
    result = entry.get("result") if isinstance(entry.get("result"), dict) else {}
    examples = entry.get("examples") if isinstance(entry.get("examples"), list) else []
    projected = advice.project(advice.read(advice.stamp(root)), item=item, doc=doc)
    details = route_info(card, action, app, routes)
    return deepcopy(
        {
            **_identity(item),
            **projected,
            "card_state": card_state.desktop(
                card_state.package_state(item, doc, projected),
                details,
                app,
                routes.get(action_id, ()),
            ),
            "platform": card["platform"],
            "app_id": card["app"]["id"],
            "surfaces": surfaces.for_action(card, action, entry),
            "action_id": action["id"],
            "title": doc["title"][language],
            "description": texts(entry.get("description")).get(language),
            "app_version": app and f"{app['version']} ({app['build']})",
            "effect": action.get("effect", "read"),
            "on_existing": action.get("on_existing"),
            "parameters": parameters(card, action, entry, language, route),
            # Only examples App Atlas ties to a test plan; nothing is made up here.
            "examples": [
                e["params"] for e in examples[:3] if isinstance(e, dict) and "params" in e
            ],
            "result": {"kind": result.get("kind"), "value_type": result.get("value_type")},
            "routes": [{"id": r["id"], "kind": r["kind"]} for r in action["routes"]],
            "permissions": [p for p in permissions if isinstance(p, str)][:8],
            **details,
        }
    )


def state(root) -> dict:
    """What the console has to say besides the results."""
    with _lock:
        platform = runtime.host_platform()
        problems = sync(root) + library.bundle_conflicts(root, platform)
        _wheel(platform, problems, root=root)
    return {
        "problems": list(dict.fromkeys(problems))[:20],
        "adapters": runtime.adapter_fingerprint() is not None,
        "runner": runtime.runner_fingerprint() is not None,
    }
