# Local hardware adapters

KiraBridge lists built-in adapters with their transport, capabilities and JSON schema for read options. The adapter interprets the target. A target can represent a network address, a MIDI port or another device-specific identifier.

```sh
kirabridge hardware list
kirabridge hardware read soundcraft-ui24r MIXER_HOST
kirabridge hardware read soundcraft-ui24r MIXER_HOST --options '{"channels":[1,24]}'
```

Reads return JSON with the adapter ID and the observation. Exit status zero means the observation is complete. An unsupported identity, transport error or incomplete read returns a nonzero exit status. The command runs directly in the local CLI.

## Soundcraft Ui24R

The target is a hostname or IP address, optionally with a port. A read opens a fresh WebSocket at that address and waits for device identity and the requested input fields. If the read takes longer than one second, the client sends the application keepalive. The adapter supports `3.3.8293-ui24` and `3.5.8328-ui24`. A read without options covers all 24 inputs. Fader values use the device's normalized range from zero to one. Mute is a boolean. Unknown fields appear as `null`.

## Adding an adapter

Implement the protocol in a device module. Register its `HardwareAdapter` with an ID, transport, supported capabilities, a Pydantic read-options model and an asynchronous reader. The registry validates the options before invoking the reader. Return a `HardwareObservation` with `ready` for a complete read. Include a reason and the evidence available when a read is incomplete. Keep protocol details and target parsing in the device module. The CLI dispatches by adapter ID.
