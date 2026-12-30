#!/bin/sh
# Isolated Linux userspaces. No host packages or installer guard changes.
set -eu
umask 077

[ "$(uname -s)-$(uname -m)" = Linux-x86_64 ] || {
  echo 'This helper requires the Linux x86_64 CI host.' >&2; exit 2;
}
[ "$(id -u)" != 0 ] || { echo 'Run this helper as the existing non-root runner.' >&2; exit 2; }
{ [ "$#" = 1 ] || [ "$#" = 2 ]; } || { echo 'Usage: sh scripts/ci_linux_release_smoke.sh ARTIFACT_DIRECTORY [ubuntu|debian]' >&2; exit 2; }
command -v docker >/dev/null || { echo 'Existing Docker access is required.' >&2; exit 2; }

case "${2-ubuntu}" in
  ubuntu)
    base_image='ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac'
    userland=ubuntu:24.04
    suffix=''
    ;;
  debian)
    base_image='debian:13-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979'
    userland=debian:13
    suffix=-debian13
    ;;
  *) echo 'Unsupported smoke userspace.' >&2; exit 2 ;;
esac
digest=${base_image##*@sha256:}
[ "${#digest}" = 64 ] || { echo 'Invalid base digest.' >&2; exit 2; }
case "$digest" in *[!0-9a-f]*) echo 'Invalid base digest.' >&2; exit 2 ;; esac

repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd -P)
artifacts=$(CDPATH='' cd -- "$1" && pwd -P)
scratch_parent=$(CDPATH='' cd -- "${TMPDIR:-$artifacts}" && pwd -P)
case "$repo$artifacts$scratch_parent" in
  *','*|*'
'*) echo 'Docker bind paths must not contain commas or newlines.' >&2; exit 2 ;;
esac
evidence="$artifacts/smoke-linux-server-Linux-x86_64${suffix}.json"
environment_evidence="$artifacts/smoke-container-Linux-x86_64${suffix}.json"
[ ! -e "$evidence" ] && [ ! -L "$evidence" ] \
  && [ ! -e "$environment_evidence" ] && [ ! -L "$environment_evidence" ] || {
  echo 'Existing smoke evidence is preserved; use fresh candidate artifacts.' >&2; exit 2;
}

for wheel in "$artifacts"/*.whl; do
  if [ -e "$wheel" ] || [ -L "$wheel" ]; then
    echo 'Host wheel in server output.' >&2; exit 2
  fi
done

scratch_fs=$(findmnt -n -o FSTYPE --target "$scratch_parent")
case "$scratch_fs" in
  tmpfs|ramfs|devtmpfs|hugetlbfs)
    echo 'Set TMPDIR to disk-backed storage for Linux release smoke.' >&2
    exit 2
    ;;
esac
scratch=$(mktemp -d "$scratch_parent/kirabridge-linux-smoke.XXXXXXXX")
mkdir "$scratch/evidence"
nonce=${scratch##*.}
image="kirabridge-linux-smoke:$nonce-$$"
cleanup() {
  result=$?
  cleanup_failed=0
  trap - EXIT HUP INT TERM
  if [ -f "$scratch/container.cid" ]; then
    cid=$(cat "$scratch/container.cid")
    if [ "$(docker inspect --format '{{ index .Config.Labels "io.kirabridge.smoke" }}' "$cid" 2>/dev/null || true)" = "$nonce" ]; then
      docker rm -f "$cid" >/dev/null || { echo 'Owned smoke container cleanup failed.' >&2; cleanup_failed=1; }
    else
      echo 'Cannot verify ownership/removal of the smoke container.' >&2
      cleanup_failed=1
    fi
  fi
  if [ "$(docker image inspect --format '{{ index .Config.Labels "io.kirabridge.smoke" }}' "$image" 2>/dev/null || true)" = "$nonce" ]; then
    docker image rm "$image" >/dev/null || { echo 'Owned smoke image cleanup failed.' >&2; cleanup_failed=1; }
  elif [ "${image_built:-no}" = yes ]; then
    echo 'Cannot verify ownership/removal of the smoke image.' >&2
    cleanup_failed=1
  fi
  if [ "$cleanup_failed" = 0 ]; then
    rm -rf "$scratch"
  else
    echo "Cleanup not confirmed; retained own diagnostic directory: $scratch" >&2
    [ "$result" != 0 ] || result=1
  fi
  exit "$result"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

docker build --build-arg "SMOKE_IMAGE=$base_image" \
  --build-arg "RUNNER_UID=$(id -u)" --build-arg "RUNNER_GID=$(id -g)" \
  --label "io.kirabridge.smoke=$nonce" --tag "$image" "$repo/.github/linux-smoke"
image_built=yes

proof_code='import json, os, platform
from pathlib import Path
info = platform.freedesktop_os_release()
assert (info["ID"], info["VERSION_ID"]) == tuple(os.environ["KB_USERLAND"].split(":"))
assert os.getuid() != 0 and platform.machine() == "x86_64"
path = Path("/tmp/artifacts/smoke-linux-server-Linux-x86_64.json")
evidence = json.loads(path.read_text())
evidence["ci_container"] = {
    "userspace": info["ID"].capitalize() + " " + info["VERSION_ID"], "uid": os.getuid(), "nonroot": True,
    "architecture": platform.machine(),
    "base_image": os.environ["KIRABRIDGE_SMOKE_IMAGE"],
    "kernel_scope": "shared host kernel; no native kernel or macOS acceptance",
}
path.write_text(json.dumps(evidence, indent=2) + "\n")
Path("/output/smoke-container-Linux-x86_64.json").write_text(
    json.dumps(evidence["ci_container"], indent=2) + "\n")
print(json.dumps({"container_environment": evidence["ci_container"]}, indent=2))'

preflight_code='import json, os, platform
info = platform.freedesktop_os_release()
assert (info["ID"], info["VERSION_ID"]) == tuple(os.environ["KB_USERLAND"].split(":"))
assert os.getuid() != 0
assert not (os.statvfs("/tmp").f_flag & os.ST_NOEXEC)
print(json.dumps({"preflight": os.environ["KB_USERLAND"], "uid": os.getuid(), "runtime_tmp_exec": True}))'

# Read-only inputs, isolated writable tmpfs, default bridge networking for pinned
# downloads. No Docker socket, host network, privileges or production directories.
docker run --cidfile "$scratch/container.cid" --name "kirabridge-smoke-$nonce-$$" \
  --label "io.kirabridge.smoke=$nonce" --user "$(id -u):$(id -g)" \
  --read-only --cap-drop ALL --security-opt no-new-privileges \
  --cpus 2 --memory 3g --memory-swap 3g --pids-limit 256 \
  --tmpfs /tmp:rw,exec,nosuid,nodev,size=2g,mode=1777 \
  --mount "type=bind,src=$repo/scripts/release_smoke.py,dst=/source/release_smoke.py,readonly" \
  --mount "type=bind,src=$artifacts,dst=/input-artifacts,readonly" \
  --mount "type=bind,src=$scratch/evidence,dst=/output" \
  --env "KB_USERLAND=$userland" --env "KIRABRIDGE_SMOKE_IMAGE=$base_image" --env PYTHONDONTWRITEBYTECODE=1 \
  --env UV_CACHE_DIR=/tmp/uv-cache --env UV_PYTHON_INSTALL_DIR=/tmp/uv-python --env TMPDIR=/tmp \
  "$image" sh -eu -c '
    export HOME=/tmp/smoke-home
    mkdir -m 700 "$HOME"
    python3 -c "$2"
    mkdir -p /tmp/artifacts
    cp /input-artifacts/*.tar.gz /input-artifacts/*.tar.gz.sha256 \
      /input-artifacts/SHA256SUMS /input-artifacts/LICENSE /tmp/artifacts/
    python3 /source/release_smoke.py /tmp/artifacts --target linux-server
    python3 -c "$1"
    cp /tmp/artifacts/smoke-linux-server-Linux-x86_64.json /output/
  ' sh "$proof_code" "$preflight_code"
# Copy only successful evidence before cleanup; tmpfs is removed on container exit.
cp "$scratch/evidence/smoke-linux-server-Linux-x86_64.json" "$evidence"
cp "$scratch/evidence/smoke-container-Linux-x86_64.json" "$environment_evidence"
echo "$userland userland smoke passed on the shared Linux host kernel."
