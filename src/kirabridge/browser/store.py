"""What the browser cards keep between calls: drafts, replies, searches, finds. One JSON file per
kind in the private data folder, written whole, so that a crash leaves the old or the new file."""

import contextlib
import json
import os
import re
import tempfile
import time
import unicodedata
from pathlib import Path


class Refused(Exception):
    """Nothing was done. ``code`` is for programs, the text says what to do next."""

    def __init__(self, code: str, message: str, **more):
        super().__init__(message)
        self.code, self.message, self.more = code, message, more

    def reply(self) -> dict:
        return {"ok": False, "fehler": self.code, "hinweis": self.message, **self.more}


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def fold(text) -> str:
    text = unicodedata.normalize("NFKD", str(text).casefold().replace("ß", "ss"))
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


class Shelf:
    """Records of one kind, each with an id a person can read: e1, e2."""

    def __init__(self, folder: Path, name: str, letter: str):
        self.path, self.letter = folder / f"{name}.json", letter

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text("utf-8"))
        except FileNotFoundError:
            return {"next": 1, "items": {}}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handle, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".neu-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(data, file, ensure_ascii=False, indent=1)
                file.flush()
                os.fsync(file.fileno())
            for attempt in range(40):
                try:
                    os.replace(temporary, self.path)
                    break
                except PermissionError:
                    # Windows: somebody, often the virus scanner, is just reading it.
                    if os.name != "nt" or attempt == 39:
                        raise
                    time.sleep(0.05)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary)
            raise

    def all(self) -> list[dict]:
        return list(self._load()["items"].values())

    def get(self, key: str) -> dict:
        items = self._load()["items"]
        if key in items:
            return items[key]
        raise Refused("nicht_gefunden", f"{key} gibt es nicht.", vorhanden=list(items)[-20:])

    def add(self, record: dict) -> dict:
        data = self._load()
        key = f"{self.letter}{data['next']}"
        data["next"] += 1
        data["items"][key] = {"id": key, **record, "stand": 1, "angelegt": now()}
        self._save(data)
        return data["items"][key]

    def change(self, key: str, **values) -> dict:
        self.get(key)
        data = self._load()
        item = data["items"][key]
        item.update(values, stand=item["stand"] + 1, geaendert=now())
        self._save(data)
        return item

    def remove(self, key: str) -> dict:
        item = self.get(key)
        data = self._load()
        del data["items"][key]
        self._save(data)
        return item


def euros(value) -> int | None:
    """Whole euros from 1200, "1.200 €", "1.200,50 VB"; None when there is no number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return round(value)
    found = re.search(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?", str(value or ""))
    return round(float(found[0].replace(".", "").replace(",", "."))) if found else None
