"""What a card gives into the person's hands: a link in their own Chrome, a text on the clipboard.
KiraBridge neither sees nor touches the page that opens."""

import contextlib
import shutil
import subprocess
import sys

from .store import Refused

START_SECONDS = 5  # a Chrome still running after this has taken the link


def open_link(link: str) -> None:
    """A click on a link, as from a mail: in the person's Chrome, with their own sign-in."""
    from .service import chrome_command

    try:
        started = subprocess.Popen(
            [*chrome_command(), link],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise Refused("chrome_fehlt", "Google Chrome ließ sich nicht starten.") from exc
    try:
        failed = started.wait(START_SECONDS)
    except subprocess.TimeoutExpired:
        return  # Linux: this is the Chrome the person now uses. It must go on running.
    if failed:
        raise Refused("chrome_fehlt", "Google Chrome hat den Link nicht angenommen.")


def copy(text: str) -> bool:
    """Puts the text on the clipboard. False when this system has no program for it."""
    if sys.platform == "darwin":
        command, data = ["/usr/bin/pbcopy"], text.encode()
    elif sys.platform == "win32":
        command, data = ["clip.exe"], b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le")
    elif shutil.which("wl-copy"):
        command, data = ["wl-copy"], text.encode()
    elif shutil.which("xclip"):
        command, data = ["xclip", "-selection", "clipboard"], text.encode()
    else:
        return False
    # Without LANG a program started by the system would take the letters for MacRoman.
    env = {"LC_CTYPE": "UTF-8"} if sys.platform == "darwin" else None
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        # wl-copy and xclip stay behind to serve the clipboard, so their output is not awaited.
        done = subprocess.run(
            command,
            input=data,
            timeout=10,
            env=env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return done.returncode == 0
    return False
