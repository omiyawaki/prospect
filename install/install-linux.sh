#!/usr/bin/env bash
# Install Prospect systemd user services for Linux.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SYSTEMD_USER_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
PROSPECT_CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/prospect"

echo "Installing Prospect systemd user services..."

# Check for Python 3
if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 not found. Please install Python 3.11 or later." >&2
    exit 1
fi

# Check Python version
python_version=$(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:2])))')
if ! python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"; then
    echo "Error: Python 3.11+ required, found $python_version" >&2
    exit 1
fi

# Check if prospect module is installed/accessible
if ! python3 -c "import prospect" 2>/dev/null; then
    echo "Warning: prospect module not found in Python path."
    echo "Please install prospect with: pip install -e $HERE/.."
    echo "or ensure it's in your PYTHONPATH"
    read -p "Continue anyway? [y/N] " -n 1 -r
    echo
    if [[ ! $REPLY =~ ^[Yy]$ ]]; then
        exit 1
    fi
fi

# Create systemd user directory
mkdir -p "$SYSTEMD_USER_DIR"

# Copy service files
echo "Installing service units to $SYSTEMD_USER_DIR..."
cp "$HERE/prospect-web.service" "$SYSTEMD_USER_DIR/"
cp "$HERE/prospect-poll.service" "$SYSTEMD_USER_DIR/"
cp "$HERE/prospect-poll.timer" "$SYSTEMD_USER_DIR/"

# Create prospect config directory and install example env file
mkdir -p "$PROSPECT_CONFIG_DIR"
if [ ! -f "$PROSPECT_CONFIG_DIR/env" ]; then
    echo "Creating example environment file at $PROSPECT_CONFIG_DIR/env..."
    cp "$HERE/prospect.env.example" "$PROSPECT_CONFIG_DIR/env"
    echo ""
    echo "IMPORTANT: Edit $PROSPECT_CONFIG_DIR/env to configure:"
    echo "  - PATH (must include grok or other LLM CLI tools)"
    echo "  - PROSPECT_LIBRARY (job library directory, default: ~/Documents/prospect)"
    echo "  - PROSPECT_INTERESTS and PROSPECT_CONTEXT (paths to paper_intake profiles)"
    echo "  - LLM backend settings (PROSPECT_SCREEN_BACKEND, PROSPECT_TOPIC_BACKEND)"
else
    echo "Environment file already exists at $PROSPECT_CONFIG_DIR/env, not overwriting."
fi

# Reload systemd user daemon
systemctl --user daemon-reload

# Enable and start services
echo ""
echo "Enabling services..."
systemctl --user enable prospect-web.service
systemctl --user enable prospect-poll.timer

echo ""
echo "Starting prospect-web service..."
systemctl --user start prospect-web.service

echo ""
echo "Starting prospect-poll timer..."
systemctl --user start prospect-poll.timer

echo ""
echo "Installation complete!"
echo ""
echo "Service status:"
systemctl --user status prospect-web.service --no-pager -l || true
echo ""
systemctl --user list-timers prospect-poll.timer --no-pager || true
echo ""
echo "Useful commands:"
echo "  systemctl --user status prospect-web"
echo "  systemctl --user status prospect-poll"
echo "  systemctl --user stop prospect-web"
echo "  systemctl --user restart prospect-web"
echo "  journalctl --user -u prospect-web -f   # Follow web service logs"
echo "  journalctl --user -u prospect-poll     # View poll service logs"
echo ""
echo "To run prospect-poll manually:"
echo "  systemctl --user start prospect-poll"
