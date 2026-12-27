"""Original app icons for the card lists, read from the apps installed on this Mac.

Nothing is shipped or stored: macOS renders the icon of the installed bundle on request.
No app is started and no permission is asked. A card without an icon stays usable.
"""

import json
import subprocess
import sys
import threading

from . import runtime, search

SIZE = 64  # pixels: twice the 32 px it is shown at
_SCRIPT = """
function run(argv) {
  ObjC.import('AppKit');
  const workspace = $.NSWorkspace.sharedWorkspace, size = Number(argv[0]), found = {};
  for (const id of argv.slice(1)) {
    const url = workspace.URLForApplicationWithBundleIdentifier(id);
    if (url.isNil()) continue;
    const bitmap = $.NSBitmapImageRep.alloc
      .initWithBitmapDataPlanesPixelsWidePixelsHighBitsPerSampleSamplesPerPixelHasAlphaIsPlanarColorSpaceNameBytesPerRowBitsPerPixel(
        null, size, size, 8, 4, true, false, $.NSCalibratedRGBColorSpace, 0, 0);
    $.NSGraphicsContext.saveGraphicsState;
    $.NSGraphicsContext.setCurrentContext($.NSGraphicsContext.graphicsContextWithBitmapImageRep(bitmap));
    workspace.iconForFile(url.path).drawInRectFromRectOperationFraction(
      $.NSMakeRect(0, 0, size, size), $.NSZeroRect, $.NSCompositingOperationCopy, 1.0);
    $.NSGraphicsContext.restoreGraphicsState;
    const png = bitmap.representationUsingTypeProperties(
      $.NSBitmapImageFileTypePNG, $.NSDictionary.dictionary);
    found[id] = png.base64EncodedStringWithOptions(0).js;
  }
  return JSON.stringify(found);
}
"""

_lock = threading.Lock()
_known: dict[str, str] = {}  # bundle id -> base64 PNG; misses are asked again


def render(bundle_ids: list[str]) -> dict[str, str]:
    """bundle id -> base64 PNG for the apps macOS knows; {} elsewhere or on any failure."""
    if sys.platform != "darwin" or not bundle_ids:
        return {}
    try:
        done = subprocess.run(
            ["/usr/bin/osascript", "-l", "JavaScript", "-e", _SCRIPT, str(SIZE), *bundle_ids],
            capture_output=True,
            timeout=20,
            check=True,
        )
        found = json.loads(done.stdout)
        return {k: v for k, v in found.items() if isinstance(v, str)}
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return {}


def icons(root) -> dict:
    """card id -> {"kind": "tool"}, {"kind": "app", "png": ...} or {"kind": "missing"}."""
    result, apps = {}, {}
    for item, _ in search.index(root):
        card = item["card"]
        routes = [r for action in card["actions"] for r in action["routes"]]
        if all(r["kind"] == "cli" for r in routes):
            result[card["id"]] = {"kind": "tool"}
        else:
            apps[card["id"]] = card["app"]["id"]
    mac = runtime.host_platform() == "macos"
    with _lock:
        wanted = sorted(set(apps.values()) - set(_known)) if mac else []
        _known.update(render(wanted))
        for card_id, bundle in apps.items():
            png = _known.get(bundle) if mac else None
            result[card_id] = {"kind": "app", "png": png} if png else {"kind": "missing"}
    return result
