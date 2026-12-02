"""Argument schema reuse: identical content, generated once per input model."""

from kirabridge.bridge_core.bridge import INPUTS
from kirabridge.bridge_core.models import cached_json_schema
from kirabridge.mcp_gateway.server import create_server


def test_cached_schema_matches_fresh_generation():
    cached_json_schema.cache_clear()
    models = set(INPUTS.values())
    for model in INPUTS.values():
        fresh = model.model_json_schema()
        assert cached_json_schema(model) == fresh
        assert cached_json_schema(model) is cached_json_schema(model)
    info = cached_json_schema.cache_info()
    assert info.misses == len(models)
    assert info.hits >= len(INPUTS)


async def test_catalog_schemas_equal_fresh_generation(bridge):
    server = create_server(bridge, principal="local")
    catalog = server._tool_manager.get_tool("operation_catalog").fn
    result = await catalog(None)
    assert "error" not in result
    checked = 0
    for name, row in result["operations"].items():
        if name in INPUTS and "arguments" in row:
            assert row["arguments"] == INPUTS[name].model_json_schema()
            checked += 1
    assert checked
