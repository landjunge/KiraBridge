"""What Chrome starts for the extension: speaks its message format on stdin and stdout and
offers the cards on the same private socket as the browser service. Ends when Chrome ends."""

import argparse
import asyncio
import json
import struct
import sys
import threading
from pathlib import Path

from .. import cards, service
from ..kleinanzeigen import Kleinanzeigen
from .tab import ChromeTab, Link


async def serve(home: Path, base: str, incoming, outgoing) -> None:
    loop, gone, guard = asyncio.get_running_loop(), asyncio.Event(), threading.Lock()

    def write(text: str) -> None:
        data = text.encode()
        with guard:
            outgoing.write(struct.pack("=I", len(data)) + data)
            outgoing.flush()

    profile = Kleinanzeigen(base) if base else Kleinanzeigen()
    link = Link(write)
    chrome = ChromeTab(home / "chrome", profile, link)
    desk = cards.Desk(home, profile=profile, browser=chrome)
    jobs = set()

    def received(message: dict) -> None:
        if link.answered(message):
            return
        job = asyncio.create_task(chrome.event(message))
        jobs.add(job)
        job.add_done_callback(jobs.discard)

    def read() -> None:
        try:
            while len(head := incoming.read(4)) == 4:
                size = struct.unpack("=I", head)[0]
                if len(data := incoming.read(size)) != size:
                    break
                loop.call_soon_threadsafe(received, json.loads(data))
        except (OSError, ValueError):
            pass
        loop.call_soon_threadsafe(gone.set)

    write(json.dumps({"hallo": 1}))
    threading.Thread(target=read, daemon=True).start()
    await service.offer(desk, service.socket_path(home, "chrome"), gone, lead=False)


def main() -> None:
    parser = argparse.ArgumentParser(prog="kirabridge.browser.chrome.host")
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--base", default="", help="another address of the site, for tests")
    args, _ = parser.parse_known_args()  # Chrome adds the address of the extension
    args.home.mkdir(parents=True, exist_ok=True, mode=0o700)
    pipe = sys.stdout.buffer
    sys.stdout = sys.stderr  # nothing else may write into the message stream
    asyncio.run(serve(args.home, args.base, sys.stdin.buffer, pipe))


if __name__ == "__main__":
    main()
