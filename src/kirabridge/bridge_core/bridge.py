from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from kirabridge import API_VERSION, LOCAL_APPROVAL_URL, __version__
from kirabridge.agent_manager import AgentManager, codex_output_schema
from kirabridge.appcards import experience, personal
from kirabridge.appcards import queries as appcard_queries
from kirabridge.appcards.execute import AppCardRunInput
from kirabridge.application_tasks import (
    ETC_INPUTS,
    LogicControlInput,
    LogicProjectGenerateInput,
)
from kirabridge.bridge_core.config import Config
from kirabridge.bridge_core.models import (
    AgentInput,
    BridgeError,
    ClipboardRead,
    ClipboardWrite,
    ConnectionCheckInput,
    EmptyInput,
    HandoffAnswerInput,
    HandoffDecisionInput,
    HandoffInboxInput,
    HandoffIssueInput,
    HandoffReference,
    HandoffStartInput,
    ImageInput,
    LiveOverviewInput,
    MoveInput,
    ObservationReadInput,
    PathInput,
    ProcessInput,
    ReadInput,
    State,
    TaskRequest,
    TerminalInput,
    ThreadDeskDynamicInput,
    ThreadDeskKnowledgeInput,
    ThreadDeskManageInput,
    ThreadDeskReadInput,
    TollGateAdmissionInput,
    TollGateBudgetPolicyInput,
    TollGateWorkerBudgetInput,
    TollGateWorkerBudgetSetInput,
    WorkflowStopInput,
    WriteInput,
)
from kirabridge.browser.operation import BrowserCardInput
from kirabridge.clipboard_manager import ClipboardManager
from kirabridge.directory_ranges import DirectoryInput
from kirabridge.file_transfer.models import InventoryInput, PrepareInput, TransferInput
from kirabridge.filesystem_manager import FilesystemManager, PathScope
from kirabridge.image_manager import ImageManager
from kirabridge.keyboard_action_manager import ACTION_INPUTS, KeyboardActionManager
from kirabridge.keyboard_control import CONTROL_INPUTS, KeyboardControl
from kirabridge.keyboard_manager import KEYBOARD_INPUTS, KeyboardManager
from kirabridge.keyboard_profile_manager import PROFILE_INPUTS, KeyboardProfileManager
from kirabridge.keyboard_sequence import SEQUENCE_INPUTS, KeyboardSequence
from kirabridge.live_logs import LiveLogHub, LiveLogsInput
from kirabridge.message_manager import MessageManager
from kirabridge.message_manager.receiver import MessageReceiver
from kirabridge.midi_operations import MIDI_INPUTS, MidiOperations
from kirabridge.permissions import (
    direct_terminal_required,
    permission_overview,
    state_exclusions,
    visible_execution,
)
from kirabridge.platform_adapters.macos.control_models import (
    ApplicationTargetInput,
    FourAllPassSectionInput,
)
from kirabridge.platform_adapters.macos.status import PlatformStatusInput
from kirabridge.platform_adapters.macos.system_identity import installed_native_contract
from kirabridge.platform_adapters.macos.system_models import SYSTEM_INPUTS
from kirabridge.platform_adapters.macos.system_transport import SystemModules
from kirabridge.process_manager import ProcessManager
from kirabridge.process_output_store import OutputRangeInput, ProcessOutputStore
from kirabridge.queue_management.models import QueueControl
from kirabridge.security_manager import SecurityManager
from kirabridge.session_manager import (
    SessionCatalog,
    SessionClose,
    SessionFocus,
    SessionInput,
    SessionManager,
    SessionOpen,
    SessionRead,
)
from kirabridge.system_operations import SYSTEM_LEAVES, SYSTEM_READ_OPERATIONS
from kirabridge.system_reports import REPORT_TYPES, SystemReportInput
from kirabridge.task_manager.manager import TaskManager
from kirabridge.task_manager.store import Store
from kirabridge.terminal_manager import TerminalManager
from kirabridge.visible_terminal import VisibleTerminal, VisibleTerminalInput
from kirabridge.windows_apps import WINDOWS_APP_INPUTS, WindowsAppManager
from kirabridge.windows_console import WINDOWS_CONSOLE_INPUTS, WindowsConsoleManager
from kirabridge.windows_keyboard import WINDOWS_KEYBOARD_INPUTS, WindowsKeyboardManager
from kirabridge.windows_windows import WINDOWS_WINDOW_INPUTS, WindowsWindowManager

INPUTS = {
    **WINDOWS_KEYBOARD_INPUTS,
    **WINDOWS_WINDOW_INPUTS,
    **WINDOWS_APP_INPUTS,
    **WINDOWS_CONSOLE_INPUTS,
    **SYSTEM_INPUTS,
    **ETC_INPUTS,
    **MIDI_INPUTS,
    **KEYBOARD_INPUTS,
    **CONTROL_INPUTS,
    **SEQUENCE_INPUTS,
    **ACTION_INPUTS,
    **PROFILE_INPUTS,
    "process.output": OutputRangeInput,
    "logic.control": LogicControlInput,
    "appcard.run": AppCardRunInput,
    "appcard.feedback": experience.FeedbackInput,
    "appcard.personal": personal.PersonalInput,
    "browser.card": BrowserCardInput,
    **appcard_queries.INPUTS,
    "logic.project_generate": LogicProjectGenerateInput,
    "system.report": SystemReportInput,
    "platform.status": PlatformStatusInput,
    "queue.control": QueueControl,
    "files.prepare": PrepareInput,
    "files.transfer": TransferInput,
    "files.inventory": InventoryInput,
    "files.status": TransferInput,
    "files.pause": TransferInput,
    "files.abort": TransferInput,
    "connection.check": ConnectionCheckInput,
    "session.open": SessionOpen,
    "session.input": SessionInput,
    "session.catalog": SessionCatalog,
    "session.read": SessionRead,
    "session.focus": SessionFocus,
    "session.close": SessionClose,
    "terminal.execute": TerminalInput,
    "terminal.visible": VisibleTerminalInput,
    "file.read": ReadInput,
    "file.image": ImageInput,
    "file.list": DirectoryInput,
    "file.write": WriteInput,
    "file.mkdir": PathInput,
    "file.move": MoveInput,
    "file.delete": PathInput,
    "clipboard.read": ClipboardRead,
    "clipboard.write": ClipboardWrite,
    "clipboard.info": EmptyInput,
    "process.list": EmptyInput,
    "process.inspect": ProcessInput,
    "process.terminate": ProcessInput,
    "agent.execute": AgentInput,
    "handoff.issue": HandoffIssueInput,
    "handoff.start": HandoffStartInput,
    "handoff.answer": HandoffAnswerInput,
    "handoff.status": HandoffReference,
    "handoff.inbox": HandoffInboxInput,
    "handoff.reconcile": HandoffReference,
    "handoff.decide": HandoffDecisionInput,
    "threaddesk.dynamic": ThreadDeskDynamicInput,
    "threaddesk.read": ThreadDeskReadInput,
    "threaddesk.manage": ThreadDeskManageInput,
    "threaddesk.knowledge": ThreadDeskKnowledgeInput,
    "observations.read": ObservationReadInput,
    "overview.refresh": LiveOverviewInput,
    "workflow.stop": WorkflowStopInput,
    "agent.status": EmptyInput,
    "tollgate.admission.status": EmptyInput,
    "tollgate.admission.set_frozen": TollGateAdmissionInput,
    "tollgate.budget.status": EmptyInput,
    "tollgate.budget.set_policy": TollGateBudgetPolicyInput,
    "tollgate.worker_budget.status": TollGateWorkerBudgetInput,
    "fourallpass.vault.lock": ApplicationTargetInput,
    "fourallpass.section.open": FourAllPassSectionInput,
    "fourallpass.show": EmptyInput,
    "tollgate.worker_budget.set_limit": TollGateWorkerBudgetSetInput,
    "logs.live": LiveLogsInput,
    "policy.inspect": EmptyInput,
    "admin.execute": TerminalInput,
}


class Bridge:
    def __init__(
        self, config: Config, *, routing_guard=None, handoff_peer=None, vault_executor=None
    ):
        self.config = config
        from kirabridge.readiness import runtime_snapshot

        self.runtime = runtime_snapshot(config)
        self.store = Store(config.state_path / "bridge.sqlite3")
        from kirabridge.operations_service import config_snapshot

        config_snapshot(config)
        from kirabridge.diagnostics import AuditObserver, runtime_ref
        from kirabridge.readiness import task_preflight

        self.diagnostics = AuditObserver(config, "service", self.runtime, self.store)
        from kirabridge.threaddesk_manager import ThreadDeskManager

        self.threaddesk = ThreadDeskManager(
            config,
            self.diagnostics,
            lambda principal: AuditObserver(config, principal, self.runtime, self.store),
        )
        self.threaddesk.store = self.store
        from kirabridge.handoff_manager import HandoffManager

        self.handoffs = HandoffManager(self, peer=handoff_peer)
        self.security = SecurityManager(config, self.store)
        self.logic_lock = asyncio.Lock()
        from kirabridge.file_transfer.authorization import TransferAuthorization
        from kirabridge.file_transfer.repository import TransferRepository
        from kirabridge.file_transfer.service import FileTransferService
        from kirabridge.file_transfer.sources import SourceRegistry
        from kirabridge.file_transfer.threaddesk import ThreadDeskFileReceiver
        from kirabridge.output_history import OutputHistory

        self.file_sources = SourceRegistry()
        self.file_authorization = TransferAuthorization(
            config.file_transfer, self.security.principal
        )
        self.file_repository = TransferRepository(
            self.store.db, self.store.transaction, self.store.audit
        )
        self.file_transfers = FileTransferService(
            config.state_path / "file-transfer-snapshots",
            config.file_transfer,
            self.file_sources,
            self.file_authorization,
            self.file_repository,
            ThreadDeskFileReceiver(self.threaddesk),
        )
        self.outputs = OutputHistory(config.output_history, self.store)
        self.store.result_codec = self.outputs
        self.process_outputs = ProcessOutputStore(config.state_path / "process-output", self.store)
        self.live_logs = LiveLogHub(config.live_logs)
        self.terminal = TerminalManager(
            config.terminal, output_store=self.process_outputs, live_logs=self.live_logs
        )
        self.filesystem = FilesystemManager()
        self.images = ImageManager()
        self.clipboard = ClipboardManager()
        self.midi = MidiOperations(state_dir=config.state_path / "midi")
        self.processes = ProcessManager(self.terminal)
        if config.team.routing is not None:
            from kirabridge.capability_routing.native import native_routed_manager

            self.agents = native_routed_manager(self, routing_guard)
        else:
            self.agents = AgentManager(config, self.terminal)
        from kirabridge.agent_manager.openrouter import bridge_scoped_credentials

        self.agents.adapters["openrouter_api"].scoped_credentials = bridge_scoped_credentials(
            config, self.store, self.security
        )
        from kirabridge.configured_workflow import configured_workflow_control

        self.workflow_control = configured_workflow_control(self)
        self.tasks = TaskManager(
            config,
            self.store,
            self.security,
            self.execute,
            preflight=lambda task: task_preflight(self, task),
            runtime=runtime_ref(self.runtime),
        )
        from kirabridge.session_ports import SessionPorts
        from kirabridge.terminal_queries import TerminalQueries

        self.sessions = SessionManager(
            SessionPorts(
                authorization=self.security,
                input_release=self.tasks.input_policy,
                audit=self.outputs,
                environment=self.terminal.environment,
                agent_registry=lambda: (config.agents, config.visible_handoffs.bindings),
                clipboard_lock=self.clipboard.lock,
                visible_required=lambda name: direct_terminal_required(config, name),
                readiness=lambda principal, result: self.visible_handoffs.observe_readiness(
                    principal, result
                ),
                readiness_read=lambda principal, selected, read, assess: (
                    self.visible_handoffs.read_ready_observation(principal, selected, read, assess)
                ),
                agent_started=lambda principal, target, selected: (
                    self.visible_handoffs.started_binding(principal, target, selected)
                ),
            )
        )
        if sys.platform == "darwin":
            from kirabridge.platform_adapters.macos.zle_readiness import ZLEReadiness

            self.sessions.zle_readiness = ZLEReadiness(self.sessions.terminal_app)
            self.sessions.terminal_app.zle_readiness = self.sessions.zle_readiness
        self.visible_terminal = VisibleTerminal(
            config, self.security, self.sessions, self.terminal.environment
        )
        self.terminal_queries = TerminalQueries(
            self.security, self.sessions, self.store, config.read_concurrency
        )
        from kirabridge.completion_manager import CompletionManager

        self.store.completion_notices_enabled = config.hooks.completion_notices
        self.completions = CompletionManager(self.store, self.security)
        self.messages = MessageManager(config, self.store, self.security)
        from kirabridge.visible_handoff import VisibleHandoffs

        self.visible_handoffs = VisibleHandoffs(
            config, self.store, self.security, self.sessions, self.messages
        )
        from kirabridge.platform_adapters.macos import MacOSProvider

        self.system_modules = SystemModules(
            authorize=self.security.authorize, **installed_native_contract(Path(__file__))
        )
        from kirabridge.desktop_input import DesktopInput

        self.desktop_input = DesktopInput(
            self.sessions.lock, timeout=self.system_modules.transport.timeout
        )
        self.windows_keyboard = WindowsKeyboardManager(self.security.authorize, self.desktop_input)
        self.windows_windows = WindowsWindowManager(self.security.authorize, self.desktop_input)
        self.windows_apps = WindowsAppManager(self.security.authorize, self.desktop_input)
        self.windows_console = WindowsConsoleManager(
            self.security.authorize, self.desktop_input, config.state_path
        )
        self.keyboard_profiles = KeyboardProfileManager(
            config.state_path, self.security.authorize, self.desktop_input
        )
        self.keyboard = KeyboardManager(
            transport=self.system_modules.transport,
            desktop_input=self.desktop_input,
            authorize=self.security.authorize,
        )
        self.keyboard_control = KeyboardControl(self.keyboard)
        self.keyboard_sequence = KeyboardSequence(self.keyboard_control)
        self.keyboard_actions = KeyboardActionManager(
            keyboard=self.keyboard,
            profiles=self.keyboard_profiles,
            desktop_input=self.desktop_input,
            authorize=self.security.authorize,
        )
        self.sessions.terminal_app.system_transport = self.system_modules.transport
        provider_type, provider_options = MacOSProvider, {}
        if sys.platform.startswith("linux"):
            from kirabridge.platform_adapters.linux.provider import LinuxProvider

            provider_type = LinuxProvider
            provider_options["owned_terminal"] = self.sessions.linux
        self.macos = provider_type(
            terminal_app=self.sessions.terminal_app,
            clipboard=self.clipboard,
            files=self.filesystem,
            processes=self.processes,
            system_modules=self.system_modules,
            system_reports=self.terminal,
            **provider_options,
        )
        from kirabridge.native_queries import NativeQueries

        self.native_queries = NativeQueries(
            self.security, self.macos, self.system_modules, config.read_concurrency
        )
        self.sessions.terminal_app.platform_guard = lambda: self.macos.require("terminal.native")
        self.agents.visible_handoffs = self.visible_handoffs

        next_prune = 0.0
        # Let the first explicit inventory/doctor request probe immediately;
        # the periodic observer begins after one interval.
        next_cli_version_probe = time.monotonic() + 30.0
        next_cli_version_force = time.monotonic() + self.config.cli_version_probe_seconds
        self._cli_version_probe_task = None
        self.cli_probe_cache: dict = {}
        cli_stable: dict[str, frozenset] = {}
        cli_pending: dict[str, frozenset] = {}

        async def refresh_cli_versions(force=False):
            from kirabridge.agent_manager.cli_versions import inventory as cli_inventory
            from kirabridge.discovery import _record_cli_versions

            try:
                rows = await cli_inventory(
                    self.config.agents,
                    list(self.config.agents),
                    set(),
                    cache=self.cli_probe_cache,
                    force=force,
                    sequential=True,
                )
                # Debounce: a changed installation set is recorded only after two equal
                # observations in a row; the first observation of a CLI is the baseline.
                seen: dict[str, set] = {}
                for row in rows:
                    if row.get("version"):
                        seen.setdefault(row["cli"], set()).add((row["executable"], row["version"]))
                confirmed = set()
                for cli, identity in seen.items():
                    identity = frozenset(identity)
                    if cli not in cli_stable:
                        cli_stable[cli] = identity
                        confirmed.add(cli)
                    elif identity == cli_stable[cli]:
                        cli_pending.pop(cli, None)
                    elif cli_pending.get(cli) == identity:
                        cli_stable[cli] = identity
                        cli_pending.pop(cli, None)
                        confirmed.add(cli)
                    else:
                        cli_pending[cli] = identity
                _record_cli_versions(self, [row for row in rows if row["cli"] in confirmed])
            except Exception:
                # A failed local version probe must not interrupt task/message maintenance.
                return

        def maintain():
            nonlocal next_prune, next_cli_version_probe, next_cli_version_force
            self.messages.voice_policy.expire()
            if time.monotonic() >= next_cli_version_probe:
                next_cli_version_probe = time.monotonic() + 30.0
                force = time.monotonic() >= next_cli_version_force
                if force:
                    next_cli_version_force = (
                        time.monotonic() + self.config.cli_version_probe_seconds
                    )
                if self._cli_version_probe_task is None or self._cli_version_probe_task.done():
                    self._cli_version_probe_task = asyncio.create_task(refresh_cli_versions(force))
            # Tidying runs often enough to stay current, not on every idle worker wake-up:
            # capture() still prunes before every write, so nothing is ever left expired.
            if time.monotonic() >= next_prune:
                next_prune = time.monotonic() + 30.0
                self.outputs.prune()
                self.diagnostics.maintain()

        self.tasks.maintenance = maintain
        from kirabridge.workplan_loop import WorkplanLoop

        self.workplan_loop = WorkplanLoop(self)
        from kirabridge import live_overview

        self.live_overview = live_overview.attach(self)
        if self.live_overview is not None:
            self.store.on_terminal_state = self.live_overview.observe
        self.message_receiver = MessageReceiver(self)
        from kirabridge.team_manager import TeamManager
        from kirabridge.team_manager.dispatcher import TeamDispatcher

        self.teams = TeamManager(self)
        self.messages.coordinator_resolver = self.teams.coordinator_roles.resolve_global
        self.agents.qwen_session_guard = self.teams.qwen_session_proof
        self.kiros_openrouter_authority = None
        if self.config.workflow_control.openrouter_workers:
            from kirabridge.agent_manager.kiros_openrouter import KirosOpenRouterAuthority

            if vault_executor is None:
                from kirabridge.agent_manager.vault_executor import VaultExecutor

                vault_executor = VaultExecutor(self.config)
            self.kiros_openrouter_authority = KirosOpenRouterAuthority(
                self, vault_executor=vault_executor
            )
            self.kiros_openrouter_authority.attach(self.agents.adapters["openrouter_api"])
        self.messages.voice_policy.teams = self.teams
        self.team_dispatcher = TeamDispatcher(self)
        from kirabridge.queue_management import QueueManager

        self.queues = QueueManager(
            self.store, self.security, self.tasks, self.messages, self.visible_handoffs, self.teams
        )

    def validate(self, request: TaskRequest) -> None:
        if request.operation in WINDOWS_KEYBOARD_INPUTS and self.windows_keyboard.host != "win32":
            raise BridgeError("unsupported_platform", "Windows keyboard requires Windows")
        if request.operation in WINDOWS_WINDOW_INPUTS and self.windows_windows.host != "win32":
            raise BridgeError("unsupported_platform", "Windows window tasks require Windows")
        if request.operation in WINDOWS_APP_INPUTS and self.windows_apps.host != "win32":
            raise BridgeError("unsupported_platform", "Windows application tasks require Windows")
        if request.operation in WINDOWS_CONSOLE_INPUTS and self.windows_console.host != "win32":
            raise BridgeError("unsupported_platform", "A visible Windows console requires Windows")
        model = INPUTS.get(request.operation)
        if not model:
            raise BridgeError("unknown_operation", "Operation is not supported")
        try:
            model.model_validate(request.arguments)
        except ValidationError as exc:
            detail = "Arguments do not match the operation schema"
            if request.operation == "session.input":
                error = exc.errors(include_input=False, include_url=False)[0]
                location = error["loc"]
                if location:
                    field = location[0] if location[0] in model.model_fields else "unknown field"
                    detail = f"Invalid session.input argument ({field}, {error['type']})"
                elif not request.arguments.get("key") and not request.arguments.get("text"):
                    detail = (
                        "For Return without text use session_enter with the observed "
                        "cursor and agent PID"
                    )
                else:
                    # Only fixed messages from SessionInput's mode validator. Never echo input.
                    detail = error["msg"].removeprefix("Value error, ")
            raise BridgeError("invalid_arguments", detail) from None

    def submit(
        self,
        principal: str,
        request: TaskRequest,
        approval: str = "",
        *,
        completion_target: str | None = None,
        credential_session: str | None = None,
    ) -> dict:
        try:
            self.validate(request)
            return self.tasks.enqueue(
                principal,
                request,
                approval,
                completion_target=completion_target,
                credential_session=credential_session,
            )
        except BridgeError as exc:
            self.rejection(principal, request, exc)
            raise

    def prepare(
        self,
        principal: str,
        request: TaskRequest,
        *,
        completion_target: str | None = None,
        credential_session: str | None = None,
    ) -> dict:
        try:
            self.validate(request)
            return self.tasks.enqueue(
                principal,
                request,
                "",
                pending=True,
                completion_target=completion_target,
                credential_session=credential_session,
            )
        except BridgeError as exc:
            self.rejection(principal, request, exc)
            raise

    def rejection(self, principal, request, exc):
        from kirabridge.diagnostics import AuditObserver, rejection_report, task_report

        try:
            self.security.principal(principal, "task.read")
            self.store.get(request.task_id, principal)
            report = task_report(self, principal, request.task_id)
            report["submission_error_code"] = exc.code
        except Exception:
            report = rejection_report(self.runtime, request.operation, exc.code, request.task_id)
        exc.diagnostic = report
        if principal in self.config.principals:
            AuditObserver(self.config, principal, self.runtime, self.store)(
                "request.rejected",
                {"operation": report["operation"], "error_code": exc.code},
                task_id=request.task_id,
            )

    def health(self, principal: str, *, include_diagnostics: bool = True) -> dict:
        """Report authenticated liveness, optionally with synchronous storage diagnostics.

        Direct callers retain the detailed report. Routine MCP polling opts out of
        storage reads; an alive dispatcher alone does not prove task admission.
        """
        policy = self.security.principal(principal, "bridge.health")
        from kirabridge.discovery import snapshot
        from kirabridge.permissions import permission_summary
        from kirabridge.terminal_access import terminal_access
        from kirabridge.workplan_loop import availability as workplan_availability

        overview = permission_overview(policy)
        automatic = overview["approval_mode"] == "automatic"
        result = {
            "name": "KiraBridge",
            "discovery": snapshot(self, principal),
            "version": __version__,
            "api_version": API_VERSION,
            "dispatcher_active": bool(self.tasks.workers)
            and all(not worker.done() for worker in self.tasks.workers),
            "chatgpt_integration": "unverified",
            "task_submission": {
                "events_subscription_required": False,
                "preferred_tools": ["action_request", "action_submit"],
                "result_tools": ["task_get", "task_events", "read_query"],
                "legacy_connector_schema": "If a cached task_* connector requires "
                "completion_subscription, the root value empty string is accepted "
                "as no subscription; use fresh action_* schemas after metadata refresh.",
            },
            "completion_channel": {
                "receive_tool": "completion_receive",
                "ack_tool": "completion_ack",
                "default_target": "default",
                "mode": "durable_inbox_with_waiting_consumer",
                "unsolicited_chatgpt_wakeup": "unavailable_on_current_transport",
            },
            **({"local_approval_url": LOCAL_APPROVAL_URL} if not automatic else {}),
            **overview,
            "permission_detail": permission_summary(self.config, principal),
            "approval_required": not automatic,
            "approval_required_scope": (
                "default execution; inspect each operation permission_decision"
            ),
            "effective_approval_mode": "automatic" if automatic else "per_operation",
            "session_input_policy": self.config.session_input_policy.model_dump(),
            "terminal_access": terminal_access(self.config, principal),
            "automatic_operations": policy.automatic_operations,
            "voice_messaging": self.config.voice_messaging.model_dump(),
            "visible_handoffs": self.config.visible_handoffs.model_dump(),
            **self.messages.voice_channel.profile(principal),
            "health_scope": "liveness and authentication; use bridge_readiness for prerequisites",
            "runtime": self.runtime,
            "operations": {
                "protocol": 1,
                "status": "not_probed",
                "maintenance": None,
                "accepting_new_work": None,
            },
            "desktop_last_observation": self.sessions.desktop.last,
            "output_history": {"status": "not_probed"},
            "diagnostics_storage": {"recording": "not_probed"},
            "message_peers": policy.message_peers,
            "message_receiver_active": bool(
                self.message_receiver.worker and not self.message_receiver.worker.done()
            ),
            "health_detail": {
                "included": include_diagnostics,
                "request": "bridge_health(include_diagnostics=true)",
                "readiness": "not_checked",
            },
            "message_receiver_scope": "bridge_dispatcher_for_configured_receivers",
            "workplan_loop": {
                **workplan_availability(self.config),
                "qwen": (
                    "unsupported"
                    if sys.platform != "darwin"
                    else "disabled"
                    if self.config.workplan_loop.qwen is None
                    else "enabled"
                    if self.workplan_loop.qwen_hooks.enabled
                    else "configured"
                ),
                "claude": (
                    "unsupported"
                    if sys.platform != "darwin"
                    else "disabled"
                    if self.config.workplan_loop.claude is None
                    else "enabled"
                    if self.workplan_loop.claude_hooks.enabled
                    else "configured"
                ),
                "grok": (
                    "unsupported"
                    if sys.platform != "darwin"
                    else "disabled"
                    if self.config.workplan_loop.grok is None
                    else "enabled"
                    if self.workplan_loop.grok_hooks.enabled
                    else "configured"
                ),
                "opencode": (
                    "unsupported"
                    if sys.platform != "darwin"
                    else "disabled"
                    if self.config.workplan_loop.opencode is None
                    else "enabled"
                    if self.workplan_loop.opencode.enabled
                    else "configured"
                ),
            },
        }
        if include_diagnostics:
            maintenance = self.store.maintenance_state()
            result.update(
                operations={
                    "protocol": 1,
                    "maintenance": maintenance,
                    "accepting_new_work": maintenance is None,
                },
                output_history=self.outputs.status(),
                diagnostics_storage=self.diagnostics.status(),
            )
        if sys.platform.startswith("linux"):
            from kirabridge.platform_adapters import LinuxAdapter

            result["server"] = LinuxAdapter().server_facts()
        return result

    def task(self, principal: str, task_id: str) -> dict:
        self.security.principal(principal, "task.read")
        task = self.store.get(task_id, principal)
        for key in ("lease_owner", "lease_until", "idem"):
            task.pop(key, None)
        if task["state"] in {State.FAILED, State.UNKNOWN, State.BLOCKED}:
            from kirabridge.diagnostics import task_report

            task["diagnostic"] = task_report(self, principal, task_id)
        if (
            task["operation"] == "session.input"
            and task["args"].get("text")
            and task["args"].get("expected_agent_pid")
        ):
            from kirabridge.prompt_receipt import prompt_receipt

            task["prompt_delivery"] = prompt_receipt(task)
        return {"api_version": API_VERSION, **task}

    def events(self, principal: str, task_id: str, after: int = 0) -> dict:
        import json

        self.security.principal(principal, "task.read")
        if (
            self.store.db.execute(
                "SELECT 1 FROM tasks WHERE id=? AND principal=?", (task_id, principal)
            ).fetchone()
            is None
        ):
            raise BridgeError("not_found", "Task not found")
        rows = self.store.db.execute(
            "SELECT seq,at,state,evidence FROM events WHERE task_id=? AND seq>? "
            "ORDER BY seq LIMIT 1000",
            (task_id, after),
        )
        return {"events": [{**dict(row), "evidence": json.loads(row["evidence"])} for row in rows]}

    def list_tasks(
        self, principal: str, after: int = 0, limit: int = 100, state: str | None = None
    ) -> dict:
        self.security.principal(principal, "task.read")
        if not 0 <= after or not 1 <= limit <= 1000:
            raise BridgeError("invalid_cursor", "Use a nonnegative cursor and limit from 1 to 1000")
        if state is not None and state not in {value.value for value in State}:
            raise BridgeError("invalid_state", "Unknown task state filter")
        rows = self.store.db.execute(
            "SELECT rowid AS cursor,id,operation,agent,parent_id,state,created,updated,finished "
            "FROM tasks WHERE principal=? AND rowid>? AND (? IS NULL OR state=?) "
            "ORDER BY rowid LIMIT ?",
            (principal, after, state, state, limit),
        ).fetchall()
        return {
            "tasks": [dict(row) for row in rows],
            "next_cursor": rows[-1]["cursor"] if rows else after,
        }

    async def execute(self, task: dict, running, progress) -> dict[str, Any]:
        operation = self.platform_operation(task["operation"], task["args"], task["principal"])
        if not self.live_logs.tracks(task["operation"]):
            if operation is not None:
                return await self.macos.execute(
                    operation,
                    lambda: self._execute_operation(task, running, progress),
                    revalidate=lambda: self.security.authorize(
                        task["principal"], task["operation"], text=task["args"].get("text")
                    ),
                )
            return await self._execute_operation(task, running, progress)
        arguments = task["args"] if isinstance(task["args"], dict) else {}
        self.live_logs.open(
            task["id"],
            task["principal"],
            operation=task["operation"],
            agent=arguments.get("agent") if isinstance(arguments.get("agent"), str) else None,
            transport=operation,
            cwd=arguments.get("cwd") if isinstance(arguments.get("cwd"), str) else None,
        )

        async def running_observed(evidence):
            self.live_logs.feed(task["id"], task["principal"], evidence)
            await running(evidence)

        async def progress_observed(evidence):
            self.live_logs.feed(task["id"], task["principal"], evidence)
            await progress(evidence)

        try:
            if operation is not None:
                result = await self.macos.execute(
                    operation,
                    lambda: self._execute_operation(task, running_observed, progress_observed),
                    revalidate=lambda: self.security.authorize(
                        task["principal"], task["operation"], text=task["args"].get("text")
                    ),
                )
            else:
                result = await self._execute_operation(task, running_observed, progress_observed)
        except BaseException as exc:
            self.live_logs.close(task["id"], error=getattr(exc, "code", type(exc).__name__))
            raise
        self.live_logs.close(
            task["id"],
            exit_code=result.get("exit_code") if isinstance(result, dict) else None,
        )
        return result

    def platform_operation(self, operation, arguments=None, principal=None):
        """Select the existing native provider without changing tmux/portable routes."""
        if self.macos.host_platform != "darwin":
            return None
        if operation in {"session.catalog", "platform.status", "clipboard.info"}:
            return None  # The terminal catalogue can contain tmux as well.
        if operation in {"terminal.execute", "admin.execute"}:
            if visible_execution(
                self.config,
                principal,
                operation,
                background=bool((arguments or {}).get("background", False)),
            ) or (
                operation == "admin.execute" and direct_terminal_required(self.config, principal)
            ):
                return "terminal.visible"
            return None
        if operation.startswith("session.") and operation != "session.open":
            if not str((arguments or {}).get("pane_id", "")).startswith("terminal:"):
                return None
        return operation if operation in self.macos.descriptors else None

    async def platform_status(self, principal, *, check_helpers=False):
        from kirabridge.permissions import decision

        self.security.authorize(principal, "platform.status")
        if self.windows_keyboard.host == "win32" or self.windows_windows.host == "win32":
            return {
                "schema_version": 1,
                "provider_id": "windows.sendinput.v1",
                "platform": "win32",
                "operations": [
                    row
                    for row in self.windows_keyboard.catalog(
                        lambda op: decision(self.config, principal, op)
                    )
                    + self.windows_windows.catalog(lambda op: decision(self.config, principal, op))
                    + self.windows_apps.catalog(lambda op: decision(self.config, principal, op))
                    + self.windows_console.catalog(lambda op: decision(self.config, principal, op))
                    if row["available"] and row["policy"]["authorized"]
                ],
                "interactive_desktop_observed": False,
                "scope": "Windows desktop preview metadata; inspect exact targets before effects",
                "unsupported_features": [
                    "macOS system keys and profiles",
                    "public file-root tools",
                    "managed process execution",
                    "agent terminal automation",
                    "Terminal.app session transport",
                    "keyboard.text staged 1 MiB mac helper",
                ],
            }
        if self.macos.host_platform != "darwin":
            from kirabridge.platform_adapters import LinuxAdapter

            facts = LinuxAdapter().server_facts()
            return {
                "schema_version": 1,
                "provider_id": "linux.server.systemd-user",
                "platform": self.macos.host_platform,
                "server": facts,
                "operations": [],
                "interactive_desktop_observed": False,
                "gui_parity": False,
                "scope": "Linux server MCP, authentication and health; no desktop session",
                "unsupported_features": [
                    "macOS GUI and Terminal.app",
                    "native keyboard and system keys",
                    "desktop session control",
                    "full clipboard and GUI parity",
                ],
            }
        # Explicit no-prompt checks run only for status, never tools/list.
        await asyncio.to_thread(self.macos.permission_probe.refresh_core)
        result = {
            **self.macos.snapshot(),
            "operations": [
                row
                for row in self.macos.operation_catalog(
                    lambda op: decision(self.config, principal, op)
                )
                if row["operation"] in INPUTS and row["policy"]["authorized"]
            ],
            "scope": "technical availability and OS observations; no execution grant",
        }
        if check_helpers:
            from kirabridge.platform_adapters.macos.helper_permissions import (
                inspect_helper_permissions,
            )

            # A transient diagnostic process cannot authorize another worker.
            # Keep its identity out of PermissionProbe and discovery revisions.
            result["helper_diagnostics"] = await inspect_helper_permissions()
        return result

    async def _execute_operation(self, task: dict, running, progress) -> dict[str, Any]:
        operation, arguments, principal = task["operation"], task["args"], task["principal"]
        args = INPUTS[operation].model_validate(arguments)
        self.security.authorize(principal, operation, text=arguments.get("text"))
        policy = self.security.principal(principal, operation)
        roots = policy.roots + (
            policy.read_roots if operation in {"file.read", "file.image", "file.list"} else []
        )
        scope = PathScope(roots, excluded=state_exclusions(self.config, policy))
        if operation in appcard_queries.OPERATIONS:
            # A task may only complete from "running"; reads have to report it too.
            await running({"evidence_type": "app_card_read", "operation": operation})
            answer = await appcard_queries.run(operation, args, scope)
            return await experience.summaries(self.config, principal, answer)
        if operation == "appcard.feedback":
            await running({"evidence_type": "appcard_feedback", "mode": args.mode})
            return await asyncio.to_thread(experience.feedback, self.config, principal, args)
        if operation == "appcard.personal":
            await running({"evidence_type": "appcard_personal", "mode": args.mode})
            return await personal.run(self.config, principal, args)
        if operation in {"appcard.run", "browser.card"}:
            return await experience.run(self.config, task, args, scope, running, progress)
        if operation == "logic.control":
            from kirabridge.application_tasks import execute_logic_control

            return await execute_logic_control(self, task, args, running)
        if operation == "logic.project_generate":
            from kirabridge.application_tasks import execute_logic_project_generate

            return await execute_logic_project_generate(self, task, args, scope, running)
        if operation in ETC_INPUTS:
            from kirabridge.application_tasks import execute_etc_control

            return await execute_etc_control(self, task, operation, args, running)
        if operation in WINDOWS_KEYBOARD_INPUTS:
            return await self.windows_keyboard.execute(task, args, running, progress)
        if operation in WINDOWS_WINDOW_INPUTS:
            return await self.windows_windows.execute(task, args, running, progress)
        if operation in WINDOWS_APP_INPUTS:
            return await self.windows_apps.execute(task, args, running, progress)
        if operation in WINDOWS_CONSOLE_INPUTS:
            return await self.windows_console.execute(task, args, running, progress)
        if operation in {"tollgate.admission.status", "tollgate.admission.set_frozen"}:
            from kirabridge.agent_manager.tollgate_gate import admission_state

            requested = args.frozen if operation == "tollgate.admission.set_frozen" else None
            await running({"evidence_type": "tollgate_admission", "operation": operation})
            return await asyncio.to_thread(
                admission_state, self.config.workflow_control, frozen=requested
            )
        if operation == "tollgate.budget.status":
            from kirabridge.agent_manager.tollgate_gate import read_budget_status

            await running({"evidence_type": "tollgate_budget_query"})
            return await asyncio.to_thread(read_budget_status, self.config.workflow_control)
        if operation == "tollgate.budget.set_policy":
            from kirabridge.agent_manager.tollgate_gate import write_budget_policy

            await running({"evidence_type": "tollgate_budget_policy_update"})
            return await asyncio.to_thread(
                write_budget_policy, self.config.workflow_control, args.model_dump()
            )
        if operation in {"tollgate.worker_budget.status", "tollgate.worker_budget.set_limit"}:
            from kirabridge.agent_manager.tollgate_gate import worker_budget

            await running({"evidence_type": "tollgate_worker_budget", "operation": operation})
            return await asyncio.to_thread(worker_budget, self.config, **args.model_dump())
        if operation == "platform.status":
            await running({"evidence_type": "platform_status_query"})
            return await self.platform_status(principal, check_helpers=args.check_helpers)
        if operation == "midi.ports":
            await running({"evidence_type": "midi_ports_query"})
            return await asyncio.to_thread(self.midi.ports)
        if operation == "midi.send":
            return await self.midi.send(task, args, running)
        if operation in {
            "midi.router.status",
            "midi.mcu.status",
            "midi.key.status",
            "midi.automation.status",
        }:
            await running({"evidence_type": "midi_status_query", "operation": operation})
            return {
                "midi.router.status": self.midi.router_status,
                "midi.mcu.status": self.midi.mcu_status,
                "midi.key.status": self.midi.key_status,
                "midi.automation.status": self.midi.automation_status,
            }[operation]()
        if operation == "midi.router.enable":
            return await self.midi.router_enable(args, running)
        if operation == "midi.key.set":
            return await self.midi.key_set(args, running)
        if operation == "midi.key.remove":
            return await self.midi.key_remove(args, running)
        if operation == "midi.key.press":
            return await self.midi.key_press(args, running)
        if operation == "midi.automation.curve_set":
            return await self.midi.curve_set(args, running)
        if operation == "midi.automation.curve_remove":
            return await self.midi.curve_remove(args, running)
        if operation == "midi.automation.play":
            return await self.midi.automation_play(args, running)
        if operation == "midi.automation.stop":
            return await self.midi.automation_stop(running)
        if operation == "midi.router.set":
            return await self.midi.router_set(args, running)
        if operation == "midi.router.remove":
            return await self.midi.router_remove(args, running)
        if operation == "midi.router.rescan":
            return await self.midi.router_rescan(running)
        if operation == "midi.mcu.control":
            return await self.midi.mcu_control(args, running)
        if operation == "midi.mcu.act":
            return await self.midi.mcu_act(args, running)
        if operation == "system.report":
            self.macos.require(operation)
            roots = policy.terminal_roots or policy.roots
            if not roots:
                raise BridgeError("path_denied", "A permitted working directory is required")
            report = TerminalInput(
                argv=[
                    "/usr/sbin/system_profiler",
                    "-json",
                    "-detailLevel",
                    args.detail,
                    REPORT_TYPES[args.report],
                ],
                cwd=roots[0],
                timeout=args.timeout,
                max_output=args.max_output,
                background=True,
            )
            result = await self.terminal.execute(
                task["id"],
                principal,
                report,
                roots,
                ["/usr/sbin/system_profiler"],
                running,
                allow_any_executable=False,
            )
            return {
                **result,
                "report": args.report,
                "format": "json",
                "success": result["exit_code"] == 0
                and not result["timed_out"]
                and not result["terminated"],
                "full_output": {
                    "operation": "process.output",
                    "task_id": task["id"],
                    "streams": ["stdout", "stderr"],
                },
                "scope": (
                    "Fixed public system_profiler report; complete owned byte streams "
                    "remain separately pageable"
                ),
            }
        if operation in SEQUENCE_INPUTS:
            return await self.keyboard_sequence.execute(task, args, running, progress)
        if operation in CONTROL_INPUTS:
            return await self.keyboard_control.execute(task, args, running, progress)
        if operation in ACTION_INPUTS:
            return await self.keyboard_actions.execute(task, args, running, progress)
        if operation in PROFILE_INPUTS:
            return await self.keyboard_profiles.execute(task, args, running)
        if operation in KEYBOARD_INPUTS:
            return await self.keyboard.execute(task, args, running, progress)
        if operation == "fourallpass.show":
            from kirabridge.fourallpass_status import show_app

            return await show_app(self, principal, task["id"], scope, running)
        if operation in {"fourallpass.vault.lock", "fourallpass.section.open"}:
            from kirabridge.fourallpass_status import operate_vault

            return await operate_vault(self, principal, task["id"], operation, args, running)
        if operation in SYSTEM_LEAVES:
            if operation == "apps.launch":
                # Launching a bundle does not bypass the caller's filesystem roots.
                with scope.directory(args.app_path):
                    pass
            from kirabridge.desktop_input import DESKTOP_EFFECT_OPERATIONS

            async def execute_native(turn=None):
                await running(
                    {
                        "evidence_type": "native_system_operation",
                        "operation": operation,
                        "effect_attempted": operation not in SYSTEM_READ_OPERATIONS,
                        "automatic_retry": False,
                    }
                )
                if turn is not None:
                    turn.mark_attempted()
                return await self.system_modules.execute(
                    operation,
                    args.model_dump(exclude_none=True),
                    principal=principal,
                    task_id=task["id"],
                )

            if operation in DESKTOP_EFFECT_OPERATIONS:
                async with self.desktop_input.transaction() as turn:
                    return await execute_native(turn)
            return await execute_native()
        if operation == "process.output":
            self.store.get(args.task_id, principal)
            await running({"evidence_type": "owned_process_output_read"})
            return self.terminal.read_output(principal, **args.model_dump())
        if operation == "queue.control":
            # Rejections before any mutation remain definite failures, not unknown effects.
            result = await self.queues.control(
                principal, args, approved=True, control_task_id=task["id"]
            )
            await running({"phase": "queue_control_recorded", "history_preserved": True})
            return result
        if operation == "files.prepare":
            return await self.file_transfers.prepare(task, args, running)
        if operation == "files.transfer":
            return await self.file_transfers.transfer(task, args, running)
        if operation == "files.abort":
            return await self.file_transfers.abort(task, args, running)
        if operation == "files.pause":
            await running({"phase": "pause_requested", "transfer_id": args.transfer_id})
            return self.file_repository.pause(principal, args.transfer_id)
        if operation in {"files.inventory", "files.status"}:
            self.file_authorization.check(principal, "files.inspect")
            await running({"phase": "file_status_query"})
            if operation == "files.status":
                return self.file_repository.public(
                    self.file_repository.get(principal, args.transfer_id)
                )
            return {
                "transfers": [
                    self.file_repository.public(row)
                    for row in self.file_repository.list(principal, args.after, args.limit)
                ]
            }
        if operation == "connection.check":
            await running({"evidence_type": "connection_check_received"})
            return await self.check_connection(principal, args.device, args.mode)
        if operation == "session.catalog":
            await running({"evidence_type": "terminal_catalog_query"})
            return await self.terminal_queries.execute(
                principal, operation, arguments, task_id=task["id"]
            )
        if operation == "session.read":
            await running({"evidence_type": "terminal_read_query", "pane_id": args.pane_id})
            return await self.terminal_queries.execute(
                principal, operation, arguments, task_id=task["id"]
            )
        if operation in {"session.focus", "session.close"}:
            focus = operation == "session.focus"
            control = self.sessions.focus if focus else self.sessions.close_tab

            async def session_control_attempted():
                await running(
                    {
                        "evidence_type": "terminal_focus" if focus else "terminal_close",
                        "pane_id": args.pane_id,
                    }
                )

            return await control(
                principal,
                args.pane_id,
                args.expected_pid,
                before_transport=session_control_attempted,
                **({"confirm_tab_close": True} if not focus and args.confirm_tab_close else {}),
                **({"confirm_last_window": True} if not focus and args.confirm_last_window else {}),
                **(
                    {"worker": args.model_dump(exclude_none=True)}
                    if focus and args.agent_pid is not None
                    else {}
                ),
            )
        if visible_execution(
            self.config,
            principal,
            operation,
            background=bool(getattr(args, "background", False)),
        ):
            visible_args = VisibleTerminalInput.model_validate(arguments)
            return await self.visible_terminal.execute(
                task, visible_args, running, progress=progress
            )
        if operation == "terminal.execute":
            result = await self.terminal.execute(
                task["id"],
                principal,
                args,
                policy.terminal_roots or policy.roots,
                policy.executables,
                running,
                allow_any_executable=policy.allow_any_executable,
            )
            return {
                **result,
                "success": result["exit_code"] == 0
                and not result["timed_out"]
                and not result["terminated"],
                "evidence": {
                    "pid": result["pid"],
                    "exit_code": result["exit_code"],
                    "timed_out": result["timed_out"],
                    "terminated": result["terminated"],
                },
            }
        if operation == "session.input":
            if args.pane_id.startswith("kiros:"):
                from kirabridge import kiros_terminal

                def authorize_kiros_input(cli):
                    for capability in ("session.inspect", "session.input", "terminal.execute"):
                        self.sessions.authorization.principal(principal, capability)
                    policy = self.security.principal(principal, "agent.execute")
                    if cli not in policy.agents:
                        raise BridgeError("agent_denied", "KirOS terminal agent is not authorized")

                async def mark_kiros_input(cli):
                    authorize_kiros_input(cli)
                    released = self.sessions.input_release.dispatch(principal, args, task["id"])
                    if args.key is not None:
                        cursor = self.sessions.consume_kiros_read_cursor(
                            principal, args.pane_id, args.expected_pid, args.expected_cursor
                        )
                        released = released.model_copy(update={"expected_cursor": cursor})
                    await running(
                        {
                            "evidence_type": "session_input_dispatch",
                            "terminal_input_attempted": True,
                            "pane_id": args.pane_id,
                            "expected_pid": args.expected_pid,
                            "automatic_retry": False,
                        }
                    )
                    authorize_kiros_input(cli)
                    return released

                result = await kiros_terminal.send(args, mark_kiros_input, config=self.config)
                self.sessions.input_release.sent(principal, task["id"])
                return {**result, "pane_id": args.pane_id, "agent_confirmed": False}
            from kirabridge.platform_adapters.terminal_reader import read_scope

            async with read_scope(self.sessions.terminal_app, args.pane_id):
                if args.key is not None:
                    from kirabridge.session_return import execute

                    return await execute(self, task, args, running, progress)
                selected = await self.sessions.handoff_selected(
                    principal, args.pane_id, args.expected_pid
                )
                wrapper_identity = self.tasks.native.followups.get(task["id"])
                if (
                    wrapper_identity
                    and await self.sessions.terminal_app.process_identity(args.expected_pid)
                    != wrapper_identity
                ):
                    raise BridgeError("visible_target_changed", "Wrapper shell generation changed")
                target, selected_binding = self.sessions.explicit_agent_binding(selected)
                # A cursor also identifies an observed idle shell. Its exact
                # screen is checked at the shell transport boundary below.
                if args.expected_agent_pid is not None or (target and args.expected_cursor):
                    if (
                        not target
                        or not selected_binding
                        or selected_binding.pane_id != args.pane_id
                        or selected_binding.expected_pid != args.expected_pid
                        or (
                            args.expected_agent_pid is not None
                            and selected_binding.agent_pid != args.expected_agent_pid
                        )
                    ):
                        raise BridgeError("visible_target_changed", "Observed CLI identity changed")
                if target:
                    from kirabridge.session_input_router import execute

                    return await execute(
                        self, task, args, target, selected_binding, running, progress
                    )

            async def session_input_attempted():
                await running(
                    {
                        "evidence_type": "session_input_dispatch",
                        "terminal_input_attempted": True,
                        "pane_id": args.pane_id,
                        "expected_pid": args.expected_pid,
                        "automatic_retry": False,
                    }
                )

            return await self.sessions.send(
                principal, args, task_id=task["id"], before_transport=session_input_attempted
            )
        if operation == "session.open":
            from sqlite3 import Error as SQLiteError

            from kirabridge.session_identity import launch_agent, record_launch

            await running({"evidence_type": "session_open_dispatch"})
            issued_agent = launch_agent(self.store, task, self.config.data_dir)

            def remember_launch(agent, generation):
                if issued_agent == agent:
                    try:
                        record_launch(self.store, task["id"], generation)
                    except SQLiteError:
                        # Keep the independent native launch receipt authoritative.
                        pass

            async def session_window_created(receipt):
                await progress(
                    {
                        "evidence_type": "session_window_created",
                        "creation_receipt": receipt,
                        "automatic_retry": False,
                    }
                )

            return await self.sessions.open(
                principal,
                args,
                task_id=task["id"],
                on_created=session_window_created,
                **({"on_agent_observed": remember_launch} if issued_agent else {}),
            )
        if operation == "agent.execute":
            self.tasks.authorize_credential_session(task)
            work_id = self.teams.authorize_execution(task)
            # Only a sealed team assignment may select its configured dedicated worker.
            work = self.store.db.execute(
                "SELECT assignee FROM team_work WHERE core_task_id=?", (task["id"],)
            ).fetchone()
            worker = self.config.team.workers.get(work["assignee"]) if work else None
            managed = bool(worker and worker.execution_scope == "separate_managed_session")
            if args.mac_codex_session is not None:
                from kirabridge.completion_manager import codex_push_target

                if (
                    sys.platform != "darwin"
                    or work
                    or not self.config.visible_handoffs.enabled
                    or args.agent != "codex"
                    or args.agent not in policy.agents
                    or args.agent not in self.config.agents
                    or self.config.agents[args.agent].kind != "codex"
                    or not args.wait_for_reply
                    or not codex_push_target(self.store, task["id"])
                ):
                    raise BridgeError(
                        "invalid_codex_session", "Use a direct Mac Codex task with a push target"
                    )
            event_turn = None
            if (
                not work
                and sys.platform == "linux"
                and policy.linux_codex_event_state
                and args.agent == "codex"
                and args.wait_for_reply
                and "codex" not in self.config.visible_handoffs.bindings
                and "codex" in self.config.agents
                and self.config.agents["codex"].kind == "codex"
            ):
                from kirabridge.agent_manager.codex_events import (
                    CodexEventTurn,
                    require_subscription,
                )
                from kirabridge.completion_manager import codex_push_target

                if target := codex_push_target(self.store, task["id"]):
                    require_subscription(policy.linux_codex_event_state, task, target)
                    event_turn = CodexEventTurn(task["id"])
                    managed = True
            if worker and worker.execution_scope == "existing_native_codex_root":
                if worker.agent != "codex" or self.config.agents[worker.agent].kind != "codex":
                    raise BridgeError("native_codex_unsupported", "Native route is Codex only")
                from kirabridge.platform_adapters.codex_turn import NativeCodexTurns

                schema_path = codex_output_schema(self.config.agents[worker.agent], team_turn=True)
                try:
                    schema = json.loads(schema_path.read_text(encoding="utf-8"))
                    if not isinstance(schema, dict):
                        raise ValueError()
                except (ValueError, OSError) as exc:
                    raise BridgeError("agent_schema", "Codex output schema is invalid") from exc

                note = await self.agents.budget_note(worker.agent)
                await running({"evidence_type": "native_codex_turn_dispatch"})
                result = await NativeCodexTurns().execute(
                    self.config.visible_handoffs.native_codex,
                    str(uuid.uuid5(uuid.NAMESPACE_URL, "kirabridge-native-" + task["id"])),
                    args.prompt,
                    min(args.timeout, worker.timeout),
                    progress,
                    output_schema=schema,
                )
                return self.agents.with_budget_note(result, note, create=True)
            return await self.agents.execute(
                task,
                args,
                policy,
                running,
                progress,
                separate_managed=managed,
                team_turn=worker is not None,
                **({"work_id": work_id} if work_id else {}),
                **({"event_turn": event_turn} if event_turn else {}),
            )
        if operation.startswith("handoff."):
            return await self.handoffs.execute(task, args, policy, running, progress)
        if operation == "workflow.stop":
            await running({"evidence_type": "local_operation_entered", "operation": operation})
            if self.workflow_control is None:
                from kirabridge.workflow_control_adapter import owned_stop

                return await owned_stop(
                    self,
                    principal,
                    args.handoff_id,
                    args.revision,
                    args.stop_id,
                    task_id=task["id"],
                    barrier={
                        "status": "UNKNOWN",
                        "further_dispatch_blocked": False,
                        "abort_confirmed": False,
                    },
                    control_error="workflow_control_disabled",
                )
            return await self.workflow_control.stop(
                principal, args.handoff_id, args.revision, args.stop_id, task_id=task["id"]
            )
        if operation == "threaddesk.dynamic":
            from kirabridge.threaddesk_dynamic import execute as dynamic_execute

            return await dynamic_execute(self, task, args, running)
        if operation == "overview.refresh":
            from kirabridge import live_overview

            await running({"evidence_type": "local_operation_entered", "operation": operation})
            return await live_overview.refresh(self, principal, force=args.force)
        if operation.startswith("threaddesk."):
            return await self.threaddesk.execute(task, args, running)
        if operation == "observations.read":
            from kirabridge.observation_export import export_workflow_observations

            await running({"evidence_type": "local_operation_entered", "operation": operation})
            return await asyncio.to_thread(
                export_workflow_observations, self, principal, **args.model_dump()
            )

        if operation == "admin.execute":
            if direct_terminal_required(self.config, principal):
                return await self.visible_terminal.execute(
                    task,
                    VisibleTerminalInput.model_validate(arguments),
                    running,
                    progress=progress,
                    privileged=True,
                )
            from kirabridge.admin_manager import execute_admin

            return await execute_admin(self, task, args, policy, running)
        if operation in {"policy.inspect", "agent.status"}:
            from kirabridge.development_status import agent_status, permissions_snapshot

            await running({"evidence_type": "local_operation_entered", "operation": operation})
            if operation == "policy.inspect":
                return permissions_snapshot(self, principal)
            return await agent_status(self, principal)
        if operation == "logs.live":
            await running({"evidence_type": "live_log_read"})
            if args.source_id is None:
                return self.live_logs.status(principal)
            return self.live_logs.read(
                principal,
                args.source_id,
                cursor=args.cursor,
                max_lines=args.max_lines,
                max_bytes=args.max_bytes,
                channels=args.channels,
            )
        if operation.startswith("file."):
            scope.split(args.path)
            if operation == "file.move":
                scope.split(args.destination)
            await running({"evidence_type": "local_operation_entered", "operation": operation})
            if operation == "file.image":
                return await asyncio.to_thread(self.images.read, scope, args.path)
            method = getattr(self.filesystem, operation.split(".")[1])
            return await asyncio.to_thread(method, scope, **args.model_dump())
        if operation.startswith("clipboard."):
            await running({"evidence_type": "local_operation_entered", "operation": operation})
            if operation == "clipboard.read":
                return await self.clipboard.read(args.max_bytes)
            if operation == "clipboard.write":
                result = await self.clipboard.write(args.text)
                return {
                    **result,
                    "success": result["verified"],
                    "evidence": {
                        "write_readback_verified": result["verified"],
                        "content_sha256": result["content_sha256"],
                    },
                }
            return self.clipboard.info()
        if operation.startswith("process."):
            if operation != "process.list":
                self.store.get(args.task_id, principal)
            await running({"evidence_type": "local_operation_entered", "operation": operation})
            if operation == "process.list":
                return self.processes.list(principal)
            if operation == "process.inspect":
                return self.terminal.inspect(principal, args.task_id)
            return await self.terminal.terminate(principal, args.task_id)
        raise BridgeError("unknown_operation", "Operation is not supported")

    async def check_connection(self, principal, device, mode):
        self.security.principal(principal, "bridge.health")
        terminals = {"status": "not_granted", "sessions": []}
        if "session.inspect" in self.config.principals[principal].capabilities:
            terminals = await self.sessions.catalog(principal)
        evidence = {
            "device": device,
            "mode": mode,
            "device_mode_source": "caller_report",
            "transport_receipt": True,
            "terminal_transport": terminals.get("status"),
            "terminal_count": len(terminals.get("sessions", [])),
        }
        with self.store.transaction():
            self.store.audit("connection.checked", principal, None, evidence)
        return {
            "principal": principal,
            **evidence,
            "dispatcher_active": bool(self.tasks.workers),
            "permission_scope": "same_for_all_devices_and_modes",
        }

    def record_runtime_load(self):
        previous = self.store.db.execute(
            "SELECT metadata FROM audit_retained WHERE kind='diagnostic.runtime.loaded' "
            "ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        import json

        old = json.loads(previous[0])["runtime"] if previous else None
        self.diagnostics(
            "runtime.loaded",
            {
                "previous_runtime": old,
                "config_changed": old.get("config_sha256") != self.runtime["config_sha256"]
                if old
                else None,
                "source_changed": old.get("source_tree_sha256")
                != self.runtime["source_tree_sha256"]
                if old
                else None,
                "effective_config_changed": old.get("effective_config_sha256")
                != self.runtime["effective_config_sha256"]
                if old
                else None,
                "change_actor": "unknown; edits outside loader are not observed",
                "observer": "dispatcher",
                "external_tunnel": "unknown",
            },
        )

    BINDING_REFRESH_FIRST = 10.0
    BINDING_REFRESH_INTERVAL = 90.0

    async def refresh_agent_bindings_once(self, principal="local"):
        """Re-check the configured agent windows against one fresh catalogue.

        Rehome a moved tab only when the recorded process generations still match.
        An absent binding can be replaced only after fresh proven absence and a unique
        live candidate. Returns changed targets. No terminal input is sent.
        """
        from kirabridge.visible_binding import binding_still_present, catalog_can_replace

        bindings = {
            target: binding.model_copy()
            for target, binding in self.config.visible_handoffs.bindings.items()
        }
        if not bindings:
            return []

        def publish_unknown(reason):
            for target, binding in bindings.items():
                if self.config.visible_handoffs.bindings.get(target) != binding:
                    continue
                try:
                    self.visible_handoffs.record_unproven_presence(
                        principal, target, "unknown", binding, {"reason": reason}
                    )
                except Exception:  # noqa: BLE001 - reporting never stops the sweep
                    pass

        try:
            catalog = await self.sessions.catalog(principal, transport="terminal_app")
        except Exception as error:  # noqa: BLE001 - an unavailable Terminal is retried next round
            publish_unknown("catalog_" + getattr(error, "code", "unavailable"))
            return []
        if not catalog_can_replace(catalog):
            state = catalog.get("catalog_status") if isinstance(catalog, dict) else None
            publish_unknown(
                "catalog_" + (state if state in ("stale", "unavailable") else "incomplete")
            )
            return []
        sessions = catalog.get("sessions") or []
        replaced = []
        for target, binding in bindings.items():
            if self.config.visible_handoffs.bindings.get(target) != binding:
                continue
            if binding_still_present(binding, sessions):
                exact = any(self.sessions.binding_matches(r, binding, target) for r in sessions)
                try:
                    if not exact:
                        moved = await self.visible_handoffs.rehome_binding(
                            principal, target, binding, catalog
                        )
                        if moved is not None:
                            replaced.append(target)
                            continue
                    if self.config.visible_handoffs.bindings.get(target) != binding:
                        continue
                    # Readiness and identity are re-validated at the effect point.
                    self.visible_handoffs.record_presence(
                        principal,
                        target,
                        "available" if exact else "stale",
                        binding,
                        {"reason": "matched" if exact else "original_pane_or_pid_in_catalog"},
                    )
                except Exception:  # noqa: BLE001 - reporting never stops the sweep
                    pass
                continue
            try:
                updated, _ = await self.visible_handoffs.refreshed_binding(
                    principal, target, binding
                )
            except Exception:  # noqa: BLE001 - never stops the loop; the next round retries
                continue
            if updated is not binding and updated != binding:
                replaced.append(target)
        return replaced

    async def _binding_refresher(self):
        from kirabridge.session_identity import archive_ended_launches

        await asyncio.sleep(self.BINDING_REFRESH_FIRST)
        while True:
            try:
                await self.refresh_agent_bindings_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                pass
            try:
                await archive_ended_launches(self.store, self.sessions.terminal_app.process_ids)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - unverifiable processes stay in the workspace
                pass
            await asyncio.sleep(self.BINDING_REFRESH_INTERVAL)

    async def __aenter__(self):
        await self.tasks.start()
        try:
            self.record_runtime_load()
            await self.message_receiver.start()
            await self.team_dispatcher.start()
            await self.midi.start()
            if sys.platform == "darwin":
                self._binding_task = asyncio.create_task(self._binding_refresher())
            if self.live_overview is not None:
                self._overview_task = asyncio.create_task(self.live_overview.maintain())
        except BaseException:
            for stop in (
                self.midi.stop,
                self.team_dispatcher.stop,
                self.message_receiver.stop,
                self.tasks.stop,
            ):
                await asyncio.gather(stop(), return_exceptions=True)
            raise
        return self

    async def __aexit__(self, *exc):
        task = getattr(self, "_binding_task", None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        pending = getattr(self, "_overview_task", None)
        if pending is not None:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        try:
            await self.midi.stop()
            await self.workplan_loop.stop()
            try:
                await self.team_dispatcher.stop()
            finally:
                await self.message_receiver.stop()
        finally:
            try:
                await self.tasks.stop()
            finally:
                from contextlib import AsyncExitStack

                async with AsyncExitStack() as cleanup:
                    cleanup.callback(self.store.close)
                    cleanup.push_async_callback(self.threaddesk.close)
                    cleanup.push_async_callback(self.system_modules.close)
                    probe = self._cli_version_probe_task
                    if probe is not None:
                        probe.cancel()
                        await asyncio.gather(probe, return_exceptions=True)
                    readiness = getattr(self.sessions, "zle_readiness", None)
                    if readiness is not None:
                        cleanup.push_async_callback(readiness.close)
