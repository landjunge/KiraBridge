/* node --test tests/agent_card_observation.test.cjs
 * Run the console's real refresh paths with synthetic in-memory observations only. */
"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../src/kirabridge/console_assets/center.js"), "utf8");
const part = (from, to) => {
  const start = source.indexOf(from), end = source.indexOf(to, start);
  assert.ok(start >= 0 && end > start);
  return source.slice(start, end);
};
const catalog = () => ({
  cli_inventory_available: true, observed_at: 20,
  agents: ["main", "review"].map(id => ({
    id, cli: "codex", configured: true, installed: true, active: true, state: "active",
    launch_choices: { model: ["configured"] },
  })),
  cli_cards: [{ cli: "codex", profiles: ["main", "review"], fallback: "main" }],
});
function fixture() {
  const host = { children: [], replaceChildren(...cards) { this.children = cards; }, setAttribute() {} };
  const ctx = {
    host, AbortController, pending: [], deadlines: [], reads: [], selectedCLIProfiles: new Map(),
    agentInventoryLoading: false, agentRecoveryPending: false, agentError: false, statusError: false,
    agentCatalog: null, statusData: null, agentLoad: null, activeView: "overview",
    uncertainLaunches: new Set(), startingAgents: new Set(), propertiesOpen: false, selectedAgent: null,
    document: { hidden: false, activeElement: {} },
    $: id => id === "cli-cards" ? host : { setAttribute() {}, removeAttribute() {}, focus() {} },
    setTimeout: (_, delay) => ctx.deadlines.push(delay), clearTimeout() {},
    api: async url => { ctx.reads.push(url); return ctx.pending.shift(); },
    localized: (_, en) => en, loadCoordinator() {}, renderKirOSStatus() {}, reportWorkspace() {},
    renderAgentDetails() {}, updateAgentCardStatuses() {},
    agentCard: profile => ({ dataset: { agentId: profile.id } }),
  };
  vm.createContext(ctx);
  vm.runInContext([
    part("async function observe(", "function uuid("),
    part("function agentActivity(", "function profileTeamBinding("),
    part("function selectAgent(", "function closeAgentProperties("),
    part("function renderAgentCards(", "async function readCoordinator("),
    part("function validAgentCatalog(", "function startAgent("),
  ].join("\n"), ctx);
  return ctx;
}
test("a failed observation retains card identity, selected profile and pending launch uncertainty", async () => {
  const ui = fixture(), first = catalog();
  first.cli_cards[0].fallback = "review";
  ui.pending.push(first, { cli_inventory_available: false }, catalog());
  await ui.loadAgentCards();
  ui.selectAgent(first.agents[1]);
  const card = ui.host.children[0];
  await ui.loadAgentCards();
  assert.equal(ui.host.children[0], card);
  assert.equal(ui.agentStatus(first.agents[1])[1], "Previously observed");
  assert.ok(ui.launchReason(first.agents[1]));
  ui.uncertainLaunches.add("review");
  ui.document.hidden = true;
  assert.equal(ui.recoverAgentCards(), undefined);
  ui.document.hidden = false;
  await ui.recoverAgentCards();
  assert.equal(ui.selectedAgent, "review");
  assert.equal(ui.host.children[0].dataset.agentId, "review");
  assert.equal(ui.agentError, false);
  assert.ok(ui.uncertainLaunches.has("review"));
  assert.equal(ui.reads.length, 3);
});
test("one in-flight read and at most one recovery, with CLI-specific deadline", async () => {
  const ui = fixture();
  ui.pending.push({}, {});
  const load = ui.loadAgentCards(true);
  assert.equal(ui.loadAgentCards(), load);
  await load;
  await ui.recoverAgentCards();
  await ui.recoverAgentCards();
  assert.deepEqual(ui.reads, ["/api/cli?fresh=1", "/api/cli"]);
  await ui.observe("/api/control/status");
  assert.deepEqual(ui.deadlines, [35000, 35000, 12000]);
  ui.pending.push(Promise.reject({ unauthorized: true }));
  await ui.loadAgentCards();
  assert.equal(ui.agentRecoveryPending, false);
});
test("reject incomplete, duplicate or crossed profile observations; accept a proven empty inventory", () => {
  const ui = fixture(), data = catalog();
  assert.equal(ui.validAgentCatalog({ ...data, cli_cards: [] }), false);
  assert.equal(ui.validAgentCatalog({ ...data, cli_cards: null }), false);
  assert.equal(ui.validAgentCatalog({ ...data, agents: [...data.agents, data.agents[0]] }), false);
  data.cli_cards[0].cli = "other";
  assert.equal(ui.validAgentCatalog(data), false);
  assert.equal(ui.validAgentCatalog({ ...data, cli_cards: [], agents: [] }), true);
  assert.equal(ui.validAgentCatalog({ ...data, agents: [{id:"inventory-x",cli:"x"}],
    cli_cards:[{cli:"x",profiles:[],fallback:"inventory-x"}] }), true);
});
test("missing and contradictory observations cannot claim activity or enable a start", () => {
  const ui = fixture();
  const agent = catalog().agents[0];
  for (const active of [undefined, null, "true", false]) {
    const row = { ...agent, active };
    assert.equal(ui.agentActivity(row), null);
    assert.ok(ui.launchReason(row));
  }
  ui.agentCatalog = catalog();
  ui.statusData = { observed_at: 30, services: [] };
  assert.equal(ui.agentActivity(agent), null);
  ui.statusData.services.push({id:agent.id,active:false,state:"inactive"});
  assert.equal(ui.launchReason(agent), "");
  ui.statusError = true;
  assert.equal(ui.agentActivity(agent), null);
  assert.ok(ui.launchReason(agent));
});
