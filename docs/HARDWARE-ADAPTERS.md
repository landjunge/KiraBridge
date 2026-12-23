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

The target is a hostname or IP address, optionally with a port. A read opens a fresh WebSocket at that address and waits for device identity and the requested input fields. If the read takes longer than one second, the client sends the application keepalive. The adapter recognizes `3.3.8293-ui24` and `3.5.8328-ui24`. The latter is an offline reference profile. A read without options covers all 24 inputs. Fader and Pan use normalized values from zero to one. Unknown values appear as `null`.

### Read mix, meters and operating state

`mix_state` adds Pan, Solo, stereo link, input source, Main and solo monitoring settings. `meters` waits for a complete VU2 packet and returns the mixer meter values for the same selected inputs, plus Player, Line, Subgroups, FX, Aux/Matrix and Main L/R. The meter values use the browser's scale. Main and input delay setters take milliseconds.

```sh
kirabridge hardware read soundcraft-ui24r MIXER_HOST \
  --options '{"channels":[24],"mix_state":true,"meters":true,"sections":["routing","monitoring"]}'
kirabridge hardware read soundcraft-ui24r MIXER_HOST \
  --options '{"sections":["workflows"],"workflow_lists":true}'
```

`sections` also accepts `strips`, `processing` and `settings`. Those sections, routing and monitoring return selected wire fields. Workflows returns the active Show, Snapshot and Cue and player/recorder state. Use `workflow_lists` for fresh resource lists and `workflow_show` to choose their parent Show.

### Apply a setting

Use `hardware list` for all operation IDs and their options. Channel, bus and connector numbers in options start at one. Use the actual connector number for physical preamp changes and the strip number for mix changes.

```sh
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.input.pan.set --options '{"channel":24,"pan":0.62}'
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.input.mute.set --options '{"channel":24,"muted":true}'
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.input.fader.set --options '{"channels":[1,2],"level":0.3}'
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.aux.send.set \
  --options '{"source":"input","channel":24,"bus":10,"level":0.125}'
kirabridge hardware write soundcraft-ui24r MIXER_HOST mixer.patch.set \
  --options '{"destination_kind":"input","destination_channel":24,"source_kind":"daw_return","source_channel":32,"expected_source":"none"}'
```

Include both inputs of a stereo pair when using `mixer.input.fader.set`. Use `mixer.channel.set` with `include_stereo_partner` for linked Mute or Solo. Processing and send operations apply the corresponding linked fields as indicated by the observed stereo topology. FX type changes reset the slot's processing defaults. Treat a target's preset content as part of the change.

`already_set` means the target value was observed before dispatch. `confirmed` means a fresh connection observed the target state. A multi-field operation can partially apply. Inspect `attempted_fields` and `observed` after `unknown` before deciding on a follow-up.

Show and recorder responses describe their verification scope. Recall verifies the active name. Pass `verify` to also confirm known values with entries such as `{"channel":24,"fader_normalized":0,"pan":0.5}`. Snapshot and Cue creation verifies fresh list membership. A storage update whose contents cannot be independently read back stays `unknown`. Record start and stop observe the recorder's state. Check the resulting files to verify audio and format. The adapter sends one recorder toggle after a fresh opposing baseline.

Use `mixer.show.rename` with `show` and `new_name`. Use `mixer.snapshot.rename` or `mixer.cue.rename` with `show`, `name` and `new_name`. The adapter checks for a name conflict and verifies the list on a fresh connection. For an active Show or Snapshot it then updates and verifies the active label when needed. The firmware can keep the old active Cue label after a rename. In that case the result gives `active_cue_label_still_old` with `renamed_in_list`. The adapter leaves cue recall to a separate operation because recall can change the mix.

Recorder operations allow 20 seconds for observation by default. `recording_flush_pending` means the recording has stopped and the mixer is still finalizing the files. Read the workflow state again before removing media. An inactive recorder with no medium can report `already_set` even if its busy flag is still set. If the recorder sends a recognized USB or recording error on the command connection and its independent readback differs, the result gives `device_reported_recording_error` and the firmware's message code. When the firmware reports a corrupt or incomplete multitrack session, the Play operation returns `device_reported_invalid_session` with the device's message. Two simultaneous commands can observe the same recorder baseline and send two toggles, including when a second client uses the browser interface.

Seek within loaded media with `mixer.player.stereo.seek` or `mixer.player.multitrack.seek` and `{"position":0.5}`. Position runs from zero to one. The independent readback verifies the same media and its new position. While playback is running, a position compatible with uninterrupted playback remains `unknown`.

## Adding an adapter

Implement the protocol in a device module. Register its `HardwareAdapter` with an ID, transport, supported capabilities, a Pydantic read-options model and an asynchronous reader. Add a `HardwareWriteOperation` for each supported write, with its own options model and writer. The registry validates options before invoking the handler. Return a `HardwareObservation` with `ready` for a complete read, and include a reason and the evidence available when the result is incomplete. Keep protocol details and target parsing in the device module. The CLI dispatches by adapter and operation ID.
