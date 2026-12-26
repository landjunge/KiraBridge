"""The one bid at the right moment, and the practice auction it is tried on.

A bid is binding, so everything here errs towards not bidding: one attempt per order, never above
the limit, nothing when anything is unclear. An order is taken under a lock before anything is
done, so two timers, a crash or a late change cannot make it act twice.

Only the practice auction is bid on. For a real one the person is reminded in time and bids
themselves: eBay's help allows sniping software, but its rules for automated access forbid robots
without its express permission."""

import argparse
import asyncio
import contextlib
import os
import re
import subprocess
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .store import Refused, Shelf

OPEN = ("geplant", "laeuft", "geboten")
STEPS = (  # eBay's increments in cents: below this price, this much more
    (5000, 50),
    (50000, 100),
    (100000, 500),
    (500000, 1000),
)
PULSE = 15  # a timer that has not written for so long is gone


def cents(value, name: str = "Betrag") -> int:
    """25,50 € or 1.250 or 25.5 in cents. Refuses what could be read in two ways."""
    text = re.sub(r"\s|€|EUR", "", str(value), flags=re.IGNORECASE)
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d{1,2})?", text):
        text = text.replace(".", "")
    try:
        if not re.fullmatch(r"\d+([.,]\d{1,2})?", text):
            raise InvalidOperation
        return int(Decimal(text.replace(",", ".")) * 100)
    except InvalidOperation:
        raise Refused(
            "betrag_unklar", f"{name} „{value}“ ist nicht eindeutig. In Euro wie 25,50 angeben."
        ) from None


def money(amount: int) -> str:
    whole = f"{amount // 100:,}".replace(",", ".")
    return f"{whole},{amount % 100:02d} €"


def step(price: int) -> int:
    return next((more for below, more in STEPS if price < below), 5000)


def clock(moment: float) -> str:
    return time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(moment))


@contextlib.contextmanager
def locked(folder: Path, patience: float = 10):
    """One writer at a time across processes. A lock left by a crash is taken over."""
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock, until = folder / "ebay-gebote.sperre", time.monotonic() + patience
    while True:
        try:
            lock.mkdir()
            break
        except (FileExistsError, PermissionError):
            with contextlib.suppress(OSError):
                if time.time() - lock.stat().st_mtime > 2 * patience:
                    lock.rmdir()
                    continue
            if time.monotonic() > until:
                raise Refused(
                    "beschaeftigt", "Der Gebotsspeicher ist belegt. Gleich noch einmal."
                ) from None
            time.sleep(0.02)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            lock.rmdir()


def orders(folder: Path) -> Shelf:
    return Shelf(folder, "ebay-gebote", "b")


class Practice:
    """An auction that exists only on this computer, with eBay's rule: the highest limit leads and
    pays one step more than the second highest."""

    def __init__(self, folder: Path, key: str):
        self.folder, self.key, self.shelf = folder, key, Shelf(folder, "ebay-uebungen", "u")

    @staticmethod
    def start(folder: Path, *, seconds: float, price: int, shipping: int, rival: int) -> dict:
        begin = time.time()
        with locked(folder):
            return Shelf(folder, "ebay-uebungen", "u").add(
                {
                    "ende": begin + seconds,
                    "waehrung": "EUR",
                    "startpreis": price,
                    "versand": shipping,
                    "angemeldet": True,
                    "gebote": [{"wer": "andere", "limit": rival, "um": begin}] if rival else [],
                }
            )

    def look(self) -> dict:
        item = self.shelf.get(self.key)
        ranked = sorted(item["gebote"], key=lambda b: (-b["limit"], b["um"]))
        price = item["startpreis"]
        if len(ranked) > 1:
            price = min(ranked[0]["limit"], ranked[1]["limit"] + step(ranked[1]["limit"]))
        return {
            "artikel": self.key,
            "waehrung": item["waehrung"],
            "versand": item["versand"],
            "ende": item["ende"],
            "jetzt": time.time(),
            "angemeldet": item["angemeldet"],
            "preis": price,
            "mindestens": price + step(price) if ranked else price,
            "eigenes": max((b["limit"] for b in ranked if b["wer"] == "ich"), default=0),
            "fuehrt": bool(ranked) and ranked[0]["wer"] == "ich",
        }

    def bid(self, limit: int) -> None:
        with locked(self.folder):
            item = self.shelf.get(self.key)
            if time.time() >= item["ende"]:
                raise Refused("beendet", "Die Auktion ist zu Ende.")
            bids = [*item["gebote"], {"wer": "ich", "limit": limit, "um": time.time()}]
            self.shelf.change(self.key, gebote=bids)


def objection(order: dict, seen: dict) -> tuple[str, str] | None:
    """Why not to bid, or None. Looked at right before the one attempt."""
    if seen["artikel"] != order["artikel"]:
        return "anderer_artikel", "Es ist ein anderer Artikel."
    if not seen["angemeldet"]:
        return "nicht_angemeldet", "Die Sitzung ist abgemeldet."
    if seen["jetzt"] >= seen["ende"]:
        return "beendet", "Die Auktion ist schon zu Ende."
    if abs(seen["ende"] - order["ende"]) > 5:
        return "ende_geaendert", "Das Auktionsende stimmt nicht mehr mit dem Auftrag überein."
    if seen["waehrung"] != order["waehrung"]:
        return "andere_waehrung", "Die Auktion läuft in einer anderen Währung."
    if seen["versand"] != order["versand"]:
        return "versand_geaendert", "Die Versandkosten haben sich geändert."
    if seen["eigenes"]:
        return "schon_geboten", "Es gibt schon ein eigenes Gebot."
    if seen["mindestens"] > order["limit"]:
        return "limit_erreicht", "Das nächste Gebot läge über dem Limit."
    return None


def settle(folder: Path, key: str, state: str, reason: str = "", **more) -> dict:
    with locked(folder):
        return orders(folder).change(key, zustand=state, grund=reason, **more)


def take(folder: Path, key: str) -> dict | None:
    """The order, if it is still wanted and nobody has begun it. From here on it is begun."""
    with locked(folder):
        order = orders(folder).get(key)
        if order["zustand"] != "geplant" or order["faellig"] > time.time():
            return None
        return orders(folder).change(key, zustand="laeuft")


def bid_once(folder: Path, order: dict, auction) -> dict:
    key = order["id"]
    try:
        seen = auction.look()
    except Exception as exc:
        return settle(folder, key, "abgebrochen", f"Auktion nicht lesbar: {exc}"[:200])
    if why := objection(order, seen):
        return settle(folder, key, "abgebrochen", why[1], ursache=why[0])
    trouble = ""
    try:
        auction.bid(order["limit"])
    except Refused as exc:
        return settle(folder, key, "abgebrochen", exc.message, ursache=exc.code)
    except Exception as exc:
        trouble = str(exc)[:200]
    # Whatever the attempt said, only what the auction shows counts. There is no second attempt.
    with contextlib.suppress(Exception):
        if auction.look()["eigenes"] == order["limit"]:
            return settle(folder, key, "geboten", geboten_um=time.time())
    return settle(
        folder, key, "unbestaetigt", f"Ausgang unklar, nicht wiederholt. {trouble}".strip()
    )


def close(folder: Path, order: dict, auction) -> dict:
    seen = auction.look()
    if seen["fuehrt"]:
        return settle(folder, order["id"], "gewonnen", endpreis=seen["preis"])
    return settle(folder, order["id"], "ueberboten", "Jemand hat mehr geboten.")


def remind(folder: Path, order: dict, *, open_link, copy, notify) -> dict:
    """For a real auction: everything is laid out, the person bids."""
    if time.time() >= order["ende"]:
        return settle(folder, order["id"], "verpasst", "Der Rechner war zum Zeitpunkt aus.")
    limit = money(order["limit"])
    problems = []
    try:
        open_link(order["link"])
    except Refused as exc:
        problems.append(exc.message)
    if not copy(limit.removesuffix(" €").replace(".", "")):
        problems.append("Das Limit liegt nicht in der Zwischenablage.")
    left = max(0, round(order["ende"] - time.time()))
    if not notify("eBay: jetzt bieten", f"Noch {left} s. Dein Limit: {limit}. {order['name']}"):
        problems.append("Die Mitteilung kam nicht an.")
    return settle(folder, order["id"], "erinnert", " ".join(problems))


def tick(folder: Path, *, open_link, copy, notify) -> float | None:
    """Does what is due. Returns the next moment to look again, None when nothing is left."""
    upcoming = []
    for order in orders(folder).all():
        now = time.time()
        if order["zustand"] == "geplant":
            if order["faellig"] > now:
                upcoming.append(order["faellig"])
            elif taken := take(folder, order["id"]):
                if order["art"] == "uebung":
                    order = bid_once(folder, taken, Practice(folder, order["artikel"]))
                else:
                    remind(folder, taken, open_link=open_link, copy=copy, notify=notify)
        if order["zustand"] == "geboten":
            if order["ende"] > time.time():
                upcoming.append(order["ende"])
            else:
                done = close(folder, order, Practice(folder, order["artikel"]))
                notify("eBay-Übung", f"{done['name']}: {done['zustand']}")
    return min(upcoming, default=None)


def alive(folder: Path) -> bool:
    try:
        return time.time() - (folder / "ebay-zeitgeber").stat().st_mtime < PULSE
    except OSError:
        return False


def wind_up(folder: Path) -> None:
    """Starts the timer unless one is running. Two at once would do no harm, see ``take``."""
    if alive(folder):
        return
    from .service import INTERPRETER

    with open(folder / "ebay-zeitgeber.log", "ab") as log:
        subprocess.Popen(
            [
                os.environ.get(INTERPRETER) or sys.executable,
                "-m",
                "kirabridge.browser.bidding",
                "--home",
                str(folder),
            ],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            start_new_session=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        )
    until = time.monotonic() + 10
    while not alive(folder):
        if time.monotonic() > until:
            raise Refused("zeitgeber_fehlt", "Der Zeitgeber startet nicht. Nichts ist geplant.")
        time.sleep(0.05)


async def keep_time(folder: Path, **ways) -> None:
    pulse = folder / "ebay-zeitgeber"
    try:
        while True:
            pulse.touch()
            following = await asyncio.to_thread(tick, folder, **ways)
            if following is None:
                # Whoever adds an order writes it first and then looks for this file.
                pulse.unlink(missing_ok=True)
                if not any(o["zustand"] in ("geplant", "geboten") for o in orders(folder).all()):
                    return
                continue
            # Short naps: the clock may be set and the computer may sleep in between.
            await asyncio.sleep(min(1, max(0.02, following - time.time())))
    finally:
        pulse.unlink(missing_ok=True)


def main() -> None:
    from .cards import notification
    from .handover import copy, open_link

    parser = argparse.ArgumentParser(prog="kirabridge.browser.bidding")
    parser.add_argument("--home", type=Path, required=True)
    home = parser.parse_args().home
    asyncio.run(keep_time(home, open_link=open_link, copy=copy, notify=notification))


if __name__ == "__main__":
    main()
