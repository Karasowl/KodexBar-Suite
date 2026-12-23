#!/usr/bin/env bash
# Prepares a Claude Code cloud session to work on KodexBar Suite. The SessionStart hook in
# .claude/settings.json runs it. It does nothing on any other machine.
# Details: docs/ENTORNO-NUBE.md.
[ "${CLAUDE_CODE_REMOTE:-}" = "true" ] || exit 0
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 0

# Commits belong to the repository owner, never to an AI agent. Forks keep their own identity.
case "$(git remote get-url origin 2>/dev/null)" in
    *[/:]Karasowl/KodexBar-Suite | *[/:]Karasowl/KodexBar-Suite.git)
        git config user.name "Karasowl"
        git config user.email "96896642+Karasowl@users.noreply.github.com"
        ;;
esac

# Sessions may start from a shallow clone.
if [ "$(git rev-parse --is-shallow-repository)" = "true" ]; then
    git fetch --quiet --unshallow origin 2>/dev/null || true
fi

# Programs that the tests and the package builds use, with the Ubuntu package that brings each one.
missing=()
for entry in jq:jq rg:ripgrep ruby:ruby qmllint:qtdeclarative5-dev-tools /usr/bin/rpmbuild:rpm makepkg:makepkg; do
    command -v "${entry%%:*}" >/dev/null 2>&1 || missing+=("${entry#*:}")
done
log=/tmp/kodexbar-cloud-setup.log
if [ "${#missing[@]}" -gt 0 ] && ! {
    apt-get update &&
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
} >"$log" 2>&1; then
    echo "KodexBar: apt-get could not install ${missing[*]}. The reason is in $log."
    echo "KodexBar: scripts/cloud-setup.sh can run again at any time."
    exit 0
fi

# Ubuntu has no RPM database, so rpmbuild believes that bash, coreutils and sed are not installed.
if [ ! -e /usr/local/bin/rpmbuild ]; then
    printf '#!/bin/sh\nexec /usr/bin/rpmbuild --nodeps "$@"\n' >/usr/local/bin/rpmbuild
    chmod 755 /usr/local/bin/rpmbuild
fi

echo "KodexBar: this cloud machine is ready. docs/ENTORNO-NUBE.md lists what works here and its commands."
