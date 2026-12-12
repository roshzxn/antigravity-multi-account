#!/usr/bin/env bash
#
# Build a Debian/Ubuntu .deb package for Antigravity Multi-Account Manager (agm).
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

VERSION=""
OUT_DIR="$REPO_ROOT/dist"

while [ "$#" -gt 0 ]; do
    case "$1" in
        --version|-v)
            VERSION="${2:-}"
            shift 2
            ;;
        --out-dir|-o)
            OUT_DIR="${2:-}"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 [--version <ver>] [--out-dir <dir>]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [ -z "$VERSION" ]; then
    VERSION="$(python3 -c '
import re
from pathlib import Path
text = Path("'"$REPO_ROOT"'/agm/__init__.py").read_text(encoding="utf-8")
m = re.search(r"__version__\s*=\s*[\"'\'']([^\"'\'']+)[\"'\'']", text)
if not m:
    raise SystemExit("Could not determine version from agm/__init__.py")
print(m.group(1))
')"
fi

VERSION="${VERSION#v}"

if ! command -v dpkg-deb >/dev/null 2>&1; then
    echo "Error: dpkg-deb is required to build .deb packages." >&2
    exit 1
fi

STAGING_ROOT="$(mktemp -d)"
trap 'rm -rf "$STAGING_ROOT"' EXIT

PKG_SHARE="$STAGING_ROOT/usr/share/antigravity-manager"
PKG_DOC="$STAGING_ROOT/usr/share/doc/antigravity-manager"
PKG_BIN="$STAGING_ROOT/usr/bin"
BASH_COMP_DIR="$STAGING_ROOT/usr/share/bash-completion/completions"
ZSH_COMP_DIR="$STAGING_ROOT/usr/share/zsh/vendor-completions"
FISH_COMP_DIR="$STAGING_ROOT/usr/share/fish/vendor_completions.d"
PROFILED_DIR="$STAGING_ROOT/etc/profile.d"
DEBIAN_DIR="$STAGING_ROOT/DEBIAN"

mkdir -p \
    "$PKG_SHARE" \
    "$PKG_DOC" \
    "$PKG_BIN" \
    "$BASH_COMP_DIR" \
    "$ZSH_COMP_DIR" \
    "$FISH_COMP_DIR" \
    "$PROFILED_DIR" \
    "$DEBIAN_DIR"

# Copy Python package (excluding caches) and completions
cp -r "$REPO_ROOT/agm" "$PKG_SHARE/"
find "$PKG_SHARE/agm" -type d -name "__pycache__" -prune -exec rm -rf {} +
find "$PKG_SHARE/agm" -type f -name "*.py[co]" -delete
cp -r "$REPO_ROOT/completions" "$PKG_SHARE/"

# Copy documentation
cp "$REPO_ROOT/README.md" "$PKG_DOC/README.md"
cp "$REPO_ROOT/LICENSE" "$PKG_DOC/copyright"

# Install CLI entrypoint binaries
cat << 'EOF' > "$PKG_BIN/agm"
#!/usr/bin/env python3
import sys
from pathlib import Path

pkg_dir = Path("/usr/share/antigravity-manager")
if str(pkg_dir) not in sys.path:
    sys.path.insert(0, str(pkg_dir))

from agm.cli import main

if __name__ == "__main__":
    main()
EOF
chmod 0755 "$PKG_BIN/agm"
ln -sf agm "$PKG_BIN/agy-multi"

# Install system-wide shell completions
cp "$REPO_ROOT/completions/agm.bash" "$BASH_COMP_DIR/agm"
ln -sf agm "$BASH_COMP_DIR/agy"
ln -sf agm "$BASH_COMP_DIR/agy-multi"
cp "$REPO_ROOT/completions/agm.zsh" "$ZSH_COMP_DIR/_agm"
cp "$REPO_ROOT/completions/agm.fish" "$FISH_COMP_DIR/agm.fish"

# Install POSIX-safe /etc/profile.d shell wrapper using canonical generator
PYTHONPATH="$REPO_ROOT" python3 - "$PROFILED_DIR/antigravity-manager.sh" << 'PYEOF'
import sys
from pathlib import Path
from agm import core

wrapper = core.get_shell_wrapper_script("bash").rstrip()
content = (
    "# Antigravity Multi-Account Manager login-shell integration\n"
    "if [ -n \"${BASH_VERSION:-}\" ] || [ -n \"${ZSH_VERSION:-}\" ]; then\n"
    f"{wrapper}\n"
    "fi\n"
)
Path(sys.argv[1]).write_text(content, encoding="utf-8")
PYEOF

INSTALLED_SIZE="$(du -sk "$STAGING_ROOT/usr" "$STAGING_ROOT/etc" | awk '{sum += $1} END {print sum}')"

cat << EOF > "$DEBIAN_DIR/control"
Package: antigravity-manager
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.8)
Recommends: python3-cryptography, bash-completion
Installed-Size: $INSTALLED_SIZE
Maintainer: Arun Roshan <arunroshan1003@gmail.com>
Homepage: https://github.com/roshzxn/antigravity-multi-account
Description: Multi-account session manager and quota dashboard for Antigravity CLI
 Antigravity Multi-Account Manager (agm) lets you authenticate, monitor,
 and execute multiple Google accounts simultaneously with the Google
 Antigravity CLI (agy). Features isolated shadow homes, D-Bus/GNOME Keyring
 neutralization, unified 5-hour/weekly quota dashboards, directory
 auto-switching, per-profile Git identities, and encrypted backups.
EOF

cat << 'EOF' > "$DEBIAN_DIR/conffiles"
/etc/profile.d/antigravity-manager.sh
EOF

cat << 'EOF' > "$DEBIAN_DIR/postinst"
#!/bin/sh
set -e

if [ "$1" = "configure" ]; then
    if command -v py3compile >/dev/null 2>&1; then
        py3compile -p antigravity-manager /usr/share/antigravity-manager || true
    fi
    echo "antigravity-manager configured. Run 'agm init-shell' as your user to enable 'agy @profile' in interactive terminals."
fi

exit 0
EOF

cat << 'EOF' > "$DEBIAN_DIR/prerm"
#!/bin/sh
set -e

case "$1" in
    remove|upgrade|deconfigure)
        if command -v py3clean >/dev/null 2>&1; then
            py3clean -p antigravity-manager || true
        fi
        find /usr/share/antigravity-manager -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
        ;;
esac

exit 0
EOF

chmod 0755 "$DEBIAN_DIR/postinst" "$DEBIAN_DIR/prerm"
chmod -R u+rwX,go+rX,go-w "$STAGING_ROOT"
chmod 0755 "$PKG_BIN/agm" "$DEBIAN_DIR/postinst" "$DEBIAN_DIR/prerm"

mkdir -p "$OUT_DIR"
DEB_PATH="$OUT_DIR/antigravity-manager_${VERSION}_all.deb"
dpkg-deb --build --root-owner-group "$STAGING_ROOT" "$DEB_PATH"

echo "Built package: $DEB_PATH"
