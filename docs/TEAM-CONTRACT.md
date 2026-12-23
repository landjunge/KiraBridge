# Team implementation contract v1

Internal implementation contract, shared by the three implementation agents.
Root owns config, Bridge/MCP integration, activation and release packaging.

## Configuration (root implements)

`config.team`: enabled=False, workers=dict[str,TeamWorkerConfig] (max16), concurrency=2,
max_hops=6, max_work_per_root=32, max_pending_per_member=32, max_total_work=10000,
max_messages=10000, max_body_bytes=16384, max_result_bytes=65536,
max_actions_per_turn=4, max_runs_per_hour=24, max_teams=64. TeamWorkerConfig: agent:str|None=None, cwd:str|None=None,
timeout:float=120, response_framing:strict_json|work_reply_header='strict_json'. The workers mapping is an operator-owned participation AND
automatic-execution consent roster. A null agent is an external/manual member,
including ChatGPT. An automatic worker needs its own authenticated principal,
agent.execute capability, configured own agent grant, allowed fixed cwd and
automatic approval mode. Team roles never widen OS/file/executable permissions.

## Domain (team_domain implements)

`TeamManager(bridge)` at `bridge.teams`, `interface_version='1'`, `.wake=asyncio.Event`.
Own additive `team_*` SQLite tables via existing Store transaction; no Store
user_version change, no relaxation of private tasks/messages.

Models in team_manager/models.py, all strict existing Input subclasses:

- TeamCreate: team_id, name, members:dict[str,role], coordinator:str,
  idempotency_key. Creator is owner separately and is always a member.
- TeamRoleSet: team_id, member:str, role, active:bool=True,
  expected_revision:int, idempotency_key.
- TeamMessageSend: team_id, recipient:str, body:str, kind(question/answer/work/result/note),
  idempotency_key, reply_to:str|None=None. No caller-selected sender.
- TeamWorkCreate: team_id, assignee:str, title:str, body:str,
  idempotency_key, parent_id:str|None=None.
- TeamWorkClaim: team_id, work_id, idempotency_key.
- TeamWorkReprocess: team_id, work_id, core_task_id, expected_result_sha256, idempotency_key.
  Owner/coordinator only: one explicitly pinned postprocessing of a known completed
  native result with no previously applied actions. Never a model retry; original
  completion and result snapshot remain preserved.
- TeamWorkComplete: team_id, work_id, result:str, success:bool=True,
  idempotency_key. Only manual/external assignee; evidence is assignee_report.

Roles: coordinator, worker, reviewer, observer. Exactly one active coordinator.
Owner is immutable and separately retains control. Only owner/current coordinator
can set roles. Worker/reviewer/coordinator may send and delegate to any active
non-observer member. Observers only read. Owner/coordinator cannot enable an
identity outside config.team.workers. Removing the current coordinator requires
selecting a different coordinator first. Setting role=coordinator atomically
demotes previous coordinator to worker. Role changes require revision CAS.
Capabilities: team.manage for create; team.read for read; team.write for all
other member writes, with role/owner authorization enforced additionally.

Public synchronous methods:

- create(principal, TeamCreate)->team dict
- list(principal)->{'teams':[...]} ; get(principal,team_id)->team incl members/revision
- context(principal,team_id)->bounded recent team/work/message context (32 KiB)
- set_role(principal, TeamRoleSet)->team
- send(principal, TeamMessageSend)->message dict
- messages(principal,team_id,after=0,limit=50)->{messages,next_cursor}
- ack(principal,team_id,message_id)->message (actual recipient only)
- delegate(principal,TeamWorkCreate)->work dict
- work_get(principal,team_id,work_id)->work dict
- work_list(principal,team_id,after=0,limit=50)->{work,next_cursor}
- work_claim(principal,TeamWorkClaim)->work; work_complete(principal,TeamWorkComplete)->work
- work_reprocess(principal,TeamWorkReprocess)->work
- events(principal,team_id,after=0,limit=50)->{events,next_cursor}

Shared work fields: id, team_id, assigned_by, assignee, title, body, parent_id,
root_id, depth, state, core_task_id, result, evidence, error, created, started,
finished. Manual work starts queued_manual; automatic work starts queued.
Public views contain ONLY intentional team data and sanitized linked result;
do not expose private TaskRequest.args or unrelated tasks. Membership is checked
on every access, including results. Recipient receipt timestamps are separate
from model execution. Queues/results/messages are bounded in UTF-8 bytes.

Runner-only methods (not public MCP):

- pending(limit=16)->list[work dict], queued with core_task_id IS NULL only
- claim(work_id)->work|None; recheck current author/assignee role, persist
  dispatching and deterministic core_task_id BEFORE any external submission
- inflight(limit=32)->list[work], all known core IDs not terminal
- seal_request(work_id,TaskRequest): persist exact request hash before submission.
- finish(work_id,result,evidence): finish processing_result after actions.
- bind_task(work_id,core_task:dict)->work; validate ID/owner/agent against roster,
  copy only state/native evidence/result, never raw args. Used also for refresh.
- fail(work_id,state,error_code,evidence:dict)->work, sanitized error only
- authorize_execution(core_task:dict)->None: for linked team work check current
  active member/role/roster/assignee and sealed request hash. Principals marked
  team_only_execution cannot use unlinked agent.execute; ordinary existing
  principals retain private task execution.

No automatic replay after uncertain outcome. On restart, known core tasks are
only observed; a previously claimed work whose core ID does not exist becomes
unknown, never resubmitted. `queued` unclaimed work is safe to claim once.
Team action delegation ancestry uses actual parent work; limits max_hops,
max_work_per_root and pending count are transactional and cannot be bypassed by
renaming IDs. Team audit stores hashes/IDs, not bodies, secrets or raw errors.

## Dispatcher (team_dispatcher implements)

`TeamDispatcher(bridge)` at bridge.team_dispatcher, async start/stop.
Starts only enabled; own bounded workers waiting on teams.wake (no idle busy loop).
Submit agent.execute via MCPClientPool peer(config,work.assignee), deterministic
core ID and idempotency key, fixed roster agent/cwd/timeout and generated prompt.
No direct adapter or shell execution. TaskManager owns all actual process work.
Observe existing tasks after restart, without a new submission. On stop, let
submitted work finish within its finite timeout; do not kill unrelated sessions.

Generated prompt includes bounded team roster/roles, current shared work/results,
recipient metadata and input. The adapter can return plain text as its result,
or exactly one JSON object (no code fences):

`{"kirabridge_team":"1","result":"text","actions":[{"type":"message","recipient":"grok","body":"question","kind":"question"},{"type":"task","assignee":"grok","title":"title","body":"request"}]}`

At most max_actions_per_turn (hard max4). Strict known fields, no shell/sender/role
fields. Execute actions as the authenticated receiving principal through the
same public team MCP tools. Message actions use dispatch/inbox only (no implicit
model echo). New work gets parent_id from the REAL current work, never model.
Deterministic per-work action keys make post-result recovery idempotent.
Action parsing failure is recorded visibly, never interpreted as arbitrary code.
Task-producing actions inherit ancestry limits; result/answer messages never
spawn models. No automatic infinite conversation or role-changing model action.

## MCP / UI (root + team_console)

MCP tools: team_create(request), team_list(), team_get(team_id),
team_set_role(request), team_message_send(request), team_messages(team_id,after,limit),
team_message_ack(team_id,message_id), team_work_create(request),
team_work_get(team_id,work_id), team_work_list(team_id,after,limit,compact),
team_context(team_id), team_work_claim(request), team_work_progress(request),
team_work_complete(request),
team_work_reprocess(request), team_events(team_id,after,limit).
Principal always comes from existing authenticated MCP context.

TeamConsole(bridge,authenticate) module supplies .routes to extend existing
approval_console.py Starlette app. Existing authenticate(Request) returns local
principal? Inspect actual function: use existing local browser authorization and
fixed 'local' identity, never request JSON identity. Existing Host/Origin guards
stay effective. UI /team with no arbitrary HTML injection or cross-site writes.
Display actual errors/offline/manual/unknown status, not installed=working.
Root links /team from current approvals page and integrates optional CLI team commands.

## Response compatibility and receipt semantics

Strict whole-response JSON remains the default. A worker can explicitly opt into
`work_reply_header`: exactly `Here is the work reply:` at the beginning, followed
by a newline and a single strict versioned JSON object. Arbitrary prefixes,
Markdown fences, duplicate keys and trailing prose never trigger actions.
`evidence.core_result_sha256` pins the exact native UTF-8 text.

Bounded generated context prioritizes the recipient's oldest pending messages and
recent shared results. Only included recipient messages receive authenticated
acknowledgments; an acknowledgment proves receipt of context (which can be
truncated), not complete semantic reading or successful execution.


## Codex thread evidence

`team_coordinator_status(team_id)` and its alias `coordinator_status` include
[`codex_threads`](contracts/codex-threads.v1.schema.json) and
`codex_threads_truncated` only for the team owner and current coordinator.
Read access is sufficient. The list keeps the latest observation per
principal, source, CLI identity, provider session, thread and generation.
It returns up to 20 rows ordered by observation time, then work sequence,
newest first. The flag indicates further distinct rows.

| Field | Evidence |
| --- | --- |
| `principal`, `work_id` | Team member and work that supplied the observation |
| `source` | Stored dispatch route, either `cli` for managed or visible Codex, `native` for the native root, or `unknown` |
| `cli_session_id` | Bridge identity such as `codex#2` recorded for the same work and generation |
| `provider_session_id` | Provider session recorded in the team's observation |
| `thread_id` | Codex CLI records its thread as the provider session. Native sessions need a separate explicit thread ID. Conflicting IDs leave this field empty. |
| `generation` | Team session generation at claim time, including zero |
| `observed_at` | Stored observation time in Unix seconds |
| `live_state` | Always `unknown`. This read neither probes nor resumes a thread. |

Missing identifiers, generation and time are `null`. A historical observation
does not authorize input or a handoff. Only `candidates` lists eligible targets.

### Session observation rollback

`team_session_observations` keeps its eight columns in their original order
(`work_id`, `team_id`, `principal`, `session_id`, `agent`, `model`, `model_source`,
`observed_at`). The releases at `ac9f33c8` and `13b6c58a` insert by position.
`team_codex_threads` stores an optional row per observation, keyed by `work_id`,
with a non-null `thread_id`. An observation rejected for a different provider
session leaves that row unchanged.

For databases opened by the preview at `e5137817`, the corrected version
copies non-null thread IDs and removes the extra column in one transaction
before rollback. The original eight-column schema needs no column migration.
The MCP response schema stays unchanged.

## Worker progress

`team_work_progress` accepts this MCP argument shape.

```json
{
  "request": {
    "team_id": "project",
    "work_id": "tw-example",
    "summary": "Waiting for review",
    "status": "blocked",
    "idempotency_key": "tw-example-step-1"
  }
}
```

The authenticated assignee needs active team membership and write access.
The gateway reads the Bridge session from the authenticated header. The
request cannot supply a session or generation. A manual CLI claim records
`worker_session` and `session_generation` in the receipt. The same binding
protects progress, success, failure and idempotent retries. An ended or
archived identity, changed recorded process generation, team session clear or
missing legacy binding denies further reports. Historical events remain
available. Manual accounts without a CLI profile or any issued CLI session
retain principal authentication and can complete directly.

Manual progress requires `accepted_manual`. Automatic progress requires a
running Core task, current lease and verified start for the exact thread.
The supported host-to-thread mapping is `visible_handoffs.codex_return` with
a matching native CLI or visible terminal binding at dispatch and report time.
A provider session ID or process start alone cannot authorize a CLI report.
Core execution and its own completion path remain independent.

Use one printable line
of up to 240 characters for `summary`. Keep credentials and logs out of the
shared report. The optional `status` defaults to `progress`. A temporary
`blocked` report leaves the execution state unchanged.

For targeted `accepted_manual` work, `team_work_get` optionally returns
`progress_evidence` with exactly five fields. The positive integer `seq`
identifies the latest work progress event. Its `status` is `progress` or
`blocked`. The `principal`, `worker_session` and integer `session_generation`
must still match the active target and the recorded receipt. A subsequent
team role change or coordinator rebinding invalidates that evidence.
Missing or invalid evidence omits the field without falling back to an
earlier event. The field conveys no summary, history or live activity.
The receipt and work state remain unchanged.

For addressed CLI work with a verified Codex return route, a claim records
receipt only. The first authenticated `progress` event maps to `started` on
the return channel. Subsequent `progress` events retain their status.
A blocker never consumes the first step. The worker request and compact
view still use `progress` or `blocked`. Each return attempt references the
source `work_id`, `event_seq` and a digest of the bound destination. Failed
or uncertain input is never replayed.

One writer serializes freshly reserved events in submission order, including
reports arriving during an earlier send. The in-memory key expires for input
after 30 seconds. Each attempt rechecks the route and both session generations.
The reported status belongs to its source event. A later report or completion
can already have superseded a blocker. Read `team_work_get` for current state.
No stored row can recreate a pending attempt.

While work is active, repeating a key with identical fields returns the same
event sequence. A different payload under that key raises `idempotency_conflict`.
Use a distinct key per update within each team and worker. The latest report
appears as `progress` with `seq`, `summary` and `status` in
`team_work_list(compact=true)`. After completion, earlier reports remain in
`team_events` as `team.work_progress`.
