"""`browser.card`: one browser card through the normal KiraBridge task, grant and root checks."""

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from . import service


class BrowserCardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card: str = Field(min_length=1, max_length=64, description="e.g. 'karten', 'entwurf.anlegen'")
    params: dict[str, Any] = Field(default_factory=dict, max_length=24)


def photo_paths(params: dict) -> list[str]:
    given = params.get("fotos") or []
    return [p.strip() for p in given.splitlines() if p.strip()] if isinstance(given, str) else given


async def execute_browser_card(args: BrowserCardInput, scope, running) -> dict:
    for path in photo_paths(args.params):
        # As named and where it really lies: a link must not lead out of the allowed folders.
        scope.split(str(path))
        scope.split(str(Path(str(path)).resolve()))
    await running({"evidence_type": "browser_card", "card": args.card})
    roots = [str(Path(r).resolve()) for r in scope.roots]
    return await service.call(args.card, args.params, roots=roots)


async def from_command_line(args) -> dict:
    source = args.params
    if source == "-":
        source = sys.stdin.read()
    elif source.startswith("@"):
        source = Path(source[1:]).read_text("utf-8")
    try:
        params = json.loads(source)
        if not isinstance(params, dict):
            raise ValueError("kein Objekt")
    except ValueError as exc:
        return {"ok": False, "fehler": "angaben_falsch", "hinweis": f"JSON-Objekt erwartet: {exc}"}
    return await service.call(args.card, params)
