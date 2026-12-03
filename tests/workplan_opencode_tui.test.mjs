import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import test from "node:test";
import { makeHandler } from "../src/kirabridge/workplan_opencode_tui.mjs";

const scope = { session: "ses_One", directory: "/fixture", provider: "local", model: "fixture" };
const key = Buffer.alloc(32, 7);
function signed(user = "msg_User", answer = "msg_Answer") {
  const nonce = "1".repeat(64);
  const fields = ["submit", nonce, scope.session, user, answer];
  return { nonce, session: scope.session, user, assistant: answer,
           auth: createHmac("sha256", key).update(JSON.stringify(fields)).digest("hex") };
}

function fixture() {
  const operations = [];
  const prompt = { session: scope.session, ref: {
    focused: true, current: { input: "", parts: [] },
    set(value) { operations.push(value.input); },
    submit() { operations.push("submit"); },
  } };
  const api = {
    route: { current: { name: "session", params: { sessionID: scope.session } } },
    renderer: { currentFocusedRenderable: { plainText: "", traits: { suspend: false } } },
    ui: { dialog: { open: false } },
    state: {
      path: { directory: scope.directory },
      provider: [{ id: scope.provider, models: { [scope.model]: {} } }],
      session: {
        status: () => ({ type: "idle" }),
        messages: () => [
          { role: "user", id: "msg_User" },
          { role: "assistant", id: "msg_Answer", parentID: "msg_User", finish: "stop",
            time: { completed: 1 }, providerID: scope.provider, modelID: scope.model },
        ],
      },
    },
  };
  return { api, prompt, operations, handler: makeHandler(api, scope, key, () => prompt) };
}

test("the native guard submits one fixed literal for the exact latest turn", () => {
  const { handler, operations } = fixture();
  assert.equal(handler(signed()).state, "attempted");
  assert.equal(handler(signed()).state, "refused");
  assert.deepEqual(operations, ["Weitermachen", "submit"]);
});

for (const [name, change] of Object.entries({
  "another session": ({ api }) => { api.route.current.params.sessionID = "ses_Other"; },
  "shell mode": ({ api }) => { api.renderer.currentFocusedRenderable.traits.suspend = true; },
  "unsynchronized draft": ({ api }) => { api.renderer.currentFocusedRenderable.plainText = "draft"; },
  "more than one model": ({ api }) => { api.state.provider[0].models.other = {}; },
  "a model variant": ({ api }) => { api.state.provider[0].models.fixture.variants = { high: {} }; },
  "an open dialog": ({ api }) => { api.ui.dialog.open = true; },
  "new native work": ({ api }) => { api.state.session.status = () => ({ type: "busy" }); },
  "a draft": ({ prompt }) => { prompt.ref.current.input = "draft"; },
})) {
  test("refuses " + name, () => {
    const sample = fixture();
    change(sample);
    assert.equal(sample.handler(signed()).state, "refused");
    assert.deepEqual(sample.operations, []);
  });
}

test("refuses a stale turn or a forged request", () => {
  const { handler, operations } = fixture();
  assert.equal(handler(signed("msg_Stale")).state, "refused");
  assert.equal(handler({ ...signed(), auth: "0".repeat(64) }), null);
  assert.deepEqual(operations, []);
});
