"""Local browser authentication and real durable team operations, without models."""

import json
import shutil
import subprocess

import httpx
import pytest
from conftest import request

from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import AgentConfig, PrincipalConfig, TeamConfig, TeamWorkerConfig
from kirabridge.operator_application import operator_application
from kirabridge.session_identity import issue
from kirabridge.team_console import MAX_REQUEST_BYTES
from kirabridge.team_manager.models import TeamCreate, TeamMessageSend, TeamWorkCreate

KEY = "team-browser-tests-" + "x" * 48


@pytest.fixture
def team_bridge(config):
    capabilities = ["team.manage", "team.read", "team.write", "task.read"]
    for name in ("local", "chatgpt", "codex", "grok", "other"):
        config.principals[name] = PrincipalConfig(
            approval_mode="automatic", capabilities=capabilities.copy()
        )
    config.team = TeamConfig(
        enabled=True,
        workers={name: TeamWorkerConfig() for name in config.principals},
    )
    instance = Bridge(config)
    yield instance
    instance.store.close()


def browser(bridge, **kwargs):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(
            app=ApprovalConsole(operator_application(bridge), KEY), **kwargs
        ),
        base_url=ORIGIN,
    )


def headers():
    return {"Authorization": "Bearer " + signed_token(KEY, "session"), "Origin": ORIGIN}


def new_team(bridge, team_id="test-team", owner="local"):
    return bridge.teams.create(
        owner,
        TeamCreate(
            team_id=team_id,
            name="Test team",
            members={owner: "coordinator", "codex": "worker", "grok": "reviewer"},
            coordinator=owner,
            idempotency_key="create-" + team_id,
        ),
    )


async def test_team_routes_retain_local_auth_origin_and_csp_boundaries(team_bridge):
    async with browser(team_bridge) as client:
        page = await client.get("/team")
        assert page.status_code == 200
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert page.headers["cache-control"] == "no-store"
        assert (await client.get("/api/team")).status_code == 401
        assert (
            await client.get("/api/team", headers={**headers(), "Host": "attacker.example"})
        ).status_code == 403
        bad = await client.post(
            "/api/team",
            headers={**headers(), "Origin": "https://attacker.example"},
            json={},
        )
        assert bad.status_code == 403
        assert "access-control-allow-origin" not in bad.headers
    async with browser(team_bridge, client=("203.0.113.4", 1234)) as remote:
        assert (await remote.get("/team", headers=headers())).status_code == 403
    assert team_bridge.store.db.execute("SELECT count(*) FROM teams").fetchone()[0] == 0


async def test_browser_creates_team_as_local_and_changes_coordinator_with_revision(team_bridge):
    payload = {
        "team_id": "browser-team",
        "name": "Our team",
        "members": {"local": "worker", "chatgpt": "coordinator", "codex": "worker"},
        "coordinator": "chatgpt",
        "idempotency_key": "create-once",
    }
    async with browser(team_bridge) as client:
        first = await client.post("/api/team", headers=headers(), json=payload)
        assert first.status_code == 200
        team = first.json()
        assert team["owner"] == "local" and team["coordinator"] == "chatgpt"
        repeated = await client.post("/api/team", headers=headers(), json=payload)
        assert repeated.json()["id"] == team["id"]
        endpoint = "/api/team/browser-team/roles"
        change = {
            "member": "codex",
            "role": "coordinator",
            "expected_revision": team["revision"],
            "idempotency_key": "choose-codex",
        }
        changed = (await client.post(endpoint, headers=headers(), json=change)).json()
        assert changed["coordinator"] == "codex"
        assert changed["members"]["chatgpt"]["role"] == "worker"
        assert changed["owner"] == "local"
        stale = {**change, "member": "chatgpt", "idempotency_key": "stale-revision"}
        denied = await client.post(endpoint, headers=headers(), json=stale)
        assert denied.json()["error"] == "team_revision_conflict"
        current = (await client.get("/api/team/browser-team", headers=headers())).json()
        assert current["coordinator"] == "codex"
    assert team_bridge.store.db.execute("SELECT count(*) FROM teams").fetchone()[0] == 1


async def test_browser_cannot_impersonate_a_member_or_override_routed_team(team_bridge):
    new_team(team_bridge)
    async with browser(team_bridge) as client:
        endpoint = "/api/team/test-team/messages"
        payload = {
            "recipient": "codex",
            "body": "Question",
            "idempotency_key": "one-question",
        }
        for extra in ({"sender": "grok"}, {"principal": "grok"}, {"team_id": "other-team"}):
            result = await client.post(endpoint, headers=headers(), json={**payload, **extra})
            assert result.status_code == 400
        sent = (await client.post(endpoint, headers=headers(), json=payload)).json()
        assert sent["sender"] == "local" and sent["recipient"] == "codex"
        assert (await client.post(endpoint, headers=headers(), json=payload)).json()["id"] == sent[
            "id"
        ]
        assert (
            await client.post(endpoint, headers=headers(), json={**payload, "body": "Changed"})
        ).json()["error"] == "idempotency_conflict"
    assert team_bridge.store.db.execute("SELECT count(*) FROM team_messages").fetchone()[0] == 1


async def test_large_unicode_message_and_only_actual_recipient_acknowledgement(team_bridge):
    new_team(team_bridge)
    body = "Nachricht mit Umlauten äöü\n" * 220
    async with browser(team_bridge) as client:
        sent = await client.post(
            "/api/team/test-team/messages",
            headers=headers(),
            json={"recipient": "codex", "body": body, "idempotency_key": "unicode"},
        )
        assert sent.status_code == 200 and sent.json()["body"] == body
        forbidden = await client.post(
            "/api/team/test-team/messages/" + sent.json()["id"] + "/ack",
            headers=headers(),
            json={},
        )
        assert forbidden.status_code == 404
        incoming = team_bridge.teams.send(
            "codex",
            TeamMessageSend(
                team_id="test-team",
                recipient="local",
                body="<script>window.untrustedExecuted = true</script>",
                idempotency_key="incoming",
            ),
        )
        endpoint = "/api/team/test-team/messages/" + incoming["id"] + "/ack"
        first = (await client.post(endpoint, headers=headers(), json={})).json()
        second = (await client.post(endpoint, headers=headers(), json={})).json()
        assert first["acknowledged"] == second["acknowledged"]
        assert first["acknowledged"] is not None
        history = (await client.get("/api/team/test-team/messages", headers=headers())).json()
        assert [value["body"] for value in history["messages"]] == [body, incoming["body"]]
    assert team_bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0


@pytest.mark.parametrize("history_size", [705, 10_050])
async def test_latest_messages_keep_the_same_visible_team_history_without_ack(
    team_bridge, history_size
):
    new_team(team_bridge)
    new_team(team_bridge, team_id="foreign", owner="other")
    target, _ = issue(team_bridge.store, "local", "local")
    sibling, _ = issue(team_bridge.store, "local", "local")
    db = team_bridge.store.db
    insert = (
        "INSERT INTO team_messages(id, team_id, sender, recipient, kind, body, created, "
        "acknowledged, recipient_session) VALUES (?, ?, 'codex', 'local', 'result', "
        "'Synthetic result', 1, ?, ?)"
    )
    db.executemany(
        insert,
        (
            (f"visible-{number}", "test-team", 2 if number == history_size - 1 else None, None)
            for number in range(1, history_size + 1)
        ),
    )
    db.execute(
        "INSERT INTO queue_holds VALUES ('team-messages', ?, 'codex', 1, 'fixture')",
        (f"visible-{history_size}",),
    )
    db.executemany(
        insert,
        ((f"hidden-{number}", "test-team", None, sibling) for number in range(35)),
    )
    db.execute(insert, ("target", "test-team", None, target))
    db.execute(insert, ("foreign", "foreign", None, None))
    changes = db.total_changes
    expected_ids = [f"visible-{number}" for number in range(history_size - 29, history_size + 1)]

    endpoint = "/api/team/test-team/messages"
    latest = "?latest=1&limit=30"
    async with browser(team_bridge) as client:
        assert (await client.get(endpoint + latest)).status_code == 401
        denied = await client.get("/api/team/foreign/messages" + latest, headers=headers())
        assert denied.status_code == 404
        newest = await client.get(endpoint + latest, headers=headers())
        assert newest.status_code == 200
        result = newest.json()
        assert [row["id"] for row in result["messages"]] == expected_ids
        assert result["next_cursor"] == result["messages"][-1]["seq"]
        assert result["messages"][-2]["acknowledged"] == 2
        assert result["messages"][-1]["acknowledged"] is None

        history = []
        cursor = 0
        for _ in range(history_size // 50 + 1):
            page = await client.get(endpoint, params={"after": cursor}, headers=headers())
            assert page.status_code == 200
            oldest = page.json()
            history.extend(oldest["messages"])
            if len(oldest["messages"]) < 50:
                break
            assert oldest["next_cursor"] > cursor
            cursor = oldest["next_cursor"]
        else:
            pytest.fail("The chronological cursor did not reach the end of the team history")
        assert len(history) == history_size
        assert result["messages"] == history[-30:]

    domain = team_bridge.teams
    assert domain.messages("local", "test-team", limit=30, latest=True) == result
    scoped = domain.messages("local", "test-team", limit=30, session=target, latest=True)
    assert [row["id"] for row in scoped["messages"]] == [*expected_ids[1:], "target"]
    assert db.total_changes == changes


async def test_external_local_work_can_be_claimed_reported_and_shared_with_evidence(team_bridge):
    new_team(team_bridge)
    value = team_bridge.teams.delegate(
        "grok",
        TeamWorkCreate(
            team_id="test-team",
            assignee="local",
            title="Review result",
            body="Review this intentionally shared text.",
            idempotency_key="external-work",
        ),
    )
    endpoint = "/api/team/test-team/work/" + value["id"]
    async with browser(team_bridge) as client:
        claimed = await client.post(
            endpoint + "/claim", headers=headers(), json={"idempotency_key": "claim"}
        )
        assert claimed.json()["state"] == "accepted_manual"
        complete = {"result": "Checked äöü", "success": True, "idempotency_key": "result"}
        final = (await client.post(endpoint + "/complete", headers=headers(), json=complete)).json()
        assert final["state"] == "completed" and final["result"] == "Checked äöü"
        assert final["evidence"]["kind"] == "assignee_report"
        assert final["evidence"]["project_completion_verified"] is False
        assert final["core_task_id"] is None
        assert (await client.get(endpoint, headers=headers())).json() == final
        assert (
            await client.post(endpoint + "/complete", headers=headers(), json=complete)
        ).json() == final
    assert team_bridge.teams.work_get("codex", "test-team", value["id"])["result"] == "Checked äöü"
    assert team_bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0


async def test_browser_cannot_report_other_assignees_or_import_private_tasks(team_bridge):
    new_team(team_bridge)
    value = team_bridge.teams.delegate(
        "local",
        TeamWorkCreate(
            team_id="test-team",
            assignee="codex",
            title="Shared work",
            body="Visible to team",
            idempotency_key="owned-by-codex",
        ),
    )
    team_bridge.config.principals["other"].capabilities.append("file.read")
    team_bridge.config.principals["other"].approval_mode = "manual"
    private = request("file.read", {"path": "/private-only-secret"}, task_id="private-task")
    team_bridge.prepare("other", private)
    async with browser(team_bridge) as client:
        endpoint = "/api/team/test-team/work/" + value["id"]
        denied = await client.post(
            endpoint + "/complete",
            headers=headers(),
            json={"result": "Fake success", "idempotency_key": "false-report"},
        )
        assert denied.json()["error"] == "team_assignee_denied"
        listing = await client.get("/api/team/test-team/work", headers=headers())
        assert "private-task" not in listing.text
        assert "private-only-secret" not in listing.text
        assert (await client.get(endpoint, headers=headers())).json()["state"] == "queued_manual"
    assert team_bridge.store.get("private-task")["state"] == "created"


async def test_nonmember_team_and_work_remain_inaccessible_to_local_browser(team_bridge):
    new_team(team_bridge, team_id="foreign", owner="other")
    value = team_bridge.teams.delegate(
        "other",
        TeamWorkCreate(
            team_id="foreign",
            assignee="codex",
            title="Private team",
            body="Foreign content",
            idempotency_key="foreign-work",
        ),
    )
    async with browser(team_bridge) as client:
        assert (await client.get("/api/team", headers=headers())).json()["teams"] == []
        for path in (
            "/api/team/foreign",
            "/api/team/foreign/messages",
            "/api/team/foreign/work/" + value["id"],
            "/api/team/foreign/events",
        ):
            response = await client.get(path, headers=headers())
            assert response.status_code == 404 and "Foreign content" not in response.text


async def test_catalog_reports_configuration_without_claiming_native_authentication(team_bridge):
    policy = team_bridge.config.principals["codex"]
    policy.capabilities.append("agent.execute")
    policy.agents = ["codex"]
    team_bridge.config.agents["codex"] = AgentConfig(kind="codex")
    team_bridge.config.team.workers["codex"] = TeamWorkerConfig(agent="codex", cwd="/tmp")
    team_bridge.config.team.workers["grok"] = TeamWorkerConfig(agent="grok", cwd="/tmp")
    async with browser(team_bridge) as client:
        result = (await client.get("/api/team", headers=headers())).json()
        rows = {value["principal"]: value for value in result["roster"]}
        assert result["principal"] == "local"
        assert rows["local"]["execution"] == "external"
        assert rows["codex"]["execution"] == "automatic"
        assert rows["codex"]["authentication_status"] == "unknown"
        assert rows["grok"]["execution"] == "blocked"
        team_bridge.config.team.enabled = False
        disabled = (await client.get("/api/team", headers=headers())).json()
        assert disabled["enabled"] is False and disabled["teams"] == []


@pytest.mark.parametrize("level,execution", [("full", "automatic"), ("ask", "blocked")])
async def test_roster_uses_effective_worker_permission_not_legacy_approval_mode(
    team_bridge, level, execution
):
    policy = team_bridge.config.principals["codex"]
    policy.permission_level = level
    policy.approval_mode = "manual"
    policy.capabilities.append("agent.execute")
    policy.agents = ["codex"]
    team_bridge.config.agents["codex"] = AgentConfig(kind="codex")
    team_bridge.config.team.workers["codex"] = TeamWorkerConfig(agent="codex", cwd="/tmp")
    async with browser(team_bridge) as client:
        result = (await client.get("/api/team", headers=headers())).json()
        assert (
            next(row for row in result["roster"] if row["principal"] == "codex")["execution"]
            == execution
        )


@pytest.mark.parametrize(
    "query",
    [
        "after=-1",
        "limit=51",
        "after=no",
        "after=1&after=2",
        "sender=grok",
        "latest=2",
        "latest=1&latest=1",
        "latest=1&limit=51",
    ],
)
async def test_browser_page_parameters_are_bounded_and_unambiguous(team_bridge, query):
    new_team(team_bridge)
    async with browser(team_bridge) as client:
        result = await client.get("/api/team/test-team/messages?" + query, headers=headers())
        assert result.status_code == 400


async def test_browser_rejects_oversized_duplicate_nonobject_and_unknown_json(team_bridge):
    new_team(team_bridge)
    endpoint = "/api/team/test-team/messages"
    async with browser(team_bridge) as client:
        request_headers = {**headers(), "Content-Type": "application/json"}
        duplicate = '{"recipient":"codex","recipient":"grok"}'
        assert (
            await client.post(endpoint, headers=request_headers, content=duplicate)
        ).status_code == 400
        for invalid in ([], {"body": "x", "sender": "codex"}):
            assert (await client.post(endpoint, headers=headers(), json=invalid)).status_code == 400
        oversized = json.dumps({"body": "x" * MAX_REQUEST_BYTES})
        assert (
            await client.post(endpoint, headers=request_headers, content=oversized)
        ).status_code == 413
    assert team_bridge.store.db.execute("SELECT count(*) FROM team_messages").fetchone()[0] == 0


def test_message_form_attempts_once_without_retaining_a_pending_intent():
    from kirabridge.team_console import JAVASCRIPT

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the team form behavior")
    script = JAVASCRIPT[JAVASCRIPT.index("async function api(") : JAVASCRIPT.index("function key(")]
    script += JAVASCRIPT[
        JAVASCRIPT.index("async function mutate(") : JAVASCRIPT.index('$("create-team").addEvent')
    ]
    script += r"""
const assert = require("node:assert/strict");
let busy = false, uncertain = false, seen;
const pendingIntents = {}, localStorage = {getItem: () => ""};
const fields = {"message-body": {}, "message-reply": {}};
const $ = key => fields[key], t = key => key, notice = key => {seen = key;};
const fail = code => ({code}), loadSelected = async () => {};
const form = {id: "send-message", disabled: false};
(async () => {
  for (const [outcome, label] of [
    ["waking", "messageAttempt"], ["failed", "messageFailed"],
    [undefined, "messageLogged"], ["disconnect", "messageUnknown"]
  ]) {
    let calls = 0;
    $("message-body").value = "one attempt";
    $("message-reply").value = "reference";
    global.fetch = async (path, options) => {
      calls++;
      assert.equal(options.redirect, "error");
      assert.equal(JSON.parse(options.body).idempotency_key, "fresh");
      if (outcome === "disconnect") throw Error("offline");
      return {ok: true, json: async () => ({wake_state: outcome})};
    };
    await mutate(form, "/api/team/test/messages", {idempotency_key: "fresh"});
    assert.equal(calls, 1);
    assert.equal(seen, label);
    assert.equal($("message-body").value, "");
    assert.equal($("message-reply").value, "");
    assert.deepEqual(pendingIntents, {});
    assert.equal(form.disabled || busy || uncertain, false);
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", script], check=True, timeout=10)


async def test_local_console_never_supplies_a_target_session(team_bridge):
    from kirabridge.team_manager.models import TeamWorkClaim

    new_team(team_bridge)
    sid, secret = issue(team_bridge.store, "local", "codex")
    item = team_bridge.teams.delegate(
        "grok",
        TeamWorkCreate(
            team_id="test-team",
            assignee="local",
            assignee_session=sid,
            title="Addressed",
            body="Only this window",
            idempotency_key="target",
        ),
    )
    endpoint = "/api/team/test-team/work/" + item["id"]
    async with browser(team_bridge) as client:
        for state, action, fields in (
            ("queued_manual", "claim", {}),
            ("accepted_manual", "complete", {"result": "wrong window"}),
        ):
            page = await client.get("/api/team/test-team/work", headers=headers())
            row = page.json()["work"][0]
            assert row["assignee_session"] == sid and row["state"] == state
            assert secret not in page.text
            response = await client.post(
                endpoint + "/" + action,
                headers=headers(),
                json={"idempotency_key": "browser-" + action, **fields},
            )
            assert response.json()["error"] == "session_unauthorized"
            assert (await client.get(endpoint, headers=headers())).json() == row
            if action == "claim":
                team_bridge.teams.work_claim(
                    "local",
                    TeamWorkClaim(team_id="test-team", work_id=item["id"], idempotency_key="cli"),
                    session=sid,
                )


def test_render_work_displays_target_as_text_and_only_offers_local_inbox_actions():
    from kirabridge.team_console import JAVASCRIPT

    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed for the team work DOM probe")
    script = JAVASCRIPT[: JAVASCRIPT.index("function notice(")]
    script += JAVASCRIPT[
        JAVASCRIPT.index("function members(") : JAVASCRIPT.index("function selectOptions(")
    ]
    script += JAVASCRIPT[
        JAVASCRIPT.index("function detail(") : JAVASCRIPT.index("function renderMessages(")
    ]
    script += r"""
const assert = require("node:assert/strict");
const document = {
  createElement: tag => ({
    tag, children: [], append(...items) {this.children.push(...items)},
    replaceChildren() {this.children = []}, addEventListener() {},
    set innerHTML(_) {throw Error("unexpected HTML")}
  }),
  getElementById: () => root
};
const root = document.createElement("div");
catalog = {principal: "local"};
current = {members: {local: "worker"}};
function check(row, action) {
  workRows.set(1, {id: 1, title: "Work", assigned_by: "lead", assignee: "local", ...row});
  renderWork();
  assert.equal(root.children.length, 1);
  const items = root.children[0].children;
  const target = items.find(x => x.className === "work-target");
  if (row.assignee_session != null) {
    const label = language === "de" ? "Zielsitzung" : "Target session";
    assert.equal(target.textContent, label + " · " + row.assignee_session);
    assert.ok(items.indexOf(target) < items.findIndex(x => x.tag === "details"));
  } else assert.equal(target, undefined);
  assert.deepEqual(items.filter(x => ["button", "form"].includes(x.tag)).map(x => x.tag),
                   action ? [action] : []);
}
for (language of ["de", "en"]) {
  for (const [state, action] of [["queued_manual","button"], ["accepted_manual","form"]]) {
    for (const assignee_session of ["codex#1", "codex#2", "<b>literal</b>"]) {
      check({state, assignee_session});
    }
    check({state, assignee:"codex", assignee_session:"codex#3"});
    check({state, assignee:"codex"});
    check({state}, action);
    check({state, assignee_session:null}, action);
    check({state, core_task_id:"automatic"});
    check({state, evidence:{worker_session:"codex#1"}});
    current.members.local = "observer";
    check({state});
    current.members.local = "worker";
  }
  check({state:"completed", assignee_session:"codex#1", result:"ok"});
  check({state:"queued"});
}
"""
    subprocess.run([node, "-"], input=script, text=True, check=True, timeout=10)
