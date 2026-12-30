"""Offline paired desktop trials. Only the fixture process performs file operations.

Controls invoke fixed local tools on temporary inputs. Python decodes the final artifact
using independent readers. No goal, expected result or sequence is sent to AppKit.
"""

import base64
import gzip
import hashlib
import io
import tempfile
import zipfile
from functools import lru_cache
from pathlib import Path

from PIL import Image

from kirabridge.appcards import library, search

if __package__:
    from .benchmark_atlas_use import APP, panel_center
else:
    from benchmark_atlas_use import APP, panel_center


# The action and the selected argument are separate. For example all regional
# archives use the same print-member action with a different member argument.
_PAGES = {
    "source": dict.fromkeys(["Poster", "Map", "Stock", "Backup"], "cp/copy-file"),
    "member": dict.fromkeys(["North", "South", "East", "West"], "unzip/print-member"),
    "orientation": {
        "Clockwise": "sips/rotate-90",
        "Inverted": "sips/rotate-180",
        "Mirror": "sips/flip-horizontal",
        "Vertical": "sips/flip-vertical",
    },
    "crop": dict.fromkeys(["Square", "Banner", "Portrait", "Card"], "sips/crop-center"),
    "format": {
        "Portable": "sips/to-png",
        "Bitmap": "sips/to-bmp",
        "Tagged": "sips/to-tiff",
        "Photo": "sips/to-jpeg",
    },
    "column": dict.fromkeys(["Code", "Region", "Units", "Product"], "cut/fields"),
    "order": {
        "Alphabet": "sort/lines",
        "Reverse": "sort/reverse",
        "Distinct": "sort/unique",
        "Numeric": "sort/numeric",
    },
    "selection": {
        "First": "head/lines",
        "Last": "tail/lines",
        "Repeated": "uniq/repeated",
        "Single": "uniq/single",
    },
    "delivery": {
        "Save": "cp/copy-file",
        "Archive": "ditto/zip-file",
        "Compress": "gzip/compress-anonymous",
        "Encode": "base64/encode",
    },
}
_BINDINGS = {
    label: (state, "macos." + action)
    for state, choices in _PAGES.items()
    for label, action in choices.items()
}
_STOCK = (
    ("R41", "Oslo", 21, "Lamp"),
    ("R28", "Bern", 7, "Stand"),
    ("R13", "Kiel", 48, "Cable"),
    ("R09", "Lima", 9, "Stand"),
    ("R56", "Bath", 104, "Tripod"),
    ("R22", "Oslo", 2, "Lamp"),
    ("R25", "Bern", 13, "Case"),
    ("R73", "Dover", 86, "Cable"),
)


def _ledger(region):
    rows = [
        (f"{region}{code}", city, count + len(region), region + name)
        for code, city, count, name in _STOCK
    ]
    return "".join("\t".join(map(str, row)) + "\n" for row in rows).encode("ascii")


def _image(seed):
    # Asymmetric RGB tiles make accidental rotations, reflections and crops observable.
    rgb = bytes(
        (x * (c + 1) + y * (seed + c) + c * 71 + seed * 17) % 256
        for y in range(160)
        for x in range(192)
        for c in range(3)
    )
    return Image.frombytes("RGB", (192, 160), rgb)


def _inputs():
    assets = {"Stock.tsv": _ledger("")}
    for name, seed in (("Poster", 5), ("Map", 3)):
        stream = io.BytesIO()
        _image(seed).save(stream, format="PNG")
        assets[name + ".png"] = stream.getvalue()
    backup = io.BytesIO()
    with zipfile.ZipFile(backup, "w") as archive:
        for member in _PAGES["member"]:
            archive.writestr(zipfile.ZipInfo(member + ".tsv"), _ledger(member))
    assets["Backup.zip"] = backup.getvalue()
    return assets


def _raster(image, kind):
    return {
        "format": kind,
        "dimensions": list(image.size),
        "rgb_sha256": hashlib.sha256(image.convert("RGB").tobytes()).hexdigest(),
    }


def _reference(seed, transform, width, height, kind):
    source = _image(seed).transpose(transform)
    x, y = (source.width - width) // 2, (source.height - height) // 2
    return _raster(source.crop((x, y, x + width, y + height)), kind)


def _case(key, goal, labels, delivery, expected):
    steps = labels.split()
    return {
        "id": key,
        "goal": goal,
        "fixture": {"version": 1, "source": steps[0], "inputs": list(_PAGES["source"])},
        "steps": steps,
        "targets": [_BINDINGS[label][1] for label in steps],
        "expected": {"delivery": delivery, "originals_intact": True, **expected},
    }


# Oracles are specified apart from the control bindings. For tables these are the
# actual expected rows, including order and repetitions, never a click count.
CASES = [
    _case(
        "poster-press",
        "Rotate the poster 90 degrees clockwise, centre an 80 by 128 crop and zip the PNG.",
        "Poster Clockwise Portrait Portable Archive",
        "zip",
        _reference(5, Image.Transpose.ROTATE_270, 80, 128, "PNG"),
    ),
    _case(
        "map-banner",
        "Correct a horizontally mirrored map and save a 144 by 72 banner as BMP.",
        "Map Mirror Banner Bitmap Save",
        "plain",
        _reference(3, Image.Transpose.FLIP_LEFT_RIGHT, 144, 72, "BMP"),
    ),
    _case(
        "poster-proof",
        "Turn the upside-down poster around and gzip a 96 pixel square TIFF proof.",
        "Poster Inverted Square Tagged Compress",
        "gzip",
        _reference(5, Image.Transpose.ROTATE_180, 96, 96, "TIFF"),
    ),
    _case(
        "map-card",
        "Flip the map vertically and encode the central 128 by 96 PNG card as Base64.",
        "Map Vertical Card Portable Encode",
        "base64",
        _reference(3, Image.Transpose.FLIP_TOP_BOTTOM, 128, 96, "PNG"),
    ),
    _case(
        "stock-volume",
        "Save the three largest stock quantities in ascending numeric order.",
        "Stock Units Numeric Last Save",
        "plain",
        {"lines": ["48", "86", "104"]},
    ),
    _case(
        "repeat-items",
        "Zip an alphabetical report of products that appear more than once in stock.",
        "Stock Product Alphabet Repeated Archive",
        "zip",
        {"lines": ["Cable", "Lamp", "Stand"]},
    ),
    _case(
        "branch-sample",
        "Encode the first three distinct stock regions in alphabetical order as Base64.",
        "Stock Region Distinct First Encode",
        "base64",
        {"lines": ["Bath", "Bern", "Dover"]},
    ),
    _case(
        "north-codes",
        "Restore the northern ledger and gzip its three largest codes in descending order.",
        "Backup North Code Reverse First Compress",
        "gzip",
        {"lines": ["NorthR73", "NorthR56", "NorthR41"]},
    ),
    _case(
        "west-singletons",
        "Restore the western ledger and zip an alphabetical list of products appearing only once.",
        "Backup West Product Alphabet Single Archive",
        "zip",
        {"lines": ["WestCase", "WestTripod"]},
    ),
    _case(
        "east-reorder",
        "Restore the eastern ledger and save its three smallest quantities in increasing order.",
        "Backup East Units Numeric First Save",
        "plain",
        {"lines": ["6", "11", "13"]},
    ),
]


def _mask(state):
    # Reference layout 0. For every hit panel_center independently resolves the
    # active control and projects its current rectangle between two window reads.
    width, height = 480, 296
    return {
        "format": "kb-surface/1",
        "id": "test.desktop." + state,
        "version": 1,
        "flaeche": {"art": "fenster", "id": APP, "name": "Private test panel"},
        "zustand": state,
        "erfasst": "fixture",
        "darstellung": {"breite": width, "hoehe": height, "dpr": 2, "zoom": 1, "bildschirm": None},
        "elemente": [
            {
                "id": state + "-" + label.lower(),
                "art": "knopf",
                "name": label,
                "funktion": "macos." + action,
                "wirkung": "bedienen",
                "relativ": [
                    (16 + 232 * (i % 2)) / width,
                    (104 + 96 * (i // 2)) / height,
                    216 / width,
                    80 / height,
                ],
            }
            for i, (label, action) in enumerate(_PAGES[state].items())
        ],
    }


@lru_cache(maxsize=1)
def _catalog(atlas):
    workspace = tempfile.TemporaryDirectory(prefix="atlas-flow-catalog-")
    root = Path(workspace.name)
    library.add_source(root, atlas / "dist" / "macos")
    search.index(root)
    return workspace


def setup(panel, case, layout, atlas):
    if layout not in (0, 1):
        raise ValueError("unsupported layout")
    assets = _inputs()
    result = panel.request(
        "desktop",
        layout=layout,
        inputs={
            name: base64.b64encode(payload).decode("ascii") for name, payload in assets.items()
        },
    )
    directory = Path(result["directory"])
    if (
        directory.is_symlink()
        or not directory.name.startswith("AtlasDesktop-")
        or directory.parent.resolve() != Path(tempfile.gettempdir()).resolve()
    ):
        raise RuntimeError("Unexpected fixture workspace")
    return {
        "folder": directory,
        "inputs": assets,
        "store": _catalog(Path(atlas).resolve()),
        "masks": {name: _mask(name) for name in _PAGES},
    }


def point(panel, case, ctx, index):
    label = case["steps"][index]
    state, command = _BINDINGS[label]
    app, action = command.split("/")
    # Human-readable English command title scoped to its actual provider. No
    # expected answer, direct identifier dispatch or fallback to a fixed point.
    query = action.replace("-", " ") + " (" + app.removeprefix("macos.") + ")"
    found = search.find(Path(ctx["store"].name), query, app=app, catalog_only=True, limit=2)
    if found["ambiguous"] or not found["results"]:
        return None
    hit = found["results"][0]
    mask = ctx["masks"][state]
    parameter = None
    if sum(e["funktion"] == command for e in mask["elemente"]) > 1:
        parameter = state + "-" + label.lower()
    return panel_center(
        panel, mask, hit["action_id"], prefix=hit["card_id"] + "/", anchor=parameter
    )


def click(panel, case, ctx, index, center):
    if center is None:
        return None
    reply = panel.request("click", center=center)
    if reply["clicks"] != index + 1:
        return None
    return reply["selected"] or None


def result(panel, case, ctx):
    """Read the actual delivery, independently of the button responses and goal."""
    root = ctx["folder"]
    outputs = list((root / "out").iterdir())
    if len(outputs) != 1 or outputs[0].is_symlink() or not outputs[0].is_file():
        return {}
    target = outputs[0]
    payload = target.read_bytes()
    delivery = "plain"
    if target.suffix == ".zip":
        delivery = "zip"
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            files = [
                p
                for p in archive.infolist()
                if not p.is_dir() and not p.filename.startswith("__MACOSX/")
            ]
            if len(files) != 1:
                return {}
            payload = archive.read(files[0])
    elif target.suffix == ".gz":
        delivery = "gzip"
        payload = gzip.decompress(payload)
    elif target.suffix == ".b64":
        delivery = "base64"
        payload = base64.b64decode(b"".join(payload.split()), validate=True)
    if target.name.startswith("Report."):
        observed = {"lines": payload.decode("ascii").splitlines()}
    else:
        with Image.open(io.BytesIO(payload)) as image:
            observed = _raster(image, image.format)
    intact = all((root / name).read_bytes() == data for name, data in ctx["inputs"].items())
    return {"delivery": delivery, "originals_intact": intact, **observed}
