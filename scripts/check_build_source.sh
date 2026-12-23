#!/usr/bin/env bash
# The protected repository variable must name the exact reviewed commit for
# this artifact and architecture. Never derive approval from the checkout.
set -euo pipefail

stop() {
    echo "::error::Installation artifact blocked: $1" >&2
    exit 1
}

case "$GITHUB_EVENT_NAME:$GITHUB_REF" in
    push:refs/heads/main|workflow_dispatch:refs/heads/main) ;;
    release:refs/tags/v?*) ;;
    *) stop "expected main or a published version tag" ;;
esac
[[ ${APPROVED_SHA:-} =~ ^[0-9a-f]{40}$ && $APPROVED_SHA != 0000000000000000000000000000000000000000 ]] ||
    stop "missing or invalid approval for this job"
[[ "$GITHUB_SHA" == "$APPROVED_SHA" ]] || stop "event commit is not approved for this job"
head=$(git rev-parse --verify 'HEAD^{commit}') || stop "cannot read checkout"
[[ "$head" == "$APPROVED_SHA" ]] || stop "checkout differs from approval"
changes=$(git status --porcelain --untracked-files=all) || stop "cannot inspect checkout"
[[ -z "$changes" ]] || stop "checkout is dirty"
[[ "$(uname -s)" == "$1" && "$(uname -m)" == "$2" ]] || stop "unexpected build platform"
