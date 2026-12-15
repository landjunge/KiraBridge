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

Open: Groq has a connector description only; no execution adapter yet. The router, the
failover and the app notice are not wired into task dispatch, `agent_inventory` or the UI.
Signalling provider outage / free-limit as `Failure` is up to the execution adapters. No approval field from TollGate is
consumed yet because the `tollgate.kiros.v1` rows carry none.
