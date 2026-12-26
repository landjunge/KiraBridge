"""One private read-only JXA context per input. No persisted screen or selection."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from contextvars import ContextVar

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import reap_process

_current = ContextVar("terminal_reader", default=None)
_LIMIT = 1048576

# The pipe accepts one byte per fresh observation. No script, prompt, output
# history, or arbitrary selector can be supplied through it.
_LOOP = r"""
ObjC.import('Foundation');
function run(){
 const input=$.NSFileHandle.fileHandleWithStandardInput;
 const output=$.NSFileHandle.fileHandleWithStandardOutput;
 for (;;) {
  const cmd=input.readDataOfLength(1);
  if (!Number(cmd.length)) return;
  const op=ObjC.unwrap($.NSString.alloc.initWithDataEncoding(cmd,$.NSUTF8StringEncoding));
  if (op!=='C' && op!=='R') return;
  let reply;
  try { reply=op==='C'?catalog():screen(); }
  catch(e) {
   const message=String(e);
   const error=message.includes("Selected target identity changed") ? "visible_target_changed" :
     (message.includes("1743") || message.includes("assistive access")) ?
      "session_automation_denied" : "session_transport_unavailable";
   reply=JSON.stringify({error});
  }
  output.writeData($(reply+'\n').dataUsingEncoding($.NSUTF8StringEncoding));
 }
}
"""


class Reader:
    def __init__(self, transport, pane):
        self.owner = asyncio.current_task()
        self.transport = transport
        self.child = None
        self.incomplete = False
        tty = "/dev/" + pane.rsplit(":", 1)[1]
        self.catalog = transport.catalog_source(tty)
        self.screen = transport.read_source(pane)

    def program(self):
        def function(name, source):
            body, separator, result = source.rpartition("JSON.stringify(")
            if not separator:
                raise ValueError("Missing native read result")
            return f"function {name}(){{\n{body}return {separator}{result}\n}}\n"

        return function("catalog", self.catalog) + function("screen", self.screen) + _LOOP

    async def observe(self, command):
        # A cancelled/partial frame must never become the next observation.
        if (
            self.owner is not asyncio.current_task()
            or _current.get() is not self
            or command not in (b"C", b"R")
        ):
            raise BridgeError("session_observation_changed", "Observation scope changed")
        if self.incomplete:
            raise BridgeError("session_transport_unavailable", "Incomplete native observation")
        self.incomplete = True
        try:
            async with asyncio.timeout(self.transport.READ_SCRIPT_TIMEOUT):
                if self.child is None:
                    self.child = await asyncio.create_subprocess_exec(
                        "/usr/bin/osascript",
                        "-l",
                        "JavaScript",
                        "-e",
                        self.program(),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.DEVNULL,
                        limit=_LIMIT + 1,
                    )
                self.child.stdin.write(command)
                await self.child.stdin.drain()
                data = await self.child.stdout.readuntil(b"\n")
                if len(data) > _LIMIT:
                    raise BridgeError("output_limit", "Terminal.app response too large")
                result = json.loads(data)
                if isinstance(result, dict):
                    code = result.get("error")
                    if code not in ("visible_target_changed", "session_automation_denied"):
                        code = "session_transport_unavailable"
                    raise BridgeError(code, "Native terminal observation failed")
                if not isinstance(result, list if command == b"C" else str):
                    raise ValueError("Unexpected response type")
                self.incomplete = False
                return result
        except asyncio.LimitOverrunError:
            raise BridgeError("output_limit", "Terminal.app response too large") from None
        except (TimeoutError, OSError, asyncio.IncompleteReadError, ValueError) as exc:
            error = BridgeError("session_transport_unavailable", "Terminal read worker failed")
            error.provider_error = {
                "phase": "native_terminal_read",
                "reason": "timeout" if isinstance(exc, TimeoutError) else type(exc).__name__,
            }
            raise error from None


def reader_for(transport, source):
    reader = _current.get()
    if reader and reader.transport is transport and reader.owner is asyncio.current_task():
        if source == reader.catalog:
            return reader, b"C"
        if source == reader.screen:
            return reader, b"R"
    return None


@asynccontextmanager
async def read_scope(transport, pane):
    from kirabridge.platform_adapters.terminal_app import TerminalAppTransport

    if not isinstance(transport, TerminalAppTransport) or not re.fullmatch(
        r"terminal:[0-9]+:ttys[0-9]+", pane
    ):
        yield
        return
    reader = Reader(transport, pane)
    token = _current.set(reader)
    try:
        yield
    finally:
        _current.reset(token)
        if reader.child is not None:
            await reap_process(reader.child, process_group=False)
