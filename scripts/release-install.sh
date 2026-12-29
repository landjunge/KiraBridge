#!/bin/sh
# Packaged with pinned source. Never pipe a remote script into a shell.
set -eu
umask 077
language=de
prepare_only=false
assume_yes=false
service=systemd-user
install_dir=
prefix=
config=
launcher=
unit="${HOME}/.config/systemd/user/kirabridge.service"
workspace="${HOME}/workspace/KiraBridge"
port=8765
while [ "$#" -gt 0 ]; do
  case "$1" in
    --language|--service|--install-dir|--prefix|--config|--launcher|--unit|--workspace|--port)
      [ "$#" -ge 2 ] || { printf 'Missing value for %s\n' "$1" >&2; exit 1; } ;;
  esac
  case "$1" in
    --language) language="$2"; shift 2 ;;
    --prepare-only) prepare_only=true; shift ;;
    --yes) assume_yes=true; shift ;;
    --service) service="$2"; shift 2 ;;
    --install-dir) install_dir="$2"; shift 2 ;;
    --prefix) prefix="$2"; shift 2 ;;
    --config) config="$2"; shift 2 ;;
    --launcher) launcher="$2"; shift 2 ;;
    --unit) unit="$2"; shift 2 ;;
    --workspace) workspace="$2"; shift 2 ;;
    --port) port="$2"; shift 2 ;;
    *) printf '%s\n' 'Usage: sh install.sh [--language de|en] [--prepare-only] [--yes] [--service systemd-user|none] [--install-dir PATH] [--prefix PATH] [--config PATH] [--launcher PATH] [--unit PATH] [--workspace PATH] [--port NUMBER]' >&2; exit 1 ;;
  esac
done
case "$language" in de|en) ;; *) exit 1 ;; esac
case "$service" in systemd-user|none) ;; *) exit 1 ;; esac
say() { if [ "$language" = de ]; then printf '%s\n' "$1" >&2; else printf '%s\n' "$2" >&2; fi; }
fail() { say "$1" "$2"; exit 1; }
[ "$(id -u)" != 0 ] || fail 'Bitte als normaler Benutzer starten, ohne sudo.' 'Run as your normal user, without sudo.'
bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
platform="$(uname -s)-$(uname -m)"
[ "$platform" = '@PLATFORM@' ] || fail 'Dieses Paket passt nicht zum Rechner. Passendes Release-Paket wählen.' 'This package does not match your computer. Choose the matching release package.'
case "$platform" in
  Darwin-x86_64|Darwin-arm64) case "$(sw_vers -productVersion)" in 15.*) ;; *) fail 'RC geprüft auf macOS 15.' 'RC tested on macOS 15.' ;; esac ;;
  Linux-x86_64)
    [ -r /etc/os-release ] || fail 'Distribution nicht erkennbar.' 'Cannot identify distribution.'
    distro=$(sed -n 's/^ID=//p' /etc/os-release | tr -d '"')
    distro_version=$(sed -n 's/^VERSION_ID=//p' /etc/os-release | tr -d '"')
    case "$distro:$distro_version" in
      debian:13|ubuntu:24.04) ;;
      *) fail 'Dieses Testpaket unterstützt Debian 13 und Ubuntu 24.04 x86_64.' 'This test package supports Debian 13 and Ubuntu 24.04 x86_64.' ;;
    esac
    if [ "$prepare_only" != true ] && [ "$service" = systemd-user ]; then
      command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1 || fail 'Kein systemd-Benutzermanager. In einer Benutzersitzung starten oder --service none wählen. Linger wird nicht verändert.' 'No systemd user manager. Run in a user session or choose --service none. Linger is not changed.'
    fi ;;
  *) exit 1 ;;
esac
say '=== KiraBridge · @VERSION@ ===' '=== KiraBridge · @VERSION@ ==='
say 'Lizenz: Netzwerkpunkt Personal Use License 1.0 (beiliegende LICENSE). Private nicht geschäftliche Nutzung kostenlos; geschäftlich nur mit gesonderter schriftlicher Erlaubnis. Deutsch ist maßgeblich. Kein OSI-Standard und nicht anwaltlich geprüft.' 'License: Netzwerkpunkt Personal Use License 1.0 (included LICENSE). Private non-business use is free; business use needs separate written permission. German governs. Not an OSI standard or legal review.'
say '[1] Paket prüfen und Voraussetzungen erkennen' '[1] Verify package and detect prerequisites'
if command -v sha256sum >/dev/null 2>&1; then
  checksum() { sha256sum "$@"; }
else
  command -v shasum >/dev/null 2>&1 || fail 'SHA-256-Werkzeug fehlt: shasum oder sha256sum bereitstellen.' 'SHA-256 tool missing: provide shasum or sha256sum.'
  checksum() { shasum -a 256 "$@"; }
fi
(cd "$bundle" && checksum -c SHA256SUMS >/dev/null) || fail 'Paket-Prüfsumme falsch. Originalpaket erneut beziehen.' 'Package checksum mismatch. Obtain the original package again.'
# Human-only, static early banner. Integrity is checked above; absence of a local
# Python only skips decoration, never prerequisites or the actual installation.
if command -v python3 >/dev/null 2>&1; then
  if python3 "$bundle/installer/presentation.py" --bundle "$bundle" --language "$language"; then
    :
  else
    presentation_status=$?
    case "$presentation_status" in 130|143) exit "$presentation_status" ;; esac
  fi
fi
say 'Laufzeit wird nur für deinen Benutzer installiert. Netzwerkdownloads von GitHub/PyPI und ggf. Python sind erforderlich. Keine Administratorrechte; vorhandene Zugänge bleiben erhalten.' 'Runtime is installed for your user only. Network downloads from GitHub/PyPI and possibly Python are needed. No administrator rights; existing credentials are preserved.'
if [ "$assume_yes" != true ]; then
  say 'Fortfahren? [j/N]' 'Continue? [y/N]'
  IFS= read -r answer || exit 1
  case "$answer" in j|J|ja|y|Y|yes) ;; *) exit 0 ;; esac
fi
# Resolve the user profile before creating a runtime, downloading uv or taking a lock.
set -- --service "$service" --language "$language" --plist "$unit"
if [ -n "$prefix" ]; then set -- "$@" --prefix "$prefix" --cache-dir "$prefix/cache"; fi
if [ -n "$config" ]; then set -- "$@" --config "$config"; fi
if [ -n "$launcher" ]; then set -- "$@" --launcher "$launcher"; fi
if [ "$prepare_only" = true ]; then
  install_dir=${install_dir:-"$HOME/.cache/kirabridge-installer/prepared/@SOURCE@"}
elif [ "$platform" = Linux-x86_64 ]; then
  resolved=$(python3 -IB "$bundle/installer/install.py" profile --ref '@SOURCE@' "$@") || fail 'Profilprüfung mit Python 3.11+ fehlgeschlagen.' 'Profile check with Python 3.11+ failed.'
  install_dir=${install_dir:-$resolved}
else
  install_dir=${install_dir:-"$HOME/.local/share/kirabridge/releases/@VERSION@-@SOURCE_SHORT@"}
fi
case "$install_dir" in /*) ;; *) fail 'Installationspfad muss absolut sein.' 'Installation path must be absolute.' ;; esac
[ ! -L "$install_dir" ] || fail 'Symbolischer Installationspfad abgelehnt.' 'Symlink installation path rejected.'
mkdir -p "$(dirname "$install_dir")"
lock="${install_dir}.installer-lock"
mkdir "$lock" 2>/dev/null || fail 'Ein Installer läuft bereits. Zustand prüfen; nicht parallel starten.' 'An installer is already running. Inspect its state; do not run in parallel.'
scratch=$(mktemp -d "${TMPDIR:-/tmp}/kirabridge-install.XXXXXXXX")
trap 'rm -rf "$scratch"; rmdir "$lock"' EXIT HUP INT TERM
uv_bin=$(command -v uv || true)
local_uv_matches() {
  [ -n "$uv_bin" ] || return 1
  if [ "$platform" = Linux-x86_64 ]; then
    # Executable inside the pinned x86_64-unknown-linux-gnu archive below.
    uv_digest=$(checksum "$uv_bin") || return 1
    [ "${uv_digest%% *}" = c9f7ca00a5e1c4f2a6dd96db91097bec5b76a53a483818e8ee746e9c7440547a ] || return 1
  fi
  uv_version=$("$uv_bin" --version) || return 1
  [ "$uv_version" = 'uv 0.11.6' ] ||
    [ "$platform:$uv_version" = 'Linux-x86_64:uv 0.11.6 (x86_64-unknown-linux-gnu)' ]
}
if ! local_uv_matches; then
  command -v curl >/dev/null 2>&1 || fail 'curl fehlt. Bitte curl bereitstellen und erneut starten.' 'curl is missing. Provide curl and retry.'
  case "$platform" in
    Darwin-x86_64) target=x86_64-apple-darwin; uv_sha=8e0ed5035eaa28c7c8cd2a46b5b9a05bfff1ef01dbdc090a010eb8fdf193a457 ;;
    Darwin-arm64) target=aarch64-apple-darwin; uv_sha=4b69a4e366ec38cd5f305707de95e12951181c448679a00dce2a78868dfc9f5b ;;
    Linux-x86_64) target=x86_64-unknown-linux-gnu; uv_sha=0c6bab77a67a445dc849ed5e8ee8d3cb333b6e2eba863643ce1e228075f27943 ;;
  esac
  say 'uv 0.11.6 vom Originalanbieter laden und SHA-256 prüfen …' 'Downloading uv 0.11.6 from its original publisher and checking SHA-256 …'
  curl --fail --location --proto '=https' --tlsv1.2 --retry 2 --connect-timeout 15 --max-time 120 --max-filesize 50000000 \
    "https://github.com/astral-sh/uv/releases/download/0.11.6/uv-${target}.tar.gz" -o "$scratch/uv.tar.gz" || fail 'Laufzeitdownload fehlgeschlagen. Netzwerk prüfen, denselben Befehl erneut starten.' 'Runtime download failed. Check your network and rerun the same command.'
  actual=$(checksum "$scratch/uv.tar.gz"); actual=${actual%% *}
  [ "$actual" = "$uv_sha" ] || fail 'uv-Prüfsumme falsch; nichts ausgeführt.' 'uv checksum mismatch; nothing executed.'
  tar -xzf "$scratch/uv.tar.gz" -C "$scratch"
  uv_bin="$scratch/uv-${target}/uv"
fi
if [ -e "$install_dir" ]; then
  [ -f "$install_dir/.kirabridge-source" ] && [ "$(cat "$install_dir/.kirabridge-source")" = '@SOURCE@' ] || fail 'Anderer/unvollständiger Installationsordner bleibt erhalten. Zustand prüfen oder anderen --install-dir wählen.' 'Different/incomplete install folder preserved. Inspect it or choose another --install-dir.'
else
  mkdir -m 700 "$install_dir"
  cp -R "$bundle/payload/." "$install_dir/"
  printf '%s\n' '@SOURCE@' > "$install_dir/.kirabridge-source"
fi
say '[2] Gepinnte Laufzeit und KiraBridge vorbereiten …' '[2] Preparing pinned runtime and KiraBridge …'
# An exact sync would prune the separately pinned CLI on an active repeat install.
# The Python installer revalidates the existing release instead.
if [ ! -e "$install_dir/release.json" ]; then
  [ ! -L "$install_dir/release.json" ] && [ ! -e "$install_dir/.venv" ] && [ ! -L "$install_dir/.venv" ] || fail 'Unvollständige Laufzeit bleibt erhalten. Neues Ziel wählen.' 'Incomplete runtime preserved. Choose a new destination.'
  "$uv_bin" sync --project "$install_dir" --locked --no-dev --no-build-package cryptography --python 3.11.15 || fail 'Vorbereitung fehlgeschlagen. Netzwerk/Platz prüfen. Bei fehlender Binärdatei passendes Paket verwenden; keine Compilerinstallation wird erzwungen. Bei unvollständiger Laufzeit ein neues Ziel wählen.' 'Preparation failed. Check network/disk space. For a missing binary wheel use the matching package; no compiler installation is forced. Use a new destination for an incomplete runtime.'
fi
installer="$bundle/installer/install.py"
[ -f "$installer" ] || fail 'Installer fehlt im Paket.' 'Package installer is missing.'
action=install
if [ "$prepare_only" = true ]; then
  action=prepare
else
  say 'Benutzerinstallation wird ohne sudo eingerichtet. Desktop-Funktionen bleiben auf diesem Server nicht verfügbar.' 'The user installation is configured without sudo. Desktop features stay unavailable on this server.'
fi
# Keep the bootstrap lock and the verified temporary uv until preparation finishes.
"$install_dir/.venv/bin/python3" -I "$installer" "$action" \
  --release-root "$install_dir" \
  --linux-kiros '@KIROS@' --linux-uv "$uv_bin" \
  "$@" \
  --port "$port" \
  --workspace "$workspace"
