"""Drafts of ads: checked, kept locally and shown as a preview before anything reaches the site."""

import asyncio
import base64
import hashlib
import html
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .store import Refused, euros, fold

KINDS = ("Angebot", "Gesuch")
PRICES = ("Festpreis", "VB", "Zu verschenken")
CONDITIONS = ("Neu", "Sehr Gut", "Gut", "In Ordnung", "Defekt")
SHIPPING = ("Versand möglich", "Nur Abholung")
TITLE_LIMIT, TEXT_LIMIT, PHOTO_LIMIT = 65, 4000, 20
PICTURES = (".jpg", ".jpeg", ".png", ".webp", ".heic")
FIELDS = {
    "titel": str,
    "beschreibung": str,
    "kategorie": str,
    "zustand": CONDITIONS,
    "preis": int,
    "preisart": PRICES,
    "plz": str,
    "ort": str,
    "versand": SHIPPING,
    "art": KINDS,
    "fotos": list,
}
NEEDED = ("titel", "beschreibung", "kategorie", "preisart", "plz")


def choice(name: str, value, allowed) -> str:
    known = {fold(a): a for a in allowed}
    known |= {
        "verhandlungsbasis": "VB",
        "geschenkt": "Zu verschenken",
        "abholung": "Nur Abholung",
        "versand": "Versand möglich",
        "biete": "Angebot",
        "suche": "Gesuch",
    }
    found = known.get(fold(value))
    if found not in allowed:
        raise Refused("wert_unbekannt", f"{name}: '{value}' geht nicht.", moeglich=list(allowed))
    return found


def cleaned(values: dict, allowed_path=None) -> dict:
    """Only known fields, in one spelling. Refuses instead of guessing."""
    result = {}
    for name, value in values.items():
        if name not in FIELDS:
            raise Refused("feld_unbekannt", f"'{name}' gibt es nicht.", moeglich=list(FIELDS))
        kind = FIELDS[name]
        if value in (None, "") and name != "fotos":
            result[name] = None
        elif isinstance(kind, tuple):
            result[name] = choice(name, value, kind)
        elif name == "preis":
            if (amount := euros(value)) is None or not 0 <= amount <= 10_000_000:
                raise Refused("wert_unbekannt", f"preis: '{value}' ist kein Betrag in Euro.")
            result[name] = amount
        elif name == "plz":
            if not re.fullmatch(r"\d{5}", str(value).strip()):
                raise Refused("wert_unbekannt", "plz: fünf Ziffern.")
            result[name] = str(value).strip()
        elif name == "fotos":
            result[name] = photos(value or [], allowed_path)
        else:
            result[name] = str(value).strip()
    if len(result.get("titel") or "") > TITLE_LIMIT:
        raise Refused(
            "zu_lang", f"titel: höchstens {TITLE_LIMIT} Zeichen, das sind {len(result['titel'])}."
        )
    if len(result.get("beschreibung") or "") > TEXT_LIMIT:
        raise Refused("zu_lang", f"beschreibung: höchstens {TEXT_LIMIT} Zeichen.")
    return result


def photos(paths, allowed_path=None) -> list[str]:
    """Files in the given order; a folder stands for the pictures in it, by name."""
    if isinstance(paths, str):
        paths = [p for p in paths.splitlines() if p.strip()]
    found = []
    for given in paths:
        path = Path(str(given).strip()).expanduser()
        if not path.is_absolute():
            raise Refused("foto_fehlt", f"Ganzer Pfad nötig: {given}")
        if allowed_path:
            allowed_path(path)
        inside = sorted(path.iterdir()) if path.is_dir() else [path]
        pictures = [p for p in inside if p.suffix.lower() in PICTURES and p.is_file()]
        if not pictures:
            raise Refused("foto_fehlt", f"Kein Foto gefunden: {given}")
        found += [str(p) for p in pictures if str(p) not in found]
    if len(found) > PHOTO_LIMIT:
        raise Refused("zu_viele_fotos", f"Höchstens {PHOTO_LIMIT}, das sind {len(found)}.")
    return found


def check(draft: dict) -> dict:
    """{fehlt, hinweise}: what the form needs and what makes a better ad."""
    missing = [f for f in NEEDED if not draft.get(f)]
    if draft.get("preisart") != "Zu verschenken" and draft.get("preis") is None:
        missing.append("preis")
    gone = [p for p in draft.get("fotos") or [] if not Path(p).is_file()]
    text, hints = draft.get("beschreibung") or "", []
    if not draft.get("fotos"):
        hints.append("Ohne Foto: Fotos ergänzen.")
    if gone:
        missing.append("fotos")
        hints.append(f"{len(gone)} Fotos liegen nicht mehr am angegebenen Ort.")
    if not draft.get("zustand"):
        hints.append("Zustand fehlt; viele Kategorien verlangen ihn.")
    if not draft.get("versand"):
        hints.append("Versand oder Abholung ist nicht festgelegt.")
    if text and len(text) < 80:
        hints.append("Beschreibung ist sehr kurz: Maße, Alter, Mängel, Zubehör nennen.")
    if len(draft.get("titel") or "") < 15:
        hints.append("Titel ist kurz: Marke, Modell und Größe helfen beim Finden.")
    if re.search(r"(?:\+49|\b0)[\d /-]{8,}|[\w.]+@[\w.]+\.\w+", text):
        hints.append("Telefonnummer oder E-Mail steht öffentlich im Text.")
    return {"fehlt": missing, "hinweise": hints}


def summary(draft: dict) -> dict:
    keep = ("id", "titel", "preis", "preisart", "zustand", "status", "stand", "anzeige", "ergebnis")
    return {
        **{k: draft[k] for k in keep if draft.get(k) is not None},
        "fotos": len(draft.get("fotos") or []),
        "fehlt": check(draft)["fehlt"],
    }


def digest(draft: dict) -> str:
    return hashlib.sha256(repr([(f, draft.get(f)) for f in FIELDS]).encode()).hexdigest()[:16]


def price(draft: dict) -> str:
    if draft.get("preisart") == "Zu verschenken":
        return "Zu verschenken"
    amount = f"{draft.get('preis') or 0:,} €".replace(",", ".")
    return amount + (" VB" if draft.get("preisart") == "VB" else "")


def body(draft: dict, pictures: list[Path]) -> str:
    """The ad as a person would see it, for the preview and the release page."""
    images = "".join(
        f'<img src="data:image/jpeg;base64,{base64.b64encode(p.read_bytes()).decode()}">'
        for p in pictures
    )
    facts = [
        ("Art", draft.get("art") or "Angebot"),
        ("Kategorie", draft.get("kategorie")),
        ("Zustand", draft.get("zustand")),
        ("Versand", draft.get("versand")),
        ("Ort", " ".join(filter(None, (draft.get("plz"), draft.get("ort"))))),
        ("Fotos", len(pictures)),
    ]
    state = check(draft)
    notes = [f"Fehlt noch: {', '.join(state['fehlt'])}"] if state["fehlt"] else []
    warn = "".join(f'<div class="w">{html.escape(n)}</div>' for n in notes + state["hinweise"])
    return (
        f"<h2>{html.escape(draft.get('titel') or '(ohne Titel)')}</h2>"
        f'<div class="p">{html.escape(price(draft))}</div><div class="f">{images}</div><dl>'
        + "".join(f"<dt>{k}</dt><dd>{html.escape(str(v or '–'))}</dd>" for k, v in facts)
        + f'</dl><div class="t">{html.escape(draft.get("beschreibung") or "")}</div>{warn}'
    )


SHRINK = """async ([data, type]) => {
  const blob = await (await fetch('data:' + type + ';base64,' + data)).blob()
  const image = await createImageBitmap(blob, {imageOrientation: 'from-image'})
  const scale = Math.min(1, 2000 / Math.max(image.width, image.height))
  const canvas = document.createElement('canvas')
  canvas.width = Math.round(image.width * scale); canvas.height = Math.round(image.height * scale)
  const paint = canvas.getContext('2d')
  paint.fillStyle = '#fff'; paint.fillRect(0, 0, canvas.width, canvas.height)
  paint.drawImage(image, 0, 0, canvas.width, canvas.height)
  return canvas.toDataURL('image/jpeg', 0.9).split(',')[1]
}"""


def _source(path: Path) -> tuple[bytes, str]:
    if path.suffix.lower() == ".heic":
        if sys.platform != "darwin":
            raise Refused("foto_format", f"HEIC geht hier nicht: {path.name}. Als JPG speichern.")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "foto.jpg"
            subprocess.run(
                ["/usr/bin/sips", "-s", "format", "jpeg", str(path), "--out", str(target)],
                capture_output=True,
                timeout=60,
                check=True,
            )
            return target.read_bytes(), "image/jpeg"
    kind = path.suffix.lower().lstrip(".")
    return path.read_bytes(), "image/" + {"jpg": "jpeg"}.get(kind, kind)


async def ready_photos(draft: dict, folder: Path, browser) -> list[Path]:
    """Copies for upload: turned upright, at most 2000 pixels, without any metadata. A phone
    writes the place into every picture; that must not get into an ad. The originals stay."""
    result, page = [], None
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        for number, name in enumerate(draft.get("fotos") or [], 1):
            source = Path(name)
            if not source.is_file():
                raise Refused("foto_fehlt", f"Foto liegt nicht mehr da: {name}")
            raw = source.stat()
            mark = hashlib.sha256(f"{name}|{raw.st_mtime_ns}|{raw.st_size}".encode()).hexdigest()
            target = folder / f"{mark[:20]}.jpg"
            if not target.exists():
                if page is None:
                    await browser.start()
                    page = await browser.new_page(own=True)
                data, kind = await asyncio.to_thread(_source, source)
                try:
                    small = await page.evaluate(SHRINK, [base64.b64encode(data).decode(), kind])
                except Exception:
                    raise Refused(
                        "foto_format", f"Foto {number} ist nicht lesbar: {source.name}"
                    ) from None
                target.write_bytes(base64.b64decode(small))
            result.append(target)
    finally:
        if page:
            await page.close()
    return result
