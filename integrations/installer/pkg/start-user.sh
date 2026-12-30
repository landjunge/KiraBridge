#!/bin/sh
# Keep the package transaction open until the normal desktop installer has returned.
set -eu
umask 077
uid=$(/usr/bin/id -u)
[ "$uid" -ge 501 ] && [ "$uid" = "$(/usr/bin/stat -f %u /dev/console)" ] || exit 1
work=$(/usr/bin/mktemp -d /private/tmp/kirabridge-install.XXXXXXXX)
trap 'rm -f "$work/KiraBridge.command" "$work/done" "$work/failed"; rmdir "$work" || true' EXIT
cat > "$work/KiraBridge.command" <<'COMMAND'
#!/bin/sh
set -eu
umask 077
work=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
trap 'touch "$work/failed"' EXIT
uid=$(/usr/bin/id -u)
[ "$uid" -ge 501 ] && [ "$uid" = "$(/usr/bin/stat -f %u /dev/console)" ] || exit 1
/bin/sh "@LOCATION@/KiraBridge installieren.app/Contents/Resources/KiraBridge-Installieren.command"
trap - EXIT
touch "$work/done"
COMMAND
/bin/chmod 700 "$work/KiraBridge.command"
/usr/bin/open -a /System/Applications/Utilities/Terminal.app "$work/KiraBridge.command"
limit=540
while [ "$limit" -gt 0 ]; do
    if [ -f "$work/done" ]; then exit 0; fi
    if [ -f "$work/failed" ]; then exit 1; fi
    /bin/sleep 1
    limit=$((limit-1))
done
echo 'Kein bestätigter Abschluss. Vor erneutem Start den sichtbaren Installer prüfen.' >&2
exit 1
