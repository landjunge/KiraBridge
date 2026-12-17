# KiraBridge 0.8.0 RC91

Fixes macOS release activation when an existing LaunchAgent carries `PYTHONPATH` or another Python environment override. A pinned release service now imports from its own verified release package, while retaining unrelated service variables. This prevents a stale Logic extension overlay from shadowing the RC91 package and withholding the ETC MCP tools.

The source change is covered by the focused installer test `test_pinned_release_service_drops_ambient_python_overrides`. Intel-Mac activation and Eos MCP readback remain pending until the RC91 package is built and installed.
