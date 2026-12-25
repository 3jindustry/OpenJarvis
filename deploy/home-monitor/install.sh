#!/usr/bin/env bash
# Run "jarvis home watch" as a service on a Linux computer without a screen.
#
# Usage, from a clone of the repository, as a normal user who can use sudo:
#   deploy/home-monitor/install.sh [--config FILE] [--timezone Area/City]
#
# Safe to run again: it updates the service and keeps the token and settings.
set -euo pipefail

CONFIG=""
TIMEZONE=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --config|--timezone)
            [[ $# -ge 2 ]] || { echo "install.sh: $1 needs a value" >&2; exit 2; }
            if [[ "$1" == --config ]]; then CONFIG="$2"; else TIMEZONE="$2"; fi
            shift 2
            ;;
        *) echo "install.sh: unknown argument: $1" >&2; exit 2 ;;
    esac
done

if [[ "$(id -u)" -eq 0 ]]; then
    echo "install.sh: run this as your normal user, not as root." >&2
    exit 1
fi
command -v systemctl >/dev/null || { echo "install.sh: systemd is required." >&2; exit 1; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SETTINGS="$HOME/.openjarvis/config.toml"
JARVIS="$REPO/.venv/bin/jarvis"

if [[ -n "$CONFIG" ]]; then
    [[ -f "$CONFIG" ]] || { echo "install.sh: $CONFIG not found" >&2; exit 1; }
    mkdir -p "$HOME/.openjarvis"
    if [[ -f "$SETTINGS" ]] && ! cmp -s "$CONFIG" "$SETTINGS"; then
        cp "$SETTINGS" "$SETTINGS.bak"
        echo "Previous settings kept in $SETTINGS.bak"
    fi
    cmp -s "$CONFIG" "$SETTINGS" || cp "$CONFIG" "$SETTINGS"
fi
if [[ ! -f "$SETTINGS" ]]; then
    echo "install.sh: no settings yet. Run again with --config FILE." >&2
    exit 1
fi

export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
    command -v curl >/dev/null || { sudo apt-get update && sudo apt-get install -y curl; }
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi

# The Rust extension is left out: watching does not use it, and building it
# takes long on a small computer.
echo "Installing Jarvis..."
(cd "$REPO" && uv sync --frozen --no-dev)

# The daily report uses the computer's clock, and Ubuntu Server defaults to UTC.
[[ -z "$TIMEZONE" ]] || sudo timedatectl set-timezone "$TIMEZONE"
echo "Local time here: $(date '+%Y-%m-%d %H:%M %Z')"

if ! "$JARVIS" home status; then
    echo "Connecting to Home Assistant."
    "$JARVIS" home setup
fi
"$JARVIS" home test-alert

unit="$(mktemp)"
trap 'rm -f "$unit"' EXIT
sed -e "s|@USER@|$(id -un)|" -e "s|@REPO@|$REPO|" \
    "$REPO/deploy/home-monitor/jarvis-home.service" > "$unit"
sudo install -m 644 "$unit" /etc/systemd/system/jarvis-home.service
sudo systemctl daemon-reload
sudo systemctl enable jarvis-home
sudo systemctl restart jarvis-home

sleep 5
if ! systemctl is-active --quiet jarvis-home; then
    echo "The service did not stay up:" >&2
    sudo journalctl -u jarvis-home -n 20 --no-pager >&2
    exit 1
fi
echo "Jarvis is watching, and will start with this computer."
echo "Stop any other computer that runs 'jarvis home watch', or alerts come twice."
