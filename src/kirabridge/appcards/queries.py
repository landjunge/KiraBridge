"""`appcard.find`, `appcard.describe`, `appcard.preflight`: read the catalog before running.

None of them starts, asks or changes an app. They need the same capability as `appcard.run`.
"""

import asyncio
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
    compact: bool = Field(
        False,
        strict=True,
        description="Only names, effect, inputs and package identity. No probes.",
    )
    offset: int = Field(default=0, ge=0, le=100_000)


class AppCardDescribeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    card_id: str = Field(min_length=1, max_length=128)
    action_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Omit to page through this card's functions without probing the device.",
    )
    language: Literal["de", "en"] = "de"
    limit: int = Field(default=search.PAGE, ge=1, le=search.PAGE)
    offset: int = Field(default=0, ge=0, le=100_000)


class AppCardPreflightInput(execute.AppCardRunInput):
    additional_steps: list[execute.AppCardRunInput] = Field(
        default_factory=list,
        strict=True,
        max_length=7,
        description="Check up to seven more independent actions on installed cards. "
        "Give card_id, action_id and explicit targets for every step, including the first. "
        "No execution, dependencies or approval.",
    )

    @model_validator(mode="after")
    def check_batch(self):
        if self.additional_steps:
            length = 0
            for step in (self, *self.additional_steps):
                schema.ident(step.card_id, "card_id")
                schema.ident(step.action_id, "action_id")
                for key, value in step.params.items():
                    length += len(key) + (len(value) if isinstance(value, str) else 0)
            if length > 32_768:
                raise ValueError("At most 32768 characters of parameter names and text per batch")
        return self


INPUTS = {
    "appcard.find": AppCardFindInput,
    "appcard.describe": AppCardDescribeInput,
    "appcard.preflight": AppCardPreflightInput,
}


def answer(operation: str, args, scope) -> dict:
    try:
        if operation == "appcard.preflight":
            if isinstance(args, AppCardPreflightInput) and args.additional_steps:
                steps, blockers = [], []
                for number, action in enumerate((args, *args.additional_steps), start=1):
                    result = execute.preflight(action, scope, batch=True)
                    steps.append({"step": number, **result})
                    blockers.extend({"step": number, **p} for p in result["problems"])
                return {
                    "scope": "independent_actions",
                    "executed": False,
                    "steps": steps,
                    "blockers": blockers,
                }
            return execute.preflight(args, scope)
        if operation == "appcard.describe":
            if args.action_id is None:
                return search.card_details(
                    runtime.store(),
                    args.card_id,
                    language=args.language,
                    limit=args.limit,
                    offset=args.offset,
                )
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
            compact=args.compact,
        )
    except schema.CardError as exc:
        raise BridgeError("not_found", str(exc)) from None


async def run(operation: str, args, scope) -> dict:
    return await asyncio.to_thread(answer, operation, args, scope)
