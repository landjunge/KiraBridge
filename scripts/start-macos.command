#!/bin/sh
set -eu
cd -P "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
locale=${LC_ALL:-${LC_MESSAGES:-${LANG:-de}}}
case "$locale" in C|C.*|POSIX) locale=${LANG:-de} ;; esac
case "$locale" in
  de*) language=de
       question='KiraBridge und KirOS installieren oder aktualisieren? [j/N] '
       missing='Bitte entpacke das vollständige Paket. Diese Datei fehlt'
       need='Bitte installiere zuerst'
       cancel='Abgebrochen. Es wurde nichts installiert.' ;;
  *)   language=en
       question='Install or update KiraBridge and KirOS? [y/N] '
       missing='Extract the entire package. This file is missing'
       need='Please install this first'
       cancel='Cancelled. Nothing was installed.' ;;
esac
for file in install.sh release.json; do
    if [ ! -f "$file" ]; then
        printf '%s: %s\n' "$missing" "$file" >&2
        exit 1
    fi
done
for tool in python3.11 uv; do
    if ! command -v "$tool" >/dev/null; then
        case "$tool" in
            python3.11) package='Python 3.11' ;;
            uv) package='uv 0.11.6' ;;
        esac
        printf '%s: %s\n' "$need" "$package" >&2
        exit 1
    fi
done
printf '%s' "$question"
IFS= read -r answer || answer=
case "$language:$answer" in
  de:j|de:J|de:ja|de:Ja|en:y|en:Y|en:yes|en:Yes) ;;
  *) printf '%s\n' "$cancel"; exit 0 ;;
esac
exec /bin/sh ./install.sh --desktop --require-visible-terminal --language "$language"
