"""Finder entry point, exercised only with a stub installer."""

import importlib.util
import io
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
START = ROOT / "scripts/start-macos.command"


def test_archive_modes():
    spec = importlib.util.spec_from_file_location("mac_archive", ROOT / "scripts/build_release.py")
    build_release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build_release)
    modes = {"native/example": 0o755}
    files = {"KiraBridge.command": START.read_bytes(), "install.sh": b"", "native/example": b""}
    with tarfile.open(fileobj=io.BytesIO(), mode="w") as archive:
        build_release.write_macos_files(archive, files, modes)
        assert archive.getmember("KiraBridge/KiraBridge.command").mode == 0o755
        assert archive.getmember("KiraBridge/install.sh").mode == 0o644
        assert archive.getmember("KiraBridge/native/example").mode == 0o755
        assert modes == {"native/example": 0o755}


@pytest.mark.parametrize(
    "language,answer,accepted",
    [
        ("de", "j", True),
        ("en", "y", True),
        ("de", "", False),
        ("en", "no", False),
        ("de", "--yes", False),
        ("en", None, False),
    ],
)
def test_finder_launch(tmp_path, language, answer, accepted):
    folder = tmp_path / "Mac Test ü"
    folder.mkdir()
    for name in ("uv", "python3.11"):
        (tmp_path / name).symlink_to("/bin/sh")
    launcher = folder / "KiraBridge.command"
    launcher.write_bytes(START.read_bytes())
    launcher.chmod(0o755)
    (folder / "release.json").write_text("{}")
    (folder / "install.sh").write_text('echo "$@" >> called\nexit 17\n')
    result = subprocess.run(
        [str(launcher)],
        cwd=tmp_path,
        input=answer + "\n" if answer is not None else "",
        env={
            "PATH": f"{tmp_path}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "LANG": language,
            "LC_ALL": "C.UTF-8",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == (17 if accepted else 0), result.stderr
    log = folder / "called"
    if accepted:
        assert log.read_text() == f"--desktop --require-visible-terminal --language {language}\n"
    else:
        assert not log.exists()


@pytest.mark.parametrize("language", ["de", "en"])
@pytest.mark.parametrize("missing", ["install.sh", "release.json", "python3.11", "uv"])
def test_missing_item_before_prompt(tmp_path, language, missing):
    # Isolate the fixture from tools installed on the developer's machine.
    launcher = tmp_path / "KiraBridge.command"
    source = START.read_text().replace("/opt/homebrew/bin:/usr/local/bin:", "")
    launcher.write_text(source)
    (tmp_path / "dirname").symlink_to("/usr/bin/dirname")
    for item in ("install.sh", "release.json", "python3.11", "uv"):
        if item != missing:
            (tmp_path / item).symlink_to("/bin/sh")
    result = subprocess.run(
        ["/bin/sh", str(launcher)],
        input="j\n",
        env={"PATH": str(tmp_path), "HOME": str(tmp_path), "LANG": language},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert not result.stdout
    assert {"python3.11": "Python 3.11", "uv": "uv 0.11.6"}.get(missing, missing) in result.stderr
    assert (
        "Bitte" if language == "de" else ("Extract", "Please")[missing in ("python3.11", "uv")]
    ) in result.stderr
