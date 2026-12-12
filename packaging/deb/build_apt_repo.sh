#!/usr/bin/env bash
#
# Generate a Debian/Ubuntu APT repository directory from .deb packages.
#
set -euo pipefail

DEB_DIR=""
REPO_DIR="apt-repo"
SUITE="stable"
COMPONENT="main"
GPG_KEY="${APT_GPG_KEY_ID:-}"
REPO_URL="https://roshzxn.github.io/antigravity-multi-account"

while [ "$#" -gt 0 ]; do
    case "$1" in
        --deb-dir)
            DEB_DIR="${2:-}"
            shift 2
            ;;
        --repo-dir)
            REPO_DIR="${2:-}"
            shift 2
            ;;
        --suite)
            SUITE="${2:-}"
            shift 2
            ;;
        --component)
            COMPONENT="${2:-}"
            shift 2
            ;;
        --gpg-key)
            GPG_KEY="${2:-}"
            shift 2
            ;;
        --repo-url)
            REPO_URL="${2:-}"
            shift 2
            ;;
        --help|-h)
            echo "Usage: $0 --deb-dir <dir> [--repo-dir <dir>] [--suite stable] [--component main] [--gpg-key <id>] [--repo-url <url>]"
            exit 0
            ;;
        *)
            echo "Unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

if [ -z "$DEB_DIR" ] || [ ! -d "$DEB_DIR" ]; then
    echo "Error: --deb-dir must point to an existing directory containing .deb files." >&2
    exit 1
fi

if ! command -v dpkg-scanpackages >/dev/null 2>&1; then
    echo "Error: dpkg-scanpackages (dpkg-dev) is required." >&2
    exit 1
fi

POOL_DIR="$REPO_DIR/pool/$COMPONENT/a/antigravity-manager"
BIN_DIR="$REPO_DIR/dists/$SUITE/$COMPONENT/binary-all"
DIST_DIR="$REPO_DIR/dists/$SUITE"

mkdir -p "$POOL_DIR" "$BIN_DIR"

shopt -s nullglob
debs=("$DEB_DIR"/*.deb)
shopt -u nullglob
if [ "${#debs[@]}" -eq 0 ]; then
    echo "Error: No .deb files found in $DEB_DIR" >&2
    exit 1
fi

for deb in "${debs[@]}"; do
    cp -f "$deb" "$POOL_DIR/"
done

# Generate Packages and Packages.gz relative to REPO_DIR
(
    cd "$REPO_DIR"
    dpkg-scanpackages --multiversion "pool/$COMPONENT" > "dists/$SUITE/$COMPONENT/binary-all/Packages"
    gzip -k -f -n "dists/$SUITE/$COMPONENT/binary-all/Packages"
)

# Generate Release metadata (uses apt-ftparchive if available, otherwise pure Python)
if command -v apt-ftparchive >/dev/null 2>&1; then
    (
        cd "$DIST_DIR"
        apt-ftparchive \
            -o "APT::FTPArchive::Release::Origin=Antigravity Manager" \
            -o "APT::FTPArchive::Release::Label=antigravity-manager" \
            -o "APT::FTPArchive::Release::Suite=$SUITE" \
            -o "APT::FTPArchive::Release::Codename=$SUITE" \
            -o "APT::FTPArchive::Release::Architectures=all" \
            -o "APT::FTPArchive::Release::Components=$COMPONENT" \
            -o "APT::FTPArchive::Release::Description=APT repository for Antigravity Multi-Account Manager (agm)" \
            release . > Release
    )
else
    python3 - "$DIST_DIR" "$SUITE" "$COMPONENT" << 'PYEOF'
import email.utils
import hashlib
import sys
from pathlib import Path

dist_dir = Path(sys.argv[1])
suite = sys.argv[2]
component = sys.argv[3]

rel_files = sorted(
    p for p in dist_dir.rglob("*")
    if p.is_file() and p.name not in ("Release", "Release.gpg", "InRelease")
)

algos = [
    ("MD5Sum", hashlib.md5),
    ("SHA1", hashlib.sha1),
    ("SHA256", hashlib.sha256),
    ("SHA512", hashlib.sha512),
]

lines = [
    "Origin: Antigravity Manager",
    "Label: antigravity-manager",
    f"Suite: {suite}",
    f"Codename: {suite}",
    f"Date: {email.utils.formatdate(usegmt=True)}",
    "Architectures: all",
    f"Components: {component}",
    "Description: APT repository for Antigravity Multi-Account Manager (agm)",
]

file_bytes = {p: p.read_bytes() for p in rel_files}
for header_name, algo in algos:
    lines.append(f"{header_name}:")
    for p in rel_files:
        data = file_bytes[p]
        digest = algo(data).hexdigest()
        rel_path = p.relative_to(dist_dir).as_posix()
        lines.append(f" {digest} {len(data):16d} {rel_path}")

(dist_dir / "Release").write_text("\n".join(lines) + "\n", encoding="utf-8")
PYEOF
fi

# Sign Release and export public key if GPG key is configured
if [ -n "$GPG_KEY" ]; then
    if ! command -v gpg >/dev/null 2>&1; then
        echo "Error: gpg is required for signing." >&2
        exit 1
    fi

    GPG_OPTS=(--batch --yes --pinentry-mode loopback)
    if [ -n "${APT_GPG_PASSPHRASE:-}" ]; then
        GPG_OPTS+=(--passphrase "$APT_GPG_PASSPHRASE")
    else
        GPG_OPTS+=(--passphrase "")
    fi

    gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" -abs -o "$DIST_DIR/Release.gpg" "$DIST_DIR/Release"
    gpg "${GPG_OPTS[@]}" --local-user "$GPG_KEY" --clearsign -o "$DIST_DIR/InRelease" "$DIST_DIR/Release"
    gpg --batch --yes --export "$GPG_KEY" > "$REPO_DIR/antigravity-manager.gpg"
    gpg --batch --yes --armor --export "$GPG_KEY" > "$REPO_DIR/antigravity-manager.asc"
    echo "Signed APT Release metadata with GPG key: $GPG_KEY"
fi

cat << EOF > "$REPO_DIR/index.html"
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Antigravity Multi-Account Manager (agm) — APT Repository</title>
  <style>
    body { font-family: system-ui, sans-serif; max-width: 780px; margin: 3rem auto; padding: 0 1.25rem; line-height: 1.6; color: #1f2328; }
    pre { background: #f6f8fa; padding: 1rem; border-radius: 8px; overflow-x: auto; border: 1px solid #d0d7de; }
    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  </style>
</head>
<body>
  <h1>Antigravity Multi-Account Manager (<code>agm</code>) APT Repository</h1>
  <p>Install and keep <code>agm</code> updated on Ubuntu / Debian with <code>apt</code>:</p>
  <pre><code>sudo install -d -m 0755 /usr/share/keyrings
curl -fsSL ${REPO_URL}/antigravity-manager.gpg | sudo tee /usr/share/keyrings/antigravity-manager.gpg &gt;/dev/null
cat &lt;&lt; 'APT' | sudo tee /etc/apt/sources.list.d/antigravity-manager.sources &gt;/dev/null
Types: deb
URIs: ${REPO_URL}
Suites: ${SUITE}
Components: ${COMPONENT}
Architectures: all
Signed-By: /usr/share/keyrings/antigravity-manager.gpg
APT
sudo apt update
sudo apt install antigravity-manager
agm init-shell</code></pre>
  <p>Afterward, update anytime with: <code>sudo apt update &amp;&amp; sudo apt upgrade</code></p>
</body>
</html>
EOF

touch "$REPO_DIR/.nojekyll"
echo "Generated APT repository at: $REPO_DIR"
