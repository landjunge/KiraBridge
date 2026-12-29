"""Audit the entire onedir closure and seal a private, independently reviewable tar file."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path


def check(ok, why):
    if not ok:
        raise ValueError(why)


def machos(package, paths):
    binaries = []
    for path in paths:
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as file:
                magic = file.read(4)
            if magic in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                binaries.append(path)
    check({package / "issue", package / "runtime/operator"} <= set(binaries), "Missing binaries")
    report = subprocess.check_output(["/usr/bin/otool", "-l", *binaries], text=True)
    for path in binaries:
        check(
            report.count(f"\n{path}:\n") + int(report.startswith(f"{path}:\n")) == 1,
            f"Expected a single architecture in {path.name}",
        )
        raw = report.split(f"{path}:\n", 1)[1]
        chunk = re.split(r"\n/[^\n]+:\n", raw, maxsplit=1)[0]
        paths = re.findall(r"^\s*path (.+) \(offset \d+\)$", chunk, re.M)
        local = []
        for value in paths:
            check(value == "@loader_path" or value.startswith("@loader_path/"), value)
            folder = (path.parent / value.replace("@loader_path", ".", 1)).resolve(strict=True)
            check(folder.is_relative_to(package), value)
            local.append(folder)
        # Exclude only the identifier load command. It may use a Python module name.
        chunk = re.sub(r"cmd LC_ID_DYLIB\s+cmdsize \d+\s+name [^\n]+", "", chunk)
        for dep in re.findall(r"^\s*name (.+) \(offset \d+\)$", chunk, re.M):
            if dep.startswith(("/usr/lib/", "/System/Library/")) and ".." not in Path(dep).parts:
                continue
            check(dep.startswith("@rpath/"), dep)
            suffix = dep.removeprefix("@rpath/")
            check(
                any(
                    (folder / suffix).resolve().is_relative_to(package)
                    and (folder / suffix).is_file()
                    for folder in local
                ),
                dep,
            )
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True)
    return len(binaries)


def smoke(root):
    def execute(binary, args, *, data=b"", code=0):
        proc = subprocess.run(
            [root / binary, *args],
            input=data,
            capture_output=True,
            timeout=12,
            env={
                "PYTHONPATH": "/var/empty",
                "PYTHONHOME": "/var/empty",
                "OPENSSL_CONF": "/dev/null",
            },
            cwd="/",
        )
        check(
            proc.returncode == code and not proc.stderr,
            (binary, proc.returncode, proc.stderr[:180]),
        )
        return proc.stdout

    check(
        execute("runtime/operator", ["--offline-import-check"]) == b"offline imports OK\n",
        "imports",
    )
    for args in (["setup"], ["public"], ["issue", "kiros", "fake"], ["issue", "other", "fake"]):
        for binary in ("issue", "runtime/operator"):
            check(not execute(binary, args, code=64), "unexpected output")
    probe = ["-I", "-S", "-c", "never evaluate arbitrary code"]
    execute("runtime/operator", probe, data=b"[[],[]]")
    execute("runtime/operator", probe, data=b'[[],["/bin/test"]]', code=1)


def pack(package):
    check(os.geteuid() != 0, "No privileged builds")
    os.umask(0o077)
    paths = sorted(package.rglob("*"))
    for path in paths:
        if path.is_symlink():
            check(
                not path.readlink().is_absolute()
                and path.resolve(strict=True).is_relative_to(package),
                "external link",
            )
        else:
            check(path.is_dir() or path.is_file() and path.stat().st_nlink == 1, "unexpected file")
    count = machos(package, paths)
    smoke(package)
    archive = package.parent / "issuer.tar"
    with tarfile.open(archive, mode="w") as tar:
        for path in [package, *paths]:
            tar.add(path, arcname=Path("payload") / path.relative_to(package), recursive=False)
    report = {
        "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "mach_o": count,
        "files": sum(p.is_file() for p in paths),
    }
    (archive.parent / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    pack(parser.parse_args().package.resolve(strict=True))
