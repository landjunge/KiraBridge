"""The production gateway and batch path expose the same hosted read-only Logic tools."""

import subprocess
import sys
from pathlib import Path

from test_mcp import http_bridge as _shared_http_bridge

from kirabridge.logicgen import api, scan
from kirabridge.mcp_gateway.client import MCPClientPool, Peer

# Expose the common real-HTTP fixture to pytest for this module.
http_bridge = _shared_http_bridge


async def test_production_logic_read_routes_preserve_schema_and_scope(
    http_bridge, config, monkeypatch
):
    bridge, endpoint = http_bridge
    root = Path(config.principals["local"].roots[0])
    authorized = root / "Authorized.mid"
    elsewhere = root.parent / "Outside.mid"
    authorized.write_bytes(b"synthetic metadata fixture")
    elsewhere.write_bytes(b"synthetic metadata fixture")
    # Both files are discoverable to the server index; only one is allowed for this caller.
    local = config.principals["local"]
    local.capabilities = [*local.capabilities, "file.read"]
    config.principals["other"].capabilities = [
        c for c in config.principals["other"].capabilities if c != "file.read"
    ]
    monkeypatch.setattr(scan.plugins, "logic_internal_plugins", lambda: [])
    monkeypatch.setattr(
        scan.plugins,
        "logic_version",
        lambda: {"version": "12.2", "build": "test", "bundle_id": "com.apple.logic10"},
    )
    from kirabridge.logicgen.catalog import build_catalog

    index = build_catalog(
        roots=[scan.Root("user_midi_library", str(root.parent), ("",), "synthetic fixture", 0)],
        index_path=":memory:",
    )
    monkeypatch.setattr(api, "_CATALOG", index)
    before = bridge.store.db.execute("select count(*) from tasks").fetchone()[0]

    defaults = {
        "logic_knowledge": {"query": "", "card_id": "", "limit": 8, "full": False},
        "logic_library": {
            "query": "",
            "catalog_id": "",
            "kind": None,
            "family": None,
            "samples": False,
            "limit": 20,
            "status": False,
            "alternatives": False,
        },
        "logic_plugin_controls": {
            "plugin_id": "",
            "query": "",
            "kind": None,
            "offset": 0,
            "limit": 50,
        },
    }
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        await clients.connect(Peer("other", url=endpoint, token="other-test-" + "b" * 40))
        listing = {t.name: t for t in (await clients.sessions["local"].list_tools()).tools}
        for name, defaults_by_name in defaults.items():
            tool = listing[name]
            assert tool.annotations.model_dump(exclude_none=True) == {
                "readOnlyHint": True,
                "destructiveHint": False,
                "openWorldHint": False,
            }
            assert tool.inputSchema["type"] == "object"
            assert not tool.inputSchema.get("required")
            fields = tool.inputSchema["properties"]
            assert set(fields) == set(defaults_by_name)
            for key, default in defaults_by_name.items():
                assert fields[key]["default"] == default
                if default is None:
                    assert fields[key]["anyOf"] == [{"type": "string"}, {"type": "null"}]
                else:
                    assert (
                        fields[key]["type"]
                        == {
                            str: "string",
                            bool: "boolean",
                            int: "integer",
                        }[type(default)]
                    )
            assert tool.outputSchema is not None

        async def call(peer, tool, args):
            result = await clients.call(peer, tool, args)
            assert not result.isError
            return result.structuredContent

        status = await call("other", "logic_library", {"status": True})
        assert status["state"] == "ready" and status["factory"]["status"] == "exact_match"
        assert "counts" not in status and "unavailable_scope_count" not in status
        query = {"kind": "midi_file"}
        allowed = await call("local", "logic_library", query)
        assert [hit["name"] for hit in allowed["results"]] == ["Authorized"]
        assert not (await call("other", "logic_library", query))["results"]
        exact = {"catalog_id": allowed["results"][0]["id"]}
        assert (await call("local", "logic_library", exact))["entry"]["name"] == "Authorized"
        assert (await call("other", "logic_library", exact)) == {
            "error": "Katalog-ID nicht verfügbar"
        }
        outside_id = index.search("Outside", kind="midi_file")[0]["id"]
        assert (await call("local", "logic_library", {"catalog_id": outside_id})) == {
            "error": "Katalog-ID nicht verfügbar"
        }
        assert (await call("other", "logic_knowledge", {}))["skill"] == "kira-logic"
        controls = await call("other", "logic_plugin_controls", {"plugin_id": "logic:compressor"})
        assert controls["plugin_id"] == "logic:compressor" and controls["controls"]
        results = await call(
            "other",
            "read_tools",
            {
                "calls": [
                    {"tool": "logic_knowledge", "arguments": {}},
                    {"tool": "logic_library", "arguments": query},
                    {
                        "tool": "logic_plugin_controls",
                        "arguments": {"query": "compressor", "limit": 1},
                    },
                ],
                "result_format": "structured",
            },
        )
        assert results["complete"]
        batch = [entry["result"]["structuredContent"] for entry in results["results"]]
        assert batch[0]["skill"] == "kira-logic"
        assert batch[1]["results"] == []
        assert batch[2]["limit"] == 1

        # Exercise the indexed and in-progress branches through the same HTTP tool.
        monkeypatch.setattr(api, "_request_refresh", lambda: (None, "indexing"))
        pending = await call("other", "logic_library", query)
        assert not pending["results"] and pending["sync"]["state"] == "indexing"
        factory = await call(
            "other", "logic_library", {"kind": "stock", "query": "tape delay", "limit": 1}
        )
        assert factory["sync"]["state"] == "indexing"
        assert factory["results"][0]["id"] == "stock:audio_fx:tape-delay"
    assert bridge.store.db.execute("select count(*) from tasks").fetchone()[0] == before


def test_headless_host_registration_imports_no_logic_implementation():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import asyncio
import sys
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from kirabridge.logicgen.hosted import register_logic_read_tools

server = FastMCP("headless Logic fixture")
def unexpected(*args):
    raise AssertionError("Registration alone must not authenticate or access the host")
register_logic_read_tools(
    server, identity=unexpected, read_scope=unexpected,
    annotations=ToolAnnotations(readOnlyHint=True),
)
assert {item.name for item in asyncio.run(server.list_tools())} == {
    "logic_library", "logic_knowledge", "logic_plugin_controls",
}
assert not {
    "kirabridge.logicgen.api", "kirabridge.logicgen.catalog", "kirabridge.logicgen.plugins",
    "kirabridge.logicgen.plugin_controls", "kirabridge.logicgen.knowledge",
} & set(sys.modules)
""",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 0, result.stderr
