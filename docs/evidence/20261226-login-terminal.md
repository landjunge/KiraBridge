# macOS login and Terminal handoff · 26 December 2026

The starting point was the published development branch at `ea570cc1`. No package was built or installed for this check.

## Login failure

At 15:06 CET the macOS background task log showed the bridge, approval service and ChatGPT tunnel as disallowed. The HTTP frontend was allowed. It exited eleven times with status 3 while the backend was absent. The bridge and tunnel were bootstrapped at 15:12:43. The dispatcher subsequently responded. The legacy service API still reported that approval was required even though launchctl listed the jobs as enabled. Undated historical state errors do not establish the cause of this incident.

The development code reads the service status through ServiceManagement. Only the operator can grant background approval. The subsequent login remains unverified.

## Isolated checks

- A private HTTP frontend using the existing MCP 2 interpreter contacted a simulated loopback backend. The first six health checks returned an inactive dispatcher. The seventh returned active. The same process served MCP initialization over a private Unix socket with HTTP 200. Only health requests reached the simulated backend. No sender lock was acquired and the socket disappeared on shutdown. The first fixture used a Host header without the documented port and received 421. The successful check used the documented loopback host and port.
- The development source served MCP locally with an isolated ChatGPT principal. In one owned Terminal.app window the client opened an idle shell, checked its catalog identity and read its cursor. It sent one shell input via `action_request`, read `task_get` and independently found the computed result 42 with its unique marker in `session_read`. A separate `session_open` with `tab_of` and a single-line printf argument vector returned a distinct child. Its output contained only the requested second marker and result on the result line. Both owned scripting windows and shell PIDs were absent after cleanup.
- Simulated tests cover draft-only input, changed views, mismatched targets, recycled TTYs and CLI-specific agent input. No historical failed or uncertain handoff was resubmitted. The remote ChatGPT connector confirmed the existing RC97 dispatcher and prior task states. The development changes were exercised separately and have no installed end-to-end acceptance.
