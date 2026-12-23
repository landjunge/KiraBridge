# OpenRouter API in KiraBridge

The catalog examples date from **22 November 2026**. The RC91 source
adapter sends bounded Chat Completions requests for each KiraBridge task. It
does not run local commands or resume provider sessions. Explicitly granted
tool calls use the existing task-scoped KiraBridge MCP proxy.

## Provider and credential source

The endpoint is fixed to `https://openrouter.ai/api/v1/chat/completions`; a
profile cannot redirect the API key to another host.

Use the fixed `OPENROUTER_API_KEY` environment variable for servers and
cross-platform deployments. On macOS desktop installs, the explicit
`macos_keychain` source first reads the fixed `KiraBridge.OpenRouter` /
`openrouter` generic-password item into memory. If it is absent or unavailable,
the adapter falls back to the mapped OpenRouter API credential in
`~/.local/share/opencode/auth.json` (`openrouter.type=api`, `openrouter.key`).
The file must be a regular user-owned file with no group or other permissions.
The adapter only reads the value into memory; it never prints or copies it.
`kirabridge openrouter credential-import` still uses the system `security`
tool's hidden TTY prompt to populate the preferred Keychain item, and
`kirabridge openrouter credential-status` reports only whether either local
source is available. The adapter never saves the key, returns it in task
evidence, or includes it in an error.

```toml
[agents.openrouter]
kind = "openrouter_api"
openrouter_credential_source = "environment"
model = "particle-ai/particle-1:free"
openrouter_fallback_models = ["baidu/ernie-5.5-flash-preview:free"]
openrouter_max_prompt_bytes = 262144
openrouter_max_output_tokens = 1024
openrouter_allow_paid = false
# Optional: only these no-shell MCP bridge tools are eligible for exposure.
bridge_tools = true
openrouter_mcp_tools = ["task_request", "task_get"]
openrouter_mcp_operations = ["file.read", "file.list", "file.write"]
openrouter_mcp_read_roots = []
openrouter_max_tool_calls = 8
openrouter_max_turns = 4
openrouter_max_tool_result_bytes = 32768
```

Provide `OPENROUTER_API_KEY` to the KiraBridge service. The config stores only
the fixed variable name. On a macOS desktop, use
`openrouter_credential_source = "macos_keychain"`; KiraBridge prefers its own
Keychain item and then uses OpenCode's mapped credential. Server deployments
must use the environment source. Add the agent identity to the existing principal's
agent allowlist and use normal `task_request` / `task_get` permissions.

## Free and paid routing

The fixed route defaults to `particle-ai/particle-1:free`. Each Chat Completions
request names exactly one model. KiraBridge sets `provider.allow_fallbacks` to
`false` and caps both prompt and completion prices at zero for free turns.
If the response omits the selected model or names a different one, the adapter
stops before tool execution and reports an uncertain outcome. It does not
retry the turn.

With automatic free selection enabled, the configured model and
`openrouter_fallback_models` are candidates for local selection before a
request. The provider receives only the selected ID. Selection requires an
eligible free route for the requested capabilities. A missing eligible route
stops the task.

Paid turns are disabled in this integration. Even with
`openrouter_allow_paid = true` and configured budget limits, the adapter
rejects the reviewed paid model with `tollgate_required` before an HTTP
request. It does not fetch public pricing to authorize a paid turn.
The price and budget checks remain separate safeguards. A price shown in
the TollGate catalog grants no permission to spend.

## Tool and data scope

OpenRouter's catalog reports tool-call support for the pinned models. KiraBridge
uses the existing task-scoped stdio MCP proxy and `AgentTaskPolicy`, which bind
the task, owner, arguments and CWD, filter the tool catalog, recheck permissions
per call and consume the task call budget before dispatch. OpenRouter's separate
operator allowlist accepts only `task_request`, `task_get`, `task_events`,
`read_query`, and bridge status/catalog tools. Child operations are limited to
`file.read`, `file.list`, `file.write`, and `file.mkdir`, scoped by current
principal roots and task CWD. Shell, terminal, and arbitrary operation dispatch
are not exposed. File writes additionally require explicit operator and
principal local-tool grants plus task-supplied operation scope. Tool turns,
calls, results and request bytes are bounded. An uncertain MCP outcome is
never replayed automatically.

OpenRouter reports that these free endpoints are not available through EU
in-region routing at the checked date. Send only data authorized for that
provider route.

## Official references

- [OpenRouter model catalog API](https://openrouter.ai/api/v1/models)
- [Particle-1 free model](https://openrouter.ai/particle-ai/particle-1:free)
- [DeepSeek V4.1 Flash](https://openrouter.ai/deepseek/deepseek-v4.1-flash)
- [OpenRouter free models and rate limits](https://openrouter.ai/collections/free-models)
- [OpenRouter model fallback routing](https://openrouter.ai/blog/insights/model-routing/)
- [OpenRouter `provider.max_price`](https://openrouter.ai/docs/guides/routing/provider-selection#max-price)
- [OpenCode provider credential export](https://opencode.ai/docs/cli/providers/)
