"""`appcard.find`, `appcard.describe`, `appcard.preflight`: read the catalog before running.

None of them starts, asks or changes an app. They need the same capability as `appcard.run`.
"""

import asyncio
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from kirabridge.bridge_core.models import BridgeError

from . import execute, runtime, schema, search

OPERATIONS = ("appcard.find", "appcard.describe", "appcard.preflight")


class AppCardFindInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(
        default="",
        max_length=200,
        description="What you want to do, German or English, e.g. 'notiz text lesen'. "
        "Empty without app or effect lists the apps.",
    )
    app: str | None = Field(default=None, max_length=128, description="App name, id or card id")
    surface: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Exact known surface, state or control ID on this host. Never clicks.",
    )
    effect: Literal["read", "write", "destructive"] | None = None
    language: Literal["de", "en"] = "de"
    limit: int = Field(default=10, ge=1, le=search.PAGE)
    catalog_only: bool = Field(
        False,
        strict=True,
        description="Skip host probes. Availability remains unknown until describe or preflight.",
    )
    offset: int = Field(default=0, ge=0, le=100_000)


class AppCardDescribeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str = Field(min_length=1, max_length=128)
    action_id: str = Field(min_length=1, max_length=128)
    language: Literal["de", "en"] = "de"


INPUTS = {
    "appcard.find": AppCardFindInput,
    "appcard.describe": AppCardDescribeInput,
    "appcard.preflight": execute.AppCardRunInput,
}


def answer(operation: str, args, scope) -> dict:
    try:
        if operation == "appcard.preflight":
            return execute.preflight(args, scope)
        if operation == "appcard.describe":
            return search.describe(
                runtime.store(), args.card_id, args.action_id, language=args.language
            )
        return search.find(
            runtime.store(),
            args.query,
            app=args.app,
            effect=args.effect,
            surface=args.surface,
            language=args.language,
            limit=args.limit,
            offset=args.offset,
            catalog_only=args.catalog_only,
        )
    except schema.CardError as exc:
        raise BridgeError("not_found", str(exc)) from None


async def run(operation: str, args, scope) -> dict:
    return await asyncio.to_thread(answer, operation, args, scope)
