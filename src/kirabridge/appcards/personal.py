"""`appcard.personal`: an agent's own cards, held in this service's memory.

App Atlas owns the workspace, merge and snapshot rules. KiraBridge gives every principal its own
one, answers route status from the code installed here and restores the newest saved snapshots
after a restart. Personal cards are drafts: they are never executed, installed or published.
"""

import asyncio
import importlib
import threading
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from kirabridge.bridge_core.models import BridgeError

from . import runtime
from .schema import FORMAT_2, digest

NEEDS = {  # mode: fields it takes; a trailing ? marks an optional one
    "list": (),
    "copy": ("card_id",),
    "create": ("card",),
    "get": ("card_id",),
    "find": ("query", "limit?"),
    "describe": ("card_id", "action_id"),
    "edit": ("card_id", "card", "digest", "revision"),
    "note": ("card_id", "action_id", "note", "digest", "revision"),
    "merge": ("card_id", "base", "incoming", "digest", "revision"),
    "save": ("card_id",),
    "load": ("card_id", "snapshot", "digest?"),
    "workflow": ("steps",),
}
CONFLICTS = {"card changed", "card revision changed"}
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]


class PersonalInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    mode: Literal[
        "list",
        "copy",
        "create",
        "get",
        "find",
        "describe",
        "edit",
        "note",
        "merge",
        "save",
        "load",
        "workflow",
    ] = Field(
        default="list",
        description="copy takes an installed card as a draft; save keeps it across restarts. "
        "edit, note and merge need digest and revision from get or list.",
    )
    card_id: str | None = Field(default=None, min_length=1, max_length=128)
    action_id: str | None = Field(default=None, min_length=1, max_length=128)
    query: str | None = Field(default=None, min_length=1, max_length=200)
    limit: int = Field(default=10, ge=1, le=50)
    card: dict[str, Any] | None = None
    base: dict[str, Any] | None = None
    incoming: dict[str, Any] | None = None
    note: str | None = Field(default=None, max_length=8000)
    digest: Digest | None = None
    revision: int | None = Field(default=None, ge=1)
    snapshot: int | None = Field(default=None, ge=1, description="Number shown by list")
    steps: list[dict[str, Any]] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def fields_for_mode(self):
        given = {n for n in self.model_fields_set - {"mode"} if getattr(self, n) is not None}
        allowed = {n.rstrip("?") for n in NEEDS[self.mode]}
        required = {n for n in NEEDS[self.mode] if not n.endswith("?")}
        if not required <= given <= allowed:
            raise ValueError(f"{self.mode} takes: {', '.join(NEEDS[self.mode]) or 'nothing'}")
        return self


class Desk:
    """One principal's workspace and what of it is on disk."""

    def __init__(self, api, folder, owner):
        self.lock = threading.RLock()
        self.folder = folder
        self.saved = {}  # card: (snapshot, revision in memory it holds)
        self.problems = []
        self.ram = api.Workspace(owner)
        # Atlas asks its caller for the host. Status here comes from this service's own code.
        self.ram.routes = self.routes
        self.colors, self.priority = api.COLORS, api.PRIORITY
        for key, numbers in self.snapshots().items():
            try:
                self.restore(key, numbers[-1])
            except (ValueError, KeyError, TypeError, OSError) as exc:
                self.problems.append({"card_id": key, "error": type(exc).__name__})

    def snapshots(self):
        found = {}
        if self.folder.is_dir():
            for path in self.folder.iterdir():
                key, _, number = path.name.removesuffix(".json").rpartition(".")
                if path.name.endswith(".json") and key and number.isdigit():
                    found.setdefault(key, []).append(int(number))
        return {key: sorted(numbers) for key, numbers in sorted(found.items())}

    def restore(self, key, number, expected=None):
        path = self.folder / f"{key}.{number:06d}.json"
        if number not in self.snapshots().get(key, ()) or path.is_symlink():
            raise BridgeError("not_found", "No such saved snapshot; see mode list")
        self.ram.load(path, expected=expected)
        self.saved[key] = number, self.ram.get(key)["revision"]

    def routes(self, key, action_id, _host=None):
        item = self.ram.get(key)
        rows = runtime.ranked(item)[1].get(action_id, [])
        for row in rows:
            row["color"] = self.colors.get(row["status"])
            row["usable_evidence"] = row["status"] in (
                "tested_once",
                "reported",
                "native_verified",
                "approved",
            )
        return sorted(rows, key=lambda r: (not r["usable_evidence"], self.priority[r["kind"]]))

    def about(self, key):
        item = self.ram.get(key)
        number, revision = self.saved.get(key, (None, None))
        return {
            "card_id": key,
            "app": item["card"]["app"]["name"],
            "version": item["card"]["version"],
            "actions": len(item["card"]["actions"]),
            "notes": len(item["notes"]),
            "digest": item["digest"],
            "revision": item["revision"],
            "saved": revision == item["revision"],
            "snapshot": number,
        }

    def new(self, card, receipts=()):
        if card.get("format") != FORMAT_2:  # Atlas finds actions by their capability
            raise BridgeError("invalid_arguments", f"Personal cards need format {FORMAT_2}")
        if card.get("id") in self.ram._cards:
            raise BridgeError("card_exists", "Already a personal card; use merge or edit")
        self.ram.put(card, receipts=receipts)

    def answer(self, args):
        ram, key, mode = self.ram, args.card_id, args.mode
        if mode == "list":
            return {
                "cards": [self.about(k) for k in sorted(ram._cards)],
                "snapshots": self.snapshots(),
                "problems": self.problems,
            }
        if mode == "copy":
            item = runtime.find(key)
            self.new(item["card"], item["receipts"])
        elif mode == "create":
            key = args.card.get("id")
            self.new(args.card)
        elif mode == "find":
            return {"results": ram.find(args.query, limit=args.limit)}
        elif mode == "workflow":
            return ram.workflow(args.steps, None)
        elif mode == "load":
            self.restore(key, args.snapshot, args.digest)
        else:
            item = ram.get(key)
            if args.action_id and args.action_id not in {a["id"] for a in item["card"]["actions"]}:
                raise BridgeError("not_found", "Unknown action of this personal card")
            if mode == "get":
                return {**self.about(key), "card": item["card"], "notes": item["notes"]}
            if mode == "describe":
                return ram.describe(key, args.action_id, None)
            if mode == "save":
                path = ram.save(key, self.folder)
                self.saved[key] = int(path.name.split(".")[-2]), item["revision"]
            elif args.revision != item["revision"]:
                raise ValueError("card revision changed")
            elif mode == "merge":
                result = ram.merge(key, args.base, args.incoming, expected=args.digest)
                if result["conflicts"]:
                    return {**self.about(key), "merged": False, "conflicts": result["conflicts"]}
            elif mode == "edit":
                ram.edit(key, args.card, expected=args.digest)
            else:
                ram.note(key, args.action_id, args.note, expected=args.digest)
        return self.about(key)


_desks: dict = {}
_lock = threading.Lock()


def desk(config, principal):
    if runtime.atlas_modules() is None:
        raise BridgeError("runner_unavailable", "KiraBridge App Atlas is not installed")
    try:
        api = importlib.import_module(f"{runtime.ATLAS}.personal")
    except ImportError:
        raise BridgeError("runner_unavailable", "This App Atlas has no personal cards") from None
    owner = digest(["card-owner/1", principal])
    folder = config.state_path.resolve() / "appcard-personal" / owner
    with _lock:
        if folder not in _desks:
            _desks[folder] = Desk(api, folder, owner)
        return _desks[folder]


def answer(config, principal, args):
    own = desk(config, principal)
    try:
        with own.lock:
            return {
                "mode": args.mode,
                **own.answer(args),
                "generation": own.ram.generation,
                "executable": False,
            }
    except KeyError:
        raise BridgeError("not_found", "Unknown personal card; see mode list") from None
    except ValueError as exc:
        if str(exc) in CONFLICTS:
            raise BridgeError("card_changed", "Read the card again with mode get") from None
        raise BridgeError("invalid_arguments", str(exc)[:300]) from None
    except (TypeError, AttributeError):
        raise BridgeError("invalid_arguments", "Not a valid app card") from None
    except OSError:
        raise BridgeError("personal_unavailable", "Cannot access the personal folder") from None


async def run(config, principal, args):
    try:
        return await asyncio.to_thread(answer, config, principal, args)
    except BridgeError as exc:
        # Every refusal leaves the draft as it was. Raised, it would read as an unknown outcome.
        return {"success": False, "error": exc.code, "message": str(exc), "outcome": "rejected"}
