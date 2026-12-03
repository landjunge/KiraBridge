# Local hardware adapters

KiraBridge lists built-in adapters with their transport, capabilities and JSON schemas for supported operations. The adapter interprets the target. A target can represent a network address, a MIDI port or another device-specific identifier.

```sh
kirabridge hardware list
kirabridge hardware read soundcraft-ui24r MIXER_HOST
kirabridge hardware read soundcraft-ui24r MIXER_HOST --options '{"channels":[1,24]}'
```

Reads return JSON with the adapter ID and the observation. Exit status zero means the observation is complete. An unsupported identity, transport error or incomplete read returns a nonzero exit status. The command runs directly in the local CLI.

Writes select the operation by its ID from `hardware list`. Exit status zero means the requested state was confirmed or already present. An uncertain dispatch or a missing matching readback returns status `unknown` and exit code 3.

## Soundcraft Ui24R

The target is a hostname or IP address, optionally with a port. A read opens a fresh WebSocket at that address and waits for device identity and the requested input fields. If the read takes longer than one second, the client sends the application keepalive. The adapter supports `3.3.8293-ui24` and `3.5.8328-ui24`. A read without options covers all 24 inputs. Fader values use the device's normalized range from zero to one. Mute is a boolean. Unknown fields appear as `null`.

### Set input mute

The first write operation sets an explicit Mute value for a single unlinked input. It observes the current value and an explicit unlinked state, sends at most one setting, and verifies the observed state from a new connection. If the state is already correct, the command returns `already_set`. A linked input or incomplete initial state returns `not_sent`. A conflicting or incomplete readback returns `unknown`. A `confirmed` response describes the observed setting and includes `previous_muted`. Restoring a setting is a separate explicit request.

```sh
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.input.mute.set --options '{"channel":24,"muted":true}'
```

This operation has been exercised against a local simulated mixer. Physical write validation uses an approved free input with a separate readback and restoration check.

### Set selected input faders

The Fader operation sets one explicit normalized level on the selected inputs and reads the values from a fresh connection. Include both inputs of a stereo pair if either is being changed. A batch that is incomplete after readback returns `unknown` with its observed values when available.

```sh
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.input.fader.set --options '{"channels":[1,2],"level":0.3}'
```

## Adding an adapter

Implement the protocol in a device module. Register its `HardwareAdapter` with an ID, transport, supported capabilities, a Pydantic read-options model and an asynchronous reader. Add a `HardwareWriteOperation` for each supported write, with its own options model and writer. The registry validates options before invoking the handler. Return a `HardwareObservation` with `ready` for a complete read, and include a reason and the evidence available when the result is incomplete. Keep protocol details and target parsing in the device module. The CLI dispatches by adapter and operation ID.
