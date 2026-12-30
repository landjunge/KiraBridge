"""One transport envelope for independent Finder getters, never a shared grant."""

from kirabridge.bridge_core.models import BridgeError, TaskRequest


def validate_reads(reads: list[TaskRequest]) -> None:
    if len(reads) < 2 or any(
        len({getattr(r, field) for r in reads}) != len(reads)
        for field in ("task_id", "idempotency_key")
    ):
        raise BridgeError("invalid_arguments", "Expected at least two distinct task IDs and keys")
    for r in reads:
        args = r.arguments
        params = args.get("params")
        action = args.get("action_id")
        if not (
            r.operation == "appcard.run"
            and r.api_version == "1"
            and r.parent_id is None
            and set(args) == {"card_id", "action_id", "params"}
            and args["card_id"] == "macos.com.apple.finder"
            and isinstance(action, str)
            and action.startswith(("get.file.", "get.folder."))
            and isinstance(params, dict)
            and set(params) == {"object"}
            and isinstance(params["object"], str)
            and params["object"].startswith("/")
        ):
            raise BridgeError(
                "invalid_arguments", "Expected explicit Finder getters with absolute paths"
            )
