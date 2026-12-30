"""Catalog contracts for Atlas' Windows cards. No dispatch or availability claims.

The Explorer and Paint implementations use the shell, .NET or a window title. Their
route ids also say "uia", but only Calculator and Notepad have UI Automation anchors.
"""

_TEXT = {"type": "text"}
_FILE = {"type": "input_file", "kind": "file"}
_FOLDER = {"type": "input_file", "kind": "directory"}
_TARGET = {"type": "output_file", "kind": "file"}
_NEW_FOLDER = {"type": "output_file", "kind": "directory"}
_PIXELS = {"type": "integer", "min": 1, "max": 20000, "unit": "px"}
_OFFSET = {**_PIXELS, "min": 0}
_FILES = {"source": _FILE, "target": _TARGET}
_SIZE = {**_FILES, "width": _PIXELS, "height": _PIXELS}
_BINARY = {
    "add": "plusButton",
    "subtract": "minusButton",
    "multiply": "multiplyButton",
    "divide": "divideButton",
}
_UNARY = {
    "square_root": "squareRootButton",
    "square": "xpower2Button",
    "reciprocal": "invertButton",
}

# App ID -> adapter and action ID -> operation, effect and the exact typed inputs.
_APPS = {
    "Microsoft.WindowsCalculator": (
        "windows.calculator",
        {
            **{"math." + op: (op, "write", {"a": _TEXT, "b": _TEXT}) for op in _BINARY},
            **{"math." + op: (op, "write", {"a": _TEXT}) for op in _UNARY},
        },
    ),
    "Microsoft.WindowsNotepad": (
        "windows.notepad",
        {
            "file.read_text": ("read_text", "read", {"file": _FILE}),
            "file.write_text": ("write_text", "write", {"file": _FILE, "text": _TEXT}),
        },
    ),
    "Microsoft.Windows.Explorer": (
        "windows.explorer",
        {
            "folder.create": ("create_folder", "write", {"target": _NEW_FOLDER}),
            "folder.list": ("list", "read", {"folder": _FOLDER}),
            "folder.open": ("open_folder", "write", {"folder": _FOLDER}),
            "file.copy": ("copy", "write", _FILES),
            "file.move": ("move", "write", _FILES),
            "file.rename": ("rename", "write", {"file": _FILE, "name": _TEXT}),
            "file.recycle": ("recycle", "destructive", {"file": _FILE}),
            "file.reveal": ("reveal", "write", {"file": _FILE}),
        },
    ),
    "Microsoft.Paint": (
        "windows.paint",
        {
            "image.rotate_right": ("rotate_right", "write", _FILES),
            "image.flip_horizontal": ("flip_horizontal", "write", _FILES),
            "image.resize": ("resize", "write", _SIZE),
            "image.crop": ("crop", "write", {**_SIZE, "x": _OFFSET, "y": _OFFSET}),
            "image.convert": ("convert", "write", _FILES),
            "image.open": ("open", "write", {"file": _FILE}),
        },
    ),
}
CARD_IDS = {"windows." + app_id.lower(): app_id for app_id in _APPS}


def matches(card: dict, action: dict) -> bool:
    """Compare to a single reviewed route after normal manifest and parameter checks."""
    app_id = CARD_IDS.get(card["id"])
    if (
        not app_id
        or card["platform"] != "windows"
        or card["format"] != "kb-appcard/2"
        or card["app"]["id"] != app_id
    ):
        return False
    adapter, actions = _APPS[app_id]
    spec = actions.get(action["id"])
    if not spec:
        return False
    operation, effect, params = spec
    route = {
        "id": "uia",
        "kind": "adapter",
        "adapter": adapter,
        "operation": operation,
        "params": {name: "{" + name + "}" for name in params},
    }
    return (
        action.get("capability") == action["id"]
        and action.get("effect") == effect
        and action.get("on_existing") == ("fail" if "target" in params else None)
        and action["params"] == params
        and action["routes"] == [route]
    )


def surface(card: dict, action: dict) -> dict | None:
    """Static anchors from Atlas winapps/{calculator,notepad}.ps1 for the recorded builds."""
    if not matches(card, action):
        return None
    route = action["routes"][0]
    op = route["operation"]
    if route["adapter"] == "windows.calculator":
        version = "11.2607.0.0"
        state = "standard"
        buttons = [_BINARY[op], "equalButton"] if op in _BINARY else [_UNARY[op]]
        anchors = ["Header", *buttons, "CalculatorResults", "CalculatorExpression"]
    elif route["adapter"] == "windows.notepad":
        version = "11.2609.11.0"
        state = "selected-document"
        anchors = ["TabItem", "Document"]
        if op == "write_text":
            anchors.extend(["File", "Speichern"])
    else:
        return None
    if card["compat"] != {
        "archs": ["x86_64"],
        "builds": [{"version": version, "build": "26300.10251"}],
        "locales": ["de"],
    }:
        return None
    return {"kind": "uia", "state": state, "anchors": anchors}
