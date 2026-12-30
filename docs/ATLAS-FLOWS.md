# Atlas workflow benchmark v1

The two drivers operate the same isolated user interface. Ten tasks use a temporary native AppKit application. Ten tasks use local HTML and JavaScript rendered in WebKit. Neither opens browser tabs or uses personal accounts. Website names identify the Atlas function being exercised. The forms and all records are synthetic. These measurements do not describe the latency or availability of public services.

## Reproduction on a logged-in Mac

Use Python 3.11 with the KiraBridge development dependencies, matching Atlas source, Pillow, Xcode command line tools and the existing ability to capture the fixture's own window. Run in the KiraBridge repository, one benchmark process at a time. Both executables are private test helpers outside the installed apps.

```sh
export ATLAS=/path/to/KiraBridge-App-Atlas
export PYTHONPATH="$PWD/src:$ATLAS"
OUT=$(mktemp -d)
for kind in desktop web; do
  if [ "$kind" = desktop ]; then fixture=visual; mode=ATLAS_DESKTOP_FLOW
  else fixture=web; mode=ATLAS_WEB_FLOW; fi
  xcrun swiftc -parse-as-library -swift-version 5 -target "$(uname -m)-apple-macosx12.0" \
    -D "$mode" "scripts/atlas_${fixture}_fixture.swift" "scripts/atlas_${kind}_flow.swift" \
    integrations/desktop/System{Control,Bridge,Services,Keyboard,Shortcuts,SpecialKeys,Mouse}.swift \
    -o "$OUT/$kind"
done
python3.11 scripts/benchmark_atlas_flows.py "$ATLAS" \
  --desktop "$OUT/desktop" --web "$OUT/web" --repeats 2 \
  --revision "$(git rev-parse HEAD)" --out "$OUT/results.json"
```

For a later run add `--baseline /path/to/previous.json` and use a fresh output name. The delta is current minus baseline for each task and method. A process exit of 1 after writing a report means at least one flow was unsuccessful. Keep these records. Verify that both groups report `closed` and check for missing trials before analysis. The native process removes its own temporary work area on reset and close. A hard crash requires a separate cleanup check. No command in this procedure changes permissions.

## Definition of a trial

* The immutable test specifications in [desktop cases](../scripts/atlas_desktop_cases.py) and [web cases](../scripts/atlas_web_cases.py) define goals, distractors, source records, step names, target card IDs and expected outputs. Programs invoke fixed macOS tools on private paths. Image expectations come from independent Pillow transformations. Archive, Base64 and gzip readers inspect the delivered bytes. WebKit receives options and input data only. Business rules run in the page, then Python compares rendered fields with independently specified values.
* Each run begins after reset with the same choices and prepared data. Setup is timed separately. Every case runs in two window positions and sizes per repetition. The order of the two methods switches within each pair of layouts and again on the next repetition. An even repetition count balances both orders per layout.
* Both methods receive the same preplanned actions. The desktop card arm looks up an English action label within its provider. The web arm resolves a website query. They match symbolic fixture masks against current controls using Window Service observations. The visual arm uses a new screenshot of this panel, Apple Vision and a unique visible word for each step. No DOM or Accessibility data are used to choose visual points. Both send local AppKit mouse events to the same controls. No global pointer movement is necessary.
* The trial clock starts before the first lookup or capture and ends after the final independent comparison. It includes control transitions, painting and verification. The web interface waits for painting on each step. OS startup, user planning time, ChatGPT inference, network and connector transport are outside this clock.
* A locator may observe again once before clicking. No click is replayed after an uncertain result. An incorrect target, missing location or unexpected result stops that attempt. The intervention counter records trials needing help. A person never corrects a trial mid-run. Each failed location counts individually. An observed wrong control is reported separately.
* A pass requires all expected clicks and exact structured equality. Quality is the share of matching required output fields. Extra fields can still fail exact equality. All runs count towards success. Durations of successful tasks give the median and nearest-rank P95. The speed ratio is the median of visual time divided by card time across pairs in which both passed. Failed attempts retain their elapsed time.
* Keep the same machine, display, settings, workloads and versions of the fixture and dependencies for comparisons. The runner checks protocol, recorded OS and architecture, case definitions, fixture sources, case drivers, ordering and aggregate consistency. It cannot verify all external conditions or authenticate a supplied report.

## Discovery extensions

With the matching App Atlas package, `appcard.describe` and website results expose `advice` including an action binding, result semantics, review hints and outstanding gaps. The optional local `appcards/evolution.json` can select scoped search terms from the installed Atlas vocabulary. Only a matching current binding is used. Removing that file or substituting a previous version reverses its influence after the next lookup. No production file is written by the benchmark or robot. Missing extensions keep the standard discovery path. Intent dispatch still uses the separate strict matcher. To evaluate the delta in an isolated store use `scripts/benchmark_atlas_search.py ATLAS CASES --delta PATH` as described in the Atlas learning report.

## Reference series of 30 December 2026

[Paired v1 report](../benchmarks/atlas/paired-v1.json) retains all 160 trials for the reference comparison, including the eight visual locator failures. The desktop group comes from the first measurement. During the original web run the panel became fully covered, blocking painting. Both methods completed 30 of 40 attempts in that original web run. The web group here comes from the subsequent complete 80-attempt measurement with the nonactivating test panel re-exposed. See each group's measured_utc and source digests. Both Swift sources, both drivers, manifest equality, trial order and aggregate consistency have been checked against this checkout. The search implementation advanced after the UI measurements. Its measurement-time hashes are preserved in the report.

| Group | Cards confirmed | Visual confirmed | Median ms cards / vision | P95 ms cards / vision | Matched pairs | Median ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Desktop | 40/40 | 32/40 | 951 / 3031 | 1146 / 3659 | 32 | 3.153 |
| Web | 40/40 | 40/40 | 1099 / 2915 | 1323 / 3526 | 40 | 2.642 |

All eight uncompleted desktop tasks stopped at the initial Map control before clicking. Sixteen observations failed. No incorrect click was observed. A matching pair of output artifacts is necessary for the timing ratio. The same template and failure recur across repetitions. These are engineering measurements on one Mac, not independent samples of users or service environments.

For a new paired comparison add `--baseline benchmarks/atlas/paired-v1.json` to the invocation above. To measure search latency independently of painting, use `python3.11 scripts/benchmark_atlas_latency.py "$ATLAS" --before /path/to/earlier/KiraBridge/src --delta /path/to/evolution.json`. Both versions run in warm, isolated processes. The order alternates per lookup and per round. Each larger catalog includes synthetic duplicates without receipts.
