# KiraBridge 0.8.0 RC90

Adds an ETCnomad OSC 1.1/SLIP client for the local Eos third-party TCP endpoint. The MCP gateway can read status and show inventory, select a channel, record a new non-overwriting group, read its members and select the group. Reads require `bridge.health`; control requires `admin.execute`.

Practical confirmation was performed on an Intel Mac with ETCnomad 3.3.11.29 in Offline w/viz: a separately named empty show, channels 1 and 2, groups 1 and 2 containing channels 1–2, group selection readback, mismatched-show and invalid-channel rejection, and refusal to overwrite a different group membership. No intensity, cue, patch or physical output was changed. Live fixture output and broader cue/patch workflows remain unverified.
