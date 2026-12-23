"""Safe native failure details via in-memory workers; no app or input is started."""

import json

import pytest
from conftest import request
from test_macos_system_transport import COMMIT, CONTRACT, GENERATION, response, transport

from kirabridge.bridge_core.models import BridgeError, UncertainExecution

CASES = [
    ("windows.focus", "Window raise outcome is unknown", True, "window_raise"),
    ("windows.focus", "Window activation outcome is unknown", True, "application_activation"),
    (
        "windows.focus",
        "Application identity changed after window raise",
        True,
        "target_revalidation",
    ),
    (
        "keyboard.key",
        "Physical modifier/system key is unsupported",
        False,
        "physical_key_validation",
    ),
    (
        "keyboard.key",
        "Current input source/layout identity is invalid",
        False,
        "keyboard_layout_validation",
    ),
    (
        "keyboard.key",
        "Current keyboard layout exceeds its bounded limit",
        False,
        "keyboard_layout_validation",
    ),
    ("keyboard.inspect", "Keyboard app is not frontmost", False, "frontmost_check"),
    (
        "keyboard.inspect",
        "Exact focused window/field is unavailable",
        False,
        "focused_window_lookup",
    ),
    (
        "keyboard.inspect",
        "Keyboard focused window AX observation failed",
        False,
        "keyboard_focused_window_observation",
    ),
    (
        "keyboard.inspect",
        "Keyboard focused AX element is unavailable",
        False,
        "keyboard_focused_element_lookup",
    ),
    (
        "keyboard.inspect",
        "Keyboard focused element window is not corroborated by the app window list",
        False,
        "keyboard_window_corroboration",
    ),
    (
        "keyboard.inspect",
        "Keyboard focused element belongs to a different or unknown window",
        False,
        "keyboard_window_ownership",
    ),
    (
        "keyboard.inspect",
        "Keyboard window role or visible state is unavailable",
        False,
        "keyboard_window_state",
    ),
    (
        "keyboard.inspect",
        "Keyboard subrole observation failed",
        False,
        "keyboard_focus_metadata",
    ),
    (
        "keyboard.inspect",
        "Reliable keyboard focus role is unavailable",
        False,
        "keyboard_focus_state",
    ),
    (
        "keyboard.inspect",
        "Keyboard AX timeout could not be configured",
        False,
        "keyboard_focus_metadata",
    ),
    (
        "keyboard.inspect",
        "Keyboard field is not focused",
        False,
        "keyboard_focus_state",
    ),
    (
        "keyboard.inspect",
        "Keyboard element is disabled",
        False,
        "keyboard_focus_state",
    ),
    (
        "keyboard.inspect",
        "Keyboard focus, field, selection or layout changed during inspection",
        False,
        "keyboard_focus_state",
    ),
    (
        "keyboard.inspect",
        "Application PID/start identity no longer matches",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.key",
        "Logical key is absent or ambiguous in the current layout",
        False,
        "keyboard_layout_validation",
    ),
    (
        "keyboard.key",
        "Logical key must be one supported Unicode scalar",
        False,
        "keyboard_key_validation",
    ),
    (
        "keyboard.key",
        "Keyboard modifiers are unsupported or duplicated",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.chord",
        "Keyboard chord requires explicit modifiers",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.key",
        "Keyboard layout changed before input",
        False,
        "keyboard_layout_validation",
    ),
    (
        "keyboard.key",
        "A window-less application accepts only Command shortcuts",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.key",
        "Keyboard application generation changed before input",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.key",
        "Keyboard target or revision changed",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.key",
        "Native event post access is absent; no request was made",
        False,
        "keyboard_event_preflight",
    ),
    (
        "keyboard.profile.key",
        "Required profile context is not natively observed",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.profile.key",
        "Profile app or layout no longer matches",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.profile.key",
        "Private profile context is invalid",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.profile.key",
        "Profile application identity changed before post",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.system_key",
        "System input requires a freshly bound frontmost PID and start time",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.system_key",
        "Application PID/start identity no longer matches",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.system_key",
        "System input frontmost application changed",
        False,
        "frontmost_check",
    ),
    (
        "keyboard.system_key",
        "Current post access or compatible unowned modifier state is absent",
        False,
        "keyboard_event_preflight",
    ),
    (
        "keyboard.system_key",
        "Native event post access is absent; no request was made",
        False,
        "keyboard_event_preflight",
    ),
    (
        "keyboard.system_key",
        "System keyboard event could not be constructed",
        False,
        "keyboard_event_creation",
    ),
    (
        "keyboard.system_key",
        "System shortcut is absent, disabled or not a keyboard binding",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.system_key",
        "System shortcut changed before input",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.system_key",
        "Public system shortcut is no longer registered",
        False,
        "keyboard_action_validation",
    ),
    (
        "keyboard.system_key",
        "Caps Lock changed before system keyboard input",
        False,
        "keyboard_event_preflight",
    ),
    (
        "keyboard.system_key",
        "System-defined event could not be constructed",
        False,
        "keyboard_event_creation",
    ),
    (
        "keyboard.system_key",
        "Choose a system action or one key",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.system_key",
        "Unknown system hardware modifier",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.system_key",
        "System modifier release event could not be constructed",
        False,
        "keyboard_event_creation",
    ),
    (
        "keyboard.system_key",
        "Caps Lock HID service is unavailable",
        False,
        "keyboard_event_preflight",
    ),
    (
        "keyboard.system_key",
        "Global keyboard input requires explicit system scope",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.system_key",
        "Invalid system key modifiers",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.system_key",
        "System hardware modifiers must be unique and bounded",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.system_key",
        "Unknown system hardware modifier",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.system_key",
        "Named system actions use their own exact modifiers",
        False,
        "keyboard_modifier_validation",
    ),
    (
        "keyboard.system_key",
        "System shortcut uses unsupported flags",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.system_key",
        "System keyboard integer is invalid",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.system_key",
        "System repeat must be between 1 and 20",
        False,
        "keyboard_scope_validation",
    ),
    (
        "keyboard.text.commit",
        "Unicode pair is unavailable",
        False,
        "keyboard_event_creation",
    ),
    (
        "keyboard.text.commit",
        "Text window or field identity changed",
        False,
        "target_revalidation",
    ),
    (
        "keyboard.inspect",
        "This native worker has no current Accessibility grant; no request was made",
        False,
        "keyboard_permission_check",
    ),
    (
        "keyboard.text.commit",
        "This native worker has no current Accessibility grant; no request was made",
        False,
        "keyboard_permission_check",
    ),
    (
        "accessibility.inspect",
        "Accessibility timeout could not be configured",
        False,
        "accessibility_timeout_setup",
    ),
    (
        "accessibility.inspect",
        "Accessibility element attributes are not currently observable",
        False,
        "accessibility_attribute_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility reported success without an observable attribute value",
        False,
        "accessibility_attribute_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility attribute could not be observed during subtree read",
        False,
        "accessibility_attribute_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility children are not an observable array",
        False,
        "accessibility_children_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility children cannot be decoded",
        False,
        "accessibility_children_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility child is not an element reference",
        False,
        "accessibility_children_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility action names are not an observable array",
        False,
        "accessibility_action_names",
    ),
    (
        "accessibility.inspect",
        "Accessibility action names cannot be decoded",
        False,
        "accessibility_action_names",
    ),
    (
        "accessibility.inspect",
        "Accessibility actions could not be observed during subtree read",
        False,
        "accessibility_action_names",
    ),
    (
        "accessibility.inspect",
        "Accessibility secure classification is not observable",
        False,
        "accessibility_secure_classification",
    ),
    (
        "accessibility.inspect",
        "Accessibility attribute batch is not a complete positional array",
        False,
        "accessibility_batch_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility batch contains an invalid error value",
        False,
        "accessibility_batch_read",
    ),
    (
        "accessibility.inspect",
        "Accessibility root was not observed within the subtree time budget",
        False,
        "accessibility_tree_timeout",
    ),
    (
        "accessibility.inspect",
        "Accessibility element or children changed during subtree read",
        False,
        "accessibility_tree_changed",
    ),
    (
        "accessibility.inspect",
        "Accessibility children changed between pages",
        False,
        "accessibility_tree_changed",
    ),
    (
        "accessibility.inspect",
        "Accessibility traversal revision changed",
        False,
        "accessibility_tree_changed",
    ),
    (
        "accessibility.inspect",
        "Accessibility element or child ordering changed during read",
        False,
        "accessibility_tree_changed",
    ),
    (
        "accessibility.inspect",
        "Accessibility child belongs to a different application",
        False,
        "accessibility_owner_check",
    ),
    (
        "accessibility.inspect",
        "Accessibility element belongs to a different application",
        False,
        "accessibility_owner_check",
    ),
    (
        "accessibility.inspect",
        "Accessibility element no longer belongs to this application",
        False,
        "accessibility_owner_check",
    ),
    (
        "accessibility.inspect",
        "Accessibility element owner cannot be confirmed",
        False,
        "accessibility_owner_check",
    ),
    (
        "accessibility.inspect",
        "WebKit accessibility guest could not be attested",
        False,
        "accessibility_webkit_attestation",
    ),
    (
        "accessibility.inspect",
        "WebKit accessibility connector parent or window did not match",
        False,
        "accessibility_webkit_connector",
    ),
    (
        "accessibility.inspect",
        "WebKit accessibility connector changed or crosses the target window",
        False,
        "accessibility_webkit_connector",
    ),
    (
        "accessibility.inspect",
        "Application start identity is unavailable",
        False,
        "target_revalidation",
    ),
    (
        "accessibility.inspect",
        "Application PID/start identity no longer matches",
        False,
        "target_revalidation",
    ),
    (
        "accessibility.inspect",
        "Accessibility reference budget exhausted",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility subtree child reference budget exceeded",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility action name budget exceeded",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility action name length budget exceeded",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility root exceeds the subtree byte budget",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility subtree serialization exceeds its byte budget",
        False,
        "accessibility_resource_limit",
    ),
    (
        "accessibility.inspect",
        "Accessibility child reference budget exceeded",
        False,
        "accessibility_resource_limit",
    ),
]

ERROR_CODE_OVERRIDES = {
    ("keyboard.inspect", "Application PID/start identity no longer matches"): (
        "macos_target_changed"
    ),
    ("keyboard.system_key", "Application PID/start identity no longer matches"): (
        "macos_target_changed"
    ),
    (
        "keyboard.inspect",
        "This native worker has no current Accessibility grant; no request was made",
    ): "macos_permission_denied",
    ("keyboard.key", "Keyboard target or revision changed"): "macos_element_changed",
    ("keyboard.key", "Native event post access is absent; no request was made"): (
        "macos_permission_denied"
    ),
    (
        "keyboard.system_key",
        "Native event post access is absent; no request was made",
    ): "macos_permission_denied",
    ("keyboard.profile.key", "Required profile context is not natively observed"): (
        "keyboard_profile_context_unavailable"
    ),
    ("keyboard.profile.key", "Profile app or layout no longer matches"): (
        "keyboard_profile_context_mismatch"
    ),
    ("keyboard.profile.key", "Private profile context is invalid"): (
        "keyboard_profile_context_invalid"
    ),
    ("keyboard.profile.key", "Profile application identity changed before post"): (
        "macos_target_changed"
    ),
    ("keyboard.text.commit", "Text window or field identity changed"): ("macos_element_changed"),
    (
        "keyboard.text.commit",
        "This native worker has no current Accessibility grant; no request was made",
    ): "macos_permission_denied",
}


@pytest.mark.parametrize("operation,message,unknown,stage", CASES)
async def test_validated_failure_keeps_safe_stage_and_helper_binding(
    monkeypatch, operation, message, unknown, stage
):
    code = ERROR_CODE_OVERRIDES.get(
        (operation, message),
        {
            "windows.focus": "macos_focus_unknown",
            "keyboard.key": "keyboard_unsupported",
            "keyboard.chord": "keyboard_unsupported",
            "keyboard.inspect": "keyboard_unsupported",
            "keyboard.profile.key": "keyboard_unsupported",
            "keyboard.profile.chord": "keyboard_unsupported",
            "keyboard.system_key": "keyboard_unsupported",
            "keyboard.text.commit": "keyboard_unsupported",
            "accessibility.inspect": (
                "macos_tree_timeout"
                if stage == "accessibility_tree_timeout"
                else "macos_tree_changed"
                if stage == "accessibility_tree_changed"
                else "macos_target_changed"
                if stage
                in {
                    "target_revalidation",
                    "accessibility_owner_check",
                    "accessibility_webkit_connector",
                    "accessibility_webkit_attestation",
                }
                else "macos_resource_limit"
                if stage == "accessibility_resource_limit"
                else "macos_accessibility_unavailable"
            ),
        }[operation],
    )
    worker, child, calls = transport(
        monkeypatch,
        lambda req, proc: response(
            req, proc, error={"code": code, "message": message, "effect_unknown": unknown}
        ),
    )
    try:
        with pytest.raises(BridgeError) as caught:
            await worker.request(operation, {}, principal="fixture-owner")
        assert caught.value.code == code
        assert isinstance(caught.value, UncertainExecution) is unknown
        detail = getattr(caught.value, "native_failure", None)
        assert detail is not None, "Validated native failure stage was discarded"
        observed = detail.model_dump()
        assert observed["stage"] == stage
        assert observed["operation"] == operation
        assert observed["backend_effect_unknown"] is unknown
        assert observed["helper_pid"] == child.pid
        assert observed["helper_generation"] == GENERATION
        assert observed["helper_source_commit"] == COMMIT
        assert observed["contract_binary_sha256"] == CONTRACT["binary_sha256"]
        assert observed["request_id"] == child.requests[0]["request_id"]
        assert message not in json.dumps(observed)
        assert len(calls) == len(child.requests) == 1
    finally:
        await worker.close()


@pytest.mark.parametrize(
    "message",
    ["private/path/token/example-secret", None, {"secret": "private/path/token/example-secret"}],
)
async def test_unrecognized_error_text_never_becomes_evidence(monkeypatch, message):
    private = "private/path/token/example-secret"
    worker, _, _ = transport(
        monkeypatch,
        lambda req, proc: response(
            req,
            proc,
            error={"code": "keyboard_unsupported", "message": message, "effect_unknown": False},
        ),
    )
    try:
        with pytest.raises(BridgeError) as caught:
            await worker.request("keyboard.key", {}, principal="fixture-owner")
        detail = getattr(caught.value, "native_failure", None)
        assert detail is not None
        assert detail.stage == "unspecified"
        assert private not in str(caught.value) + detail.model_dump_json()
        assert CONTRACT["executable"] not in detail.model_dump_json()
    finally:
        await worker.close()


async def test_known_message_cannot_classify_another_operation(monkeypatch):
    worker, _, _ = transport(
        monkeypatch,
        lambda req, proc: response(
            req,
            proc,
            error={
                "code": "macos_focus_unknown",
                "message": "Window raise outcome is unknown",
                "effect_unknown": True,
            },
        ),
    )
    try:
        with pytest.raises(UncertainExecution) as caught:
            await worker.request("keyboard.key", {}, principal="fixture-owner")
        assert caught.value.native_failure.stage == "unspecified"
    finally:
        await worker.close()


async def test_unbound_error_cannot_supply_trusted_failure_details(monkeypatch):
    worker, _, _ = transport(
        monkeypatch,
        lambda req, proc: response(
            req,
            proc,
            helper_delta={"pid": proc.pid + 1},
            error={
                "code": "macos_focus_unknown",
                "message": "Window raise outcome is unknown",
                "effect_unknown": True,
            },
        ),
    )
    try:
        with pytest.raises(UncertainExecution) as caught:
            await worker.request("windows.focus", {}, principal="fixture-owner")
        assert caught.value.code == "system_operation_unknown"
        assert getattr(caught.value, "native_failure", None) is None
    finally:
        await worker.close()


@pytest.mark.parametrize(
    "operation,code,message,unknown,arguments",
    [
        (
            "windows.focus",
            "macos_focus_unknown",
            "Window raise outcome is unknown",
            True,
            {"ax_identifier": "fixture-window", "expected_pid": 321, "expected_start": "1.0"},
        ),
        (
            "keyboard.key",
            "keyboard_unsupported",
            "Physical modifier/system key is unsupported",
            False,
            {
                "target": {
                    "pid": 321,
                    "expected_started_at": 1.0,
                    "target_token": "a" * 32,
                    "helper_pid": 123,
                    "worker_generation": GENERATION,
                    "expected_revision": "b" * 64,
                },
                "key": {"key_code": 56},
            },
        ),
        (
            "accessibility.action",
            "macos_element_changed",
            "Secure or changed element cannot be mutated",
            False,
            {
                "pid": 321,
                "expected_started_at": 1.0,
                "element_token": "a" * 32,
                "helper_pid": 123,
                "worker_generation": GENERATION,
                "expected_revision": "b" * 64,
                "action": "press",
            },
        ),
    ],
)
async def test_native_failure_survives_task_readback_without_reclassification_or_retry(
    bridge, monkeypatch, operation, code, message, unknown, arguments
):
    # Exercise the real TaskManager/store with a test-only executor and an
    # in-memory child. No platform preflight, native child or OS input is run.
    worker, child, calls = transport(
        monkeypatch,
        lambda req, proc: response(
            req, proc, error={"code": code, "message": message, "effect_unknown": unknown}
        ),
    )
    bridge.config.principals["local"].capabilities.append("keyboard.execute")
    bridge.config.principals["local"].capabilities.append("accessibility.action")
    bridge.tasks.preflight = None

    async def execute(task, running, progress):
        await running({"effect_attempted": True, "automatic_retry": False})
        return await worker.request(operation, task["args"], principal=task["principal"])

    bridge.tasks.executor = execute
    value = request(operation, arguments, task_id="fixture-native-failure")
    token = bridge.security.grant("local", value)
    bridge.tasks.enqueue("local", value, token)
    task = bridge.store.claim(bridge.tasks.owner, bridge.config.lease_seconds, native_visible=False)
    assert task is not None
    try:
        await bridge.tasks._execute(task)
        observed = bridge.task("local", value.task_id)
        expected = "failed" if operation == "accessibility.action" else "unknown"
        assert observed["state"] == expected
        assert (observed["finished"] is None) is (expected == "unknown")
        assert observed["error"] == {"code": code}
        assert observed["evidence"]["native_failure"]["backend_effect_unknown"] is unknown
        assert observed["evidence"]["native_failure"]["helper_pid"] == child.pid
        assert observed["evidence"]["safe_to_retry"] is False
        assert observed["evidence"]["automatic_retry"] is False
        assert observed["evidence"]["last_observation"]["effect_attempted"] is True
        assert message not in json.dumps(observed)
        # Reusing the exact task/idem key only reads the original uncertainty.
        assert bridge.tasks.enqueue("local", value, "")["state"] == expected
        with pytest.raises(BridgeError) as refused:
            bridge.tasks.retry("local", value.task_id, value, "")
        assert refused.value.code == "unsafe_retry"
        assert len(calls) == len(child.requests) == 1
    finally:
        await worker.close()
