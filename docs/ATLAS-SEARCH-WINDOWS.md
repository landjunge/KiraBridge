# Atlas lookup, Window Service and local comparison

The catalog belongs to the KiraBridge instance and its host platform. Check the discovery identity returned by `tool_search` before using a result. A catalog entry is a candidate. Only use the selected device for subsequent reads. Do not copy a PID, HWND, cursor position or proof to another instance.

## Discovery

* Ask `tool_search` in German or English. A named website keeps its `browser.card` → `karten` route. Where automatically permitted the response also includes function IDs and available map references. `karten` returns the ordered steps and the full references. A site with no saved map can still have a valid link or API card.
* `read_query` with `appcard.find` accepts a query, exact app ID, optional effect, surface, language and page. With `catalog_only` the host is not probed. `available` is null until checked. For ambiguous, partial or conflicting results ask for details before choosing. Use `appcard.describe` for the exact ID pair and `appcard.preflight` for parameters and local constraints. No discovery method executes the result. The stricter matcher used by intent dispatch stays separate.
* Windows card schemas are whitelisted by exact registered operations and parameter types. This does not register a Windows executor. The four catalog packages cover 23 actions. Nine carry version-bound Calculator or Notepad UI Automation anchors. An Explorer or Paint route name alone is insufficient to identify a UI Automation control.
* A companion requires the package digest and a matching action digest. A desktop mask also requires the same app, symbolic state, anchor, version and mask digest. These are descriptive hints. They can neither grant permissions nor change action effects or historical evidence. Live positions and control values do not enter the index.

```json
{"operation":"appcard.find","arguments":{"app":"com.apple.finder","query":"Wie groß ist die Datei in Bytes?","catalog_only":true,"limit":3}}
```

The inverted index is keyed by resolved store and platform. Changes to package or companion identity, timestamps and size refresh affected documents. The combined postings are rebuilt after a revision changes. A warm search still stats the files to detect edits inside an existing directory. No user query is saved. The matcher uses local vocabulary and typed operations. Arbitrary names, unusual phrasings and highly similar capabilities remain difficult. Never infer that a miss proves that an app has no such function.

## Window binding

Read a fresh, complete, title-redacted `windows.list` on macOS, or `windows.window.list` on Windows. The operation must already be permitted. With the overlay active in the intended tab, use `schablone.karte` with the service result as `fenster`, the current tab number as `reiter` and an unambiguous `suche`. This is a read. No tab is selected by this operation. An unknown match carries no screen point. A mask's stored relative positions are never a click instruction.

The extension drops a pointer sample on origin, outer size, viewport or scale changes. On macOS Chrome and Window Server use different window identifiers. A title-redacted native frame needs an active browser owner and unique geometry, or an independently matching native identity. A browser without owner data needs a new service snapshot. A bare rectangle remains a geometry-only check for old callers. Other same-layer windows and changes after the last read cannot be ruled out. On Windows the service identity has all four native fields and the hit test is in physical pixels. An ambiguous frame, stale tab, hidden control or inconsistent scale means that the target must be inspected again.

## Reproduce the comparison

Use the matching Atlas source tree, including its robot and Window Service changes. Python 3.11 needs KiraBridge's development dependencies and Pillow. The native fixtures need a logged-in Mac and an existing ability to capture their own windows. They never request privileges. They are separate test executables and stay out of the installation. Run one at a time from the KiraBridge checkout. Each uses one private nonactivating panel. The browser fixture fetches the listed public documents, with no login, personal profile, page scripts, persistent cookies, popups or onward navigation. No keyboard events, global pointer movements or tab creation are involved.

```sh
export ATLAS=/path/to/KiraBridge-App-Atlas
export PYTHONPATH="$PWD/src:$ATLAS"
OUT=$(mktemp -d)
python3.11 scripts/benchmark_atlas_search.py "$ATLAS" "$ATLAS/evidence/search-cases-20261230.json" --rounds 10 > "$OUT/search.json"
for kind in visual web; do
  xcrun swiftc -parse-as-library -swift-version 5 -target "$(uname -m)-apple-macosx12.0" \
    "scripts/atlas_${kind}_fixture.swift" integrations/desktop/System{Control,Bridge,Services,Keyboard,Shortcuts,SpecialKeys,Mouse}.swift -o "$OUT/$kind"
done
python3.11 scripts/benchmark_atlas_use.py "$ATLAS" "$OUT/visual" > "$OUT/desktop.json"
python3.11 scripts/benchmark_atlas_web.py "$ATLAS" "$OUT/web" > "$OUT/web.json"
```

For baseline retrieval, put the original KiraBridge source at `d30eac75` first in `PYTHONPATH` and keep the same script and inputs. The paired desktop trials exercise the published sips card directly and compare two ways to operate the same private front end. The website trials measure locating and clicking a specified header control on a rendered public page. An isolated trusted-event listener verifies the target and blocks the default action. Load and setup times are separate. See the accompanying Atlas evidence for individual measurements, failure modes, selection of cases and limits.
