#!/usr/bin/env bash
# Install Prospect's Pixi-backed, TCC-safe LaunchAgents.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_INSTALLER="$HOME/tools/bringup/bin/install-tools-python-runner"
MANIFEST="$HOME/tools/bringup/python-env"
DOMAIN="gui/$(id -u)"
HOST="$(/usr/sbin/scutil --get LocalHostName 2>/dev/null || /bin/hostname -s)"

[ -x "$RUNNER_INSTALLER" ] || {
    echo "Tools Python Runner installer not found at $RUNNER_INSTALLER" >&2
    exit 1
}
command -v pixi >/dev/null || {
    echo "Pixi not found on PATH. Install it with: brew install pixi" >&2
    exit 1
}

pixi install --manifest-path "$MANIFEST" --environment tools --locked
pixi run --manifest-path "$MANIFEST" --environment tools prospect --help >/dev/null

case "$HOST" in
    mini|mm|fractus) ;;
    *)
        echo "Prospect CLI installed; no Prospect backend role for host $HOST."
        exit 0
        ;;
esac

"$RUNNER_INSTALLER" >/dev/null
if ! "$HOME/tools/bringup/bin/check-python-runtime-migration" --privacy-probe-only; then
    echo "Grant Full Disk Access to $HOME/Applications/ToolsPythonRunner.app, then rerun." >&2
    exit 1
fi
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"

for source in "$HERE"/com.miyawaki.prospect-*.plist; do
    destination="$HOME/Library/LaunchAgents/$(basename "$source")"
    label="$(basename "$source" .plist)"
    cp "$source" "$destination"
    launchctl bootout "$DOMAIN" "$destination" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$destination"
    launchctl enable "$DOMAIN/$label"
done

echo "Installed Prospect LaunchAgents."
