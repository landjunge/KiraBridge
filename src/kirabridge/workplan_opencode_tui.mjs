import { createHmac, timingSafeEqual } from "node:crypto";
import { chmodSync, lstatSync, readFileSync } from "node:fs";
import { createServer } from "node:net";
import { dirname, isAbsolute } from "node:path";

const VERSION = "1.4.4";
const HEX = /^[0-9a-f]{64}$/;
const SESSION = /^ses_[A-Za-z0-9]{1,124}$/;
const MESSAGE = /^msg_[A-Za-z0-9]{1,124}$/;

function hmac(key, fields) {
  return createHmac("sha256", key).update(JSON.stringify(fields)).digest("hex");
}

function owned(path, kind) {
  const info = lstatSync(path);
  return info.uid === process.getuid() && !(info.mode & 0o077) && info[kind]();
}

export function makeHandler(api, scope, key, getPrompt) {
  let attemptedParent;
  return (request) => {
    if (!request || request.session !== scope.session || !HEX.test(request.nonce)
        || !MESSAGE.test(request.user) || !MESSAGE.test(request.assistant) || !HEX.test(request.auth)) {
      return null;
    }
    const identity = [request.nonce, request.session, request.user, request.assistant];
    if (!timingSafeEqual(Buffer.from(request.auth, "hex"),
                         Buffer.from(hmac(key, ["submit", ...identity]), "hex"))) {
      return null;
    }
    let state = "refused";
    const route = api.route.current;
    const target = getPrompt();
    const editor = api.renderer.currentFocusedRenderable;
    const catalog = api.state.provider.flatMap(provider =>
      Object.entries(provider.models).map(([id, model]) => [provider.id, id, model])
    );
    if (attemptedParent !== request.user && route.name === "session"
        && route.params?.sessionID === scope.session && api.state.path.directory === scope.directory
        && target?.session === scope.session && target.visible !== false && !target.disabled
        && target.ref?.focused && !api.ui.dialog.open && editor?.plainText === ""
        && editor.traits?.suspend === false && !editor.traits.status && !editor.traits.capture?.includes("submit")
        && target.ref.current.input === "" && target.ref.current.parts.length === 0
        && api.state.session.status(scope.session)?.type === "idle"
        && catalog.length === 1 && catalog[0][0] === scope.provider && catalog[0][1] === scope.model
        && Object.keys(catalog[0][2].variants ?? {}).length === 0) {
      const history = api.state.session.messages(scope.session);
      const user = history.findLast(message => message.role === "user");
      const answer = history.at(-1);
      if (user?.id === request.user && answer?.id === request.assistant && answer.role === "assistant"
          && answer.parentID === request.user && answer.finish === "stop" && answer.time?.completed
          && answer.providerID === scope.provider && answer.modelID === scope.model && !answer.error) {
        attemptedParent = request.user;
        // The known-session Prompt submits synchronously to its own route before
        // any await. The SDK's later reply is observed on the native SSE channel.
        target.ref.set({ input: "Weitermachen", parts: [] });
        target.ref.submit();
        state = "attempted";
      }
    }
    return { state, auth: hmac(key, [state, ...identity, process.pid]) };
  };
}

export default {
  id: "kirabridge-workplan-opencode",
  async tui(api) {
    const filename = process.env.KIRABRIDGE_OPENCODE_WORKPLAN_SCOPE;
    if (api.app.version !== VERSION || !filename || !isAbsolute(filename)
        || !owned(dirname(filename), "isDirectory") || !owned(filename, "isFile")) return;
    const scope = JSON.parse(readFileSync(filename, "utf8"));
    if (!SESSION.test(scope.session) || !isAbsolute(scope.directory)
        || !isAbsolute(scope.socket) || dirname(filename) !== dirname(scope.socket)
        || !HEX.test(scope.key) || typeof scope.provider !== "string" || typeof scope.model !== "string") return;
    const key = Buffer.from(scope.key, "hex");
    let target;
    api.slots.register({ slots: {
      session_prompt: (_context, props) => api.ui.Prompt({
        sessionID: props.session_id,
        visible: props.visible,
        disabled: props.disabled,
        onSubmit: props.on_submit,
        right: api.ui.Slot({ name: "session_prompt_right", session_id: props.session_id }),
        ref(ref) {
          target = ref ? { session: props.session_id, ref,
                           get visible() { return props.visible; },
                           get disabled() { return props.disabled; } } : undefined;
          props.ref?.(ref);
        },
      }),
    } });
    const handle = makeHandler(api, scope, key, () => target);
    const server = createServer(socket => {
      let raw = "";
      socket.setTimeout(1000, () => socket.destroy());
      socket.setEncoding("utf8");
      socket.on("data", chunk => {
        raw += chunk;
        if (raw.length > 1024) return socket.destroy();
        if (!raw.endsWith("\n")) return;
        try {
          const result = handle(JSON.parse(raw));
          if (result !== null) socket.end(JSON.stringify(result) + "\n");
          else socket.destroy();
        } catch {
          socket.destroy();
        }
      });
      socket.on("error", () => {});
    });
    server.on("error", () => server.close());
    server.listen(scope.socket, () => chmodSync(scope.socket, 0o600));
    api.lifecycle.onDispose(() => server.close());
  },
};
