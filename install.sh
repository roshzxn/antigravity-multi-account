#!/usr/bin/env bash
#
# Antigravity Multi-Account Manager (agm) Installer
#
set -e

BOLD="\033[1m"
GREEN="\033[92m"
CYAN="\033[96m"
YELLOW="\033[93m"
RESET="\033[0m"

echo -e "${CYAN}${BOLD}Installing Antigravity Multi-Account Manager (agm)...${RESET}\n"

# Verify Python 3
if ! command -v python3 &>/dev/null; then
    echo -e "${YELLOW}Error: Python 3 is required but not installed.${RESET}"
    exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REAL_HOME="${AGM_REAL_HOME:-$(python3 -c 'import os, pwd; print(pwd.getpwuid(os.getuid()).pw_dir)')}"
BIN_DIR="$REAL_HOME/.local/bin"
SHARE_DIR="$REAL_HOME/.local/share/agy-accounts"

mkdir -p "$BIN_DIR"
mkdir -p "$REAL_HOME/.local/share"

# Link or update share directory
if [ "$PROJECT_DIR" != "$SHARE_DIR" ]; then
    rm -rf "$SHARE_DIR"
    ln -sf "$PROJECT_DIR" "$SHARE_DIR"
fi

# Install binary entrypoints
cat << 'EOF' > "$BIN_DIR/agm"
#!/usr/bin/env python3
import sys
from pathlib import Path

pkg_dir = Path(__file__).resolve().parent.parent / "share" / "agy-accounts"
if str(pkg_dir) not in sys.path:
    sys.path.insert(0, str(pkg_dir))

from agm.cli import main

if __name__ == "__main__":
    main()
EOF

chmod +x "$BIN_DIR/agm"
ln -sf agm "$BIN_DIR/agy-multi"

echo -e "✔ Binaries installed to ${BOLD}$BIN_DIR/agm${RESET} and ${BOLD}$BIN_DIR/agy-multi${RESET}"

# Configure shell integration (`agy @profile`) and Tab completions
"$BIN_DIR/agm" init-shell || true

# Run diagnostics
echo -e "\n${CYAN}Running system diagnostics...${RESET}"
"$BIN_DIR/agm" doctor

echo -e "\n${GREEN}${BOLD}Installation complete!${RESET}"
echo -e "${YELLOW}${BOLD}⚡ IMPORTANT: Run '${CYAN}source ~/.bashrc${YELLOW}' (or restart your terminal) to enable '${CYAN}agy @<profile>${YELLOW}'.${RESET}"
echo -e "Try: ${CYAN}agm list${RESET} or ${CYAN}agm add <profile_name>${RESET}\n"
