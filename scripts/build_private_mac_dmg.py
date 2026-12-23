"""Private, double-click Mac installer image. Never put an installer over the app."""

import argparse
import hashlib
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from build_installer_app import build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--cpu", required=True, choices=["arm64", "x86_64"])
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    image = args.out.absolute()
    if image.exists() or image.is_symlink() or image.suffix != ".dmg":
        parser.error("New DMG path required")
    with TemporaryDirectory(dir=image.parent) as tmp:
        stage = Path(tmp) / "image"
        stage.mkdir(mode=0o755)
        app = stage / "KiraBridge installieren.app"
        print(build(app, args.archive.absolute(), args.cpu), flush=True)
        subprocess.run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                "KiraBridge " + args.cpu,
                "-srcfolder",
                stage,
                "-fs",
                "HFS+",
                "-format",
                "UDZO",
                image,
            ],
            check=True,
            timeout=300,
        )
    subprocess.run(["/usr/bin/hdiutil", "verify", image], check=True, timeout=120)
    print(hashlib.sha256(image.read_bytes()).hexdigest(), image.name)


if __name__ == "__main__":
    main()
