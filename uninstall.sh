#!/usr/bin/env bash
set -euo pipefail

HOST_MANIFEST="$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts/com.akibhabad.bookmark_claude.json"
WORKFLOW_DIR="$HOME/Library/Services/Bookmark Claude.workflow"

rm -f "$HOST_MANIFEST"
rm -rf "$WORKFLOW_DIR"
/System/Library/CoreServices/pbs -update >/dev/null 2>&1 || true

echo "Removed Chrome Native Messaging host manifest and macOS Quick Action."
echo "You can now remove the unpacked extension in chrome://extensions."
