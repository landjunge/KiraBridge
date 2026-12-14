#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
locale=${LC_ALL:-${LC_MESSAGES:-${LANG:-de}}}
case "$locale" in C|C.*|POSIX) locale=${LANG:-de} ;; esac
case "$locale" in
  de*) language=de
       question='KiraBridge und KirOS installieren oder aktualisieren? [j/N] '
       missing='Bitte entpacke das vollständige Paket und prüfe die Voraussetzungen in docs/INSTALL-DE.md.' ;;
  *)   language=en
       question='Install or update KiraBridge and KirOS? [y/N] '
       missing='Extract the entire package and check the requirements in docs/INSTALL-EN.md.' ;;
esac
if [ ! -f install.sh ] || [ ! -f release.json ] || ! command -v python3.11 >/dev/null || ! command -v uv >/dev/null; then
    printf '%s\n' "$missing" >&2
    exit 1
fi
printf '%s' "$question"
IFS= read -r answer || exit 0
case "$language:$answer" in
  de:j|de:J|de:ja|de:Ja|en:y|en:Y|en:yes|en:Yes) ;;
  *) exit 0 ;;
esac
exec /bin/sh ./install.sh --desktop --require-visible-terminal --language "$language"
