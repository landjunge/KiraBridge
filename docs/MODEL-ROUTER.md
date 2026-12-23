# Model router (`kirabridge.model_router`)

Separate module on top of the TollGate catalogue reader. It ranks candidate models
and returns the selection plus a reason for every rejected model. It never sends a
provider request.

- **Connectors**: `OPENROUTER` and `GROQ` are independent `ProviderConnector`s with
  their own fixed endpoint, candidate models and credential reference.
- **TollGate** supplies capabilities, lifecycle, context and price rows through
  `TollGateModelCatalogReader.read_provider(provider, models)` (catalogue-only MCP mode).
- **4AllPass** owns credentials. The router carries only `credential_ref`
  (`4allpass:<provider>`); execution adapters resolve it at call time.
## Modes (`RouteRequest.mode`)

- **`fixed`** (Festes Modell): only `pinned=(provider, model)` is examined. It is never
  replaced; if the catalogue rejects it, `selected` is `None` with the reason. A paid
  pinned model still needs `allow_paid` on the request and on the connector.
- **`auto_free`** (Auto-Route · Free Providers, default): only connectors with
  `auto_route_approved=True` (Daniel's release) and models that the catalogue proves
  free (input and output price both 0, current). Paid allowances are ignored. If nothing
  qualifies, `pause_reason="no_free_provider"`; nothing is spent.
- **Credentials** come from 4AllPass: the router asks `credential_available(ref)`
  (presence only); a provider without one is skipped as `no_credential`.

## Failover (`next_route`)

After a failed attempt (`Failure(kind, execution)`):

| Situation | Outcome |
| --- | --- |
| fixed mode | `stay` - no switch |
| `kind` not `provider_unavailable`/`free_limit_reached` | `stay` |
| `execution` is `started` or `unknown` | `no_retry` - no blind repeat, no lookup |
| `execution=not_started`, free provider left | `switched` with `notice` (from, to, reason, German text) |
| no free provider left | `paused` with `notice`; no money is spent |

The failed provider is excluded from the next route. The caller must report
`execution=not_started` only when the provider confirmed nothing ran. The app shows
`Outcome.notice`; wiring that into the UI is not part of this module yet.

- **Ranking** (fixed mode with a paid pin only): free before paid, then lower output price, larger context, provider, model.
- **Rejections** are catalogue facts or an explicit caller choice: `retired`,
  `capability_missing`, `context_too_small`, `capabilities_unknown`, `not_in_catalog`,
  `price_unknown`, `over_price_ceiling`, `paid_not_allowed`.
- An unavailable catalogue for one provider is reported in `sources` and does not
  stop the other provider.

## Before starting a task

Use the read-only MCP tool `agent_inventory` with `catalog_provider="openrouter"`
or `"groq"`. Pass `catalog.next_offset` as `catalog_offset` for another page.
For a fixed selection supply `catalog_model` with the exact ID and omit the offset.
The preview reports capabilities, limits, lifecycle, price rows, sync status and
revision. For models with unknown capabilities, look up their rates by ID in
`catalog.unknown_capability_prices`. Missing rates remain unknown.
The preview does not authorize tasks, validate credentials or contact providers.

An explicit OpenRouter task model always wins. The configured model is also fixed
by default. Set `openrouter_auto_free=true` on an OpenRouter agent to allow
automatic selection from its reviewed model and configured fallback list when
the task omits the model. The adapter sends one ID and stops on an unconfirmed
response model before using tools. Paid limits remain separate.

The preview lists page-local free candidates for scoped, opted-in agents.
At dispatch the adapter evaluates the configured candidates together, including
tool requirements. The catalog must be synchronized, current, provider-matched
and revisioned. Missing capabilities, ambiguous rows and any unverified or
nonzero price component exclude a free route. With no candidate the adapter
reports `no_free_provider` before contacting the provider.

## Fixed Groq execution

A profile with `kind = "groq_api"` and one exact `model` accepts a single
text turn via `agent.execute`. The caller must have access to that agent.
Tools, resume, alternate endpoints, redirects and automatic switching are
disabled. The preview lists matching local agents without authorizing execution.

The adapter requires an explicit TollGate allow and a current synchronized
Groq row with text capability and known input and output prices. It never
overlays a test dataset. A paid request must repeat the exact profile model
in the task and requires both `groq_allow_paid = true` and a positive
`groq_max_cost_usd` in the profile. Unknown daily spend under an active
envelope stops paid dispatch. `groq_max_prompt_bytes` defaults to 65536 and
`groq_max_output_tokens` to 1024. The preflight estimate uses prompt bytes
plus 64 tokens for framing and the full output allowance. This is a local
estimate, not a provider-enforced billing ceiling.

After these checks the pinned TollGate credential interface resolves
`4allpass:groq` for the HTTP authorization header. A closed or unavailable
resolver stops the call. Keep credentials out of profiles and worker text.
The request uses the fixed [Groq chat completions API](https://console.groq.com/docs/api-reference).
A mismatched response model, missing usage or uncertain delivery requires
reconciliation before another attempt. The adapter does not retry.
Successful responses supply token counts and a catalogue estimate to the
ledger. Cached input is estimated at the full input rate. The estimate is
separate from any provider-reported cost.

### Fixed-model preflight

An exact model preview includes `budget_by_agent` only for matching local agents
visible to the caller. Values are `allow`, `deny`, `unknown` or `disabled`.
Catalog pages do not request budget decisions. Preview neither books spend nor
opens the vault. The execution path still evaluates its own current budget.

The optional OpenRouter issuer from the #872 test workspace requires a claimed
task and an enrolled 4AllPass receiver. The offline fixture exercises the
one-shot handoff with synthetic data. Neither module installs a signer or wires
a live provider. A budget decision cannot establish vault access. Keep
`credential_status` unverified until the receiver confirms the matching grant.
Run the issuer and handoff tests with KIRABRIDGE_TEST_4ALLPASS_SOURCE pointing
to the checkout containing protected_executor.

The OpenRouter transport sends a zero input/output price ceiling for every
free turn, including explicitly configured legacy routes. Provider switching
is disabled on those requests. If OpenRouter still reports a charge,
KiraBridge records the outcome as unconfirmed and stops before dispatching
any tools from that response.
