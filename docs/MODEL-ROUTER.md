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
- **Ranking**: free before paid, then lower output price, larger context, provider, model.
- **Rejections** are catalogue facts or an explicit caller choice: `retired`,
  `capability_missing`, `context_too_small`, `capabilities_unknown`, `not_in_catalog`,
  `price_unknown`, `over_price_ceiling`, `paid_not_allowed`.
- An unavailable catalogue for one provider is reported in `sources` and does not
  stop the other provider.

Open: Groq has a connector description only; no execution adapter yet. The router is
not wired into task dispatch or `agent_inventory`. No approval field from TollGate is
consumed yet because the `tollgate.kiros.v1` rows carry none.
