"""Unexpected MCP tool failures stay opaque to the caller but are logged."""

import logging

from kirabridge.mcp_gateway.server import _internal_error


def test_internal_error_logs_type_and_location_without_message(caplog):
    try:
        raise ValueError("secret-token-123")
    except ValueError as exc:
        with caplog.at_level(logging.ERROR):
            result = _internal_error(exc)
    assert result == {
        "error": {"code": "internal_error", "message": "Request could not be completed"}
    }
    text = caplog.text
    assert "ValueError" in text and "test_mcp_internal_error_logged.py" in text
    assert "secret-token-123" not in text
