# Antigravity Multi-Account Manager (`agm`)

<div align="center">

[![Version](https://img.shields.io/badge/version-1.1.0-blue.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-linux%20%7C%20macos-lightgrey.svg)]()
[![Google Antigravity CLI](https://img.shields.io/badge/Google-Antigravity%20CLI-4285F4.svg)](https://antigravity.google)
[![Tests](https://img.shields.io/badge/tests-58%2F58%20passing-brightgreen.svg)]()

**Production-grade multi-account session manager, quota dashboard, and profile switcher for the Google Antigravity CLI (`agy`).**

Authenticate, monitor, and execute **multiple Google accounts simultaneously** in parallel terminal tabs with zero token collisions, unified 5-hour/weekly quota tracking, project-directory auto-switching, per-profile Git identities, GNOME Keyring isolation, and encrypted backups.

</div>

---

## 📑 Table of Contents

- [The Problem](#-the-problem)
- [The Solution](#-the-solution)
- [Architecture Overview](#-architecture-overview)
- [Quickstart in 60 Seconds](#-quickstart-in-60-seconds)
  - [APT Repository (Ubuntu / Debian)](#-option-a-install--upgrade-via-apt-ubuntu--debian)
  - [Source Installer (`install.sh`)](#-option-b-install-from-source)
- [Authenticating Accounts (Step-by-Step Google OAuth Guide)](#-authenticating-accounts-step-by-step-google-oauth-guide)
- [Command Reference](#-command-reference)
- [Unified Account Usage & Quota (`agm usage`)](#-unified-account-usage--quota-agm-usage)
- [Simultaneous Multi-Account Execution](#-simultaneous-multi-account-execution)
- [Directory Auto-Switching (`agm link` & `.agmrc`)](#-directory-auto-switching-agm-link--agmrc)
- [Per-Profile Git Identity & Configuration (`agm config`)](#-per-profile-git-identity--configuration-agm-config)
- [Profile Maintenance (`agm sync`, `agm rename`, `agm clean`)](#-profile-maintenance-agm-sync-agm-rename-agm-clean)
- [Encrypted Backup & Restore (`agm export` & `agm import`)](#-encrypted-backup--restore-agm-export--agm-import)
- [Shell Integration, Tab Completion & Prompt (`agm completion`, `agm prompt`)](#-shell-integration-tab-completion--prompt-agm-completion-agm-prompt)
- [Persistent Active Profile Across Reboots](#-persistent-active-profile-across-reboots)
- [System Diagnostics (`agm doctor`)](#-system-diagnostics-agm-doctor)
- [Automated Testing](#-automated-testing)
- [Publishing APT Releases (Maintainer Guide)](#-publishing-apt-releases-maintainer-guide)
- [Security & Isolation](#-security--isolation)
- [License](#-license)

---

## ⚠️ The Problem

By default, the Google Antigravity CLI (`agy`) stores all state—including OAuth credentials, SQLite databases (`conversation_summaries.db`), task history, and model settings—under a single global home directory (`~/.gemini/antigravity-cli/`).

Furthermore, on desktop Linux environments, `agy` queries the desktop GNOME Keyring (`service="gemini", username="antigravity"`) via the D-Bus session bus before reading local files.

This creates critical limitations for active developers:
- **Zero Concurrency**: Running two accounts simultaneously corrupts `antigravity-oauth-token` and causes SQLite write-ahead lock contention.
- **Quota Starvation & Blind Spots**: Hitting 5-hour or weekly model quota limits freezes your workflow, and there is no built-in way to compare remaining quota across all your Google accounts at once.
- **Credential Leakage Across Restarts**: Desktop Secret Service / GNOME Keyring automatically reloads your default Google account token over D-Bus, ignoring secondary profiles.
- **Context & Identity Bleed**: Mixing personal, work, and client repositories under one account risks using the wrong Google account or the wrong Git `user.name`/`user.email`.
- **Tedious Re-authentication**: Constant browser logins and manual credential juggling whenever switching between accounts or migrating machines.

---

## 💡 The Solution

`agm` introduces a lightweight, zero-overhead **Shadow Home Architecture**:

- **Per-Profile State Isolation**: Each Google account receives its own isolated directory structure for tokens, SQLite databases, chat transcripts, `brain/` artifacts, and `~/.config/antigravity`.
- **D-Bus & Keyring Neutralization**: Subprocesses run with an isolated D-Bus session (`DBUS_SESSION_BUS_ADDRESS="unix:path=/dev/null"`), preventing desktop keyring tokens from bleeding into secondary accounts while safely restoring D-Bus when launching browsers.
- **Duplicate Account Collision Guard**: Automatically detects if an OAuth login resolves to a Google email already registered to another profile and wipes the duplicate token before any collision can occur.
- **Unified Live Quota & Storage Dashboard**: `agm usage` (or `agm list -u`) concurrently queries 5-hour and weekly quota limits, reset countdowns, disk usage, conversation counts, and recommends the account with the best remaining headroom.
- **Directory Auto-Switching**: Bind project folders to specific profiles via `agm link` or `.agmrc` so running `agy` inside a repo automatically uses the right account.
- **Reboot-Safe Persistence**: The active profile is tracked atomically in `~/.config/agy-accounts/active`, so restarting your computer never reverts your selected profile.
- **Developer Tool Passthrough & Overrides**: System tools (`~/.gitconfig`, `~/.ssh`, `~/.cargo`, `~/.rustup`, `~/.local`, `~/.config/gh`, and shared `~/.gemini/config` rules/MCP config) are transparently mirrored, with optional per-profile `git.name` / `git.email` overrides.
- **Interactive Shell Integration & Completions**: Native `agy @profile` and `agy --profile <name>` syntax, interactive `agm select`, PS1/Starship `agm prompt`, and Tab autocompletion for Bash, Zsh, and Fish.

---

## 🏗️ Architecture Overview

> For a deep dive into internal mechanics, see [docs/architecture.md](docs/architecture.md).

```mermaid
flowchart TD
    User["👨‍💻 Developer Terminal (Multi-Tab / Split Panes)"] --> Dispatcher["agy @profile / agy --profile / agm CLI"]

    subgraph StateManagement ["Persistent State: ~/.config/agy-accounts/"]
        ActiveFile["active\n(Reboot-Safe Active Profile Tracker)"]
        Config["config.json\n(Profiles, Directory Links, Git Overrides)"]
        UsageCache["usage_cache.json\n(Cached Quota Snapshots)"]
    end

    subgraph KeyringIsolation ["Security & D-Bus Neutralization"]
        DBusShield["DBUS_SESSION_BUS_ADDRESS='unix:path=/dev/null'\n(Blocks GNOME Keyring Default Token Leak)"]
    end

    subgraph ShadowHomes ["Isolated Shadow Homes: ~/.config/agy-accounts/profiles/"]
        ProfA["Profile: personal\n- Token: alice@gmail.com\n- Local DB & Brain\n- Mirrored SSH & Tools"]
        ProfB["Profile: work\n- Token: alice@company.com\n- Local DB & Brain\n- Custom Git Identity"]
    end

    Dispatcher -->|"Resolve directory link or active profile"| ActiveFile
    Dispatcher -->|"agy @personal"| ExecA["Isolated agy Process A (Terminal 1)"]
    Dispatcher -->|"agy @work"| ExecB["Isolated agy Process B (Terminal 2)"]
    Dispatcher -->|"agm switch work"| SwitchSync["Update active & Flush stale desktop tokens"]

    ExecA --> DBusShield --> ProfA
    ExecB --> DBusShield --> ProfB

    style StateManagement fill:#f0f4f8,stroke:#0969da,stroke-width:1px
    style KeyringIsolation fill:#fff8c5,stroke:#9a6700,stroke-width:1px
    style ShadowHomes fill:#f6f8fa,stroke:#d0d7de,stroke-width:1px
    style ExecA fill:#ddf4ff,stroke:#0969da,stroke-width:2px
    style ExecB fill:#dafbe1,stroke:#1a7f37,stroke-width:2px
```

---

## 🚀 Quickstart in 60 Seconds

### 1. Installation

#### 📦 Option A: Install & Upgrade via `apt` (Ubuntu / Debian)
Once the GitHub Pages APT repository is published (see [Publishing APT Releases](#-publishing-apt-releases-maintainer-guide)), add it once and update anytime with `sudo apt update && sudo apt upgrade`:

```bash
# 1. Trust the APT repository signing key
sudo install -d -m 0755 /usr/share/keyrings
curl -fsSL https://roshzxn.github.io/antigravity-multi-account/antigravity-manager.gpg \
  | sudo tee /usr/share/keyrings/antigravity-manager.gpg >/dev/null

# 2. Add the DEB822 APT source
cat << 'EOF' | sudo tee /etc/apt/sources.list.d/antigravity-manager.sources >/dev/null
Types: deb
URIs: https://roshzxn.github.io/antigravity-multi-account
Suites: stable
Components: main
Architectures: all
Signed-By: /usr/share/keyrings/antigravity-manager.gpg
EOF

# 3. Install (and enable `agy @profile` in your interactive shell)
sudo apt update
sudo apt install antigravity-manager
agm init-shell
```

To upgrade to future releases:
```bash
sudo apt update && sudo apt upgrade
```

*(Or build and install a local `.deb` directly from source: `./packaging/deb/build_deb.sh && sudo apt install ./dist/antigravity-manager_*_all.deb`)*

#### 🛠️ Option B: Install from Source
Clone the repository and run the automated installer:
```bash
git clone https://github.com/roshzxn/antigravity-multi-account.git ~/Projects/antigravity-multi-account
cd ~/Projects/antigravity-multi-account
./install.sh
```
This installs `agm` (and alias `agy-multi`) into `~/.local/bin/`, configures the `agy()` shell dispatcher and Tab completion in `~/.bashrc` / `~/.zshrc`, and runs `agm doctor`.

*Note: Your existing authenticated Google account in `~/.gemini/antigravity-cli/` is automatically detected and preserved under the `default` profile.*

### 2. Reload Shell Configuration
```bash
source ~/.bashrc   # Or: source ~/.zshrc
```

### 3. Add Your Second Google Account
```bash
agm add work
```

Follow the step-by-step browser authorization guide below to complete authentication in seconds!

---

## 🔐 Authenticating Accounts (Step-by-Step Google OAuth Guide)

When authenticating a new profile with `agm add <name>`, `agm` automatically launches the Google OAuth consent flow in an **Incognito / Private browser window** with forced account selection (`prompt=select_account`). This prevents Google from automatically picking your default logged-in account.

### 🌟 Recommended Method: The Fast "Copy-to-Owned-Browser" Flow

If you are **already signed in** to your secondary Google account in your regular browser (Chrome, Brave, Firefox, Edge, etc.), you **do not need to re-type your password or 2FA** inside the incognito window! Follow these simple steps:

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│  STEP 1: Run `agm add work` in your terminal.                                          │
│                                                                                        │
│  STEP 2: An Incognito browser window will automatically pop open with Google OAuth.     │
│                                                                                        │
│  STEP 3: Copy the authorization URL from the Incognito address bar (or from terminal). │
│                                                                                        │
│  STEP 4: Close the Incognito browser window.                                           │
│                                                                                        │
│  STEP 5: Paste the link into the regular browser tab where that account is logged in.  │
│                                                                                        │
│  STEP 6: Click your Google account, click Continue/Allow.                              │
│                                                                                        │
│  STEP 7: Done! The localhost callback completes and credentials save automatically.   │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

#### Detailed Step-by-Step Instructions:

1. **Launch Account Provisioning**:
   ```bash
   agm add work
   ```
   *(Advanced provisioning flags: `--token-file <path>` imports an existing `antigravity-oauth-token` directly, `--copy-from <profile>` clones credentials/settings from another profile, and `--no-login` creates an unauthenticated shadow home to log in later.)*
2. **Observe Incognito Window**:
   An Incognito/Private window opens with a URL starting with:
   `https://accounts.google.com/o/oauth2/v2/auth?...`
3. **Copy the Link**:
   Highlight the full URL in the address bar of the Incognito window and copy it (`Ctrl+C` or `Cmd+C`).  
   *(The URL is also printed directly to your terminal if you prefer copying from there).*
4. **Close the Incognito Browser**:
   Close the Incognito window. You do not need to sign in there.
5. **Paste into the Account's Browser Profile**:
   Switch to your regular browser window or browser profile where your secondary Google account (`work`) is already signed in. Paste the copied URL into the address bar and press **Enter**.
6. **Select Your Google Account**:
   Google displays the account selection screen. Click on your secondary Google account from the list.
7. **Authorize Access**:
   Review the permissions and click **Continue** / **Allow**.
8. **Automatic Completion & Duplicate Check**:
   Google redirects to `http://localhost:<PORT>/oauth2callback`. `agm` verifies that the authenticated email isn't already bound to another profile (preventing accidental duplicate-account collisions), stores the credentials securely in that profile's isolated shadow home, and prints:
   ```text
   ✔ Successfully authenticated as: work-email@company.com
   ✔ Ready for simultaneous use! Launch anytime via: agy @work
   ```

---

## 💻 Command Reference

### Account & Session Management

| Command | Alias | Description |
| :--- | :--- | :--- |
| `agm list [-n] [-u]` | `agm ls` | List configured profiles, emails, status, and last-used date (`-n`: names only; `-u`: live 5h/weekly quota columns) |
| `agm add <name>` | — | Provision a new profile and launch isolated OAuth login (supports `--copy-from`, `--token-file`, `--no-login`) |
| `agm auth <name>` | `agm login` | Authenticate or re-login an existing profile with account chooser & duplicate-account protection |
| `agm run [name] [args...]` | — | Run `agy` in a profile's isolated environment (`best` auto-selects highest quota; defaults to env/link/active) |
| `agm switch [name]` | `agm use` | Set the reboot-safe global active account (`--best` picks highest quota; omit `[name]` for interactive selector) |
| `agm select [--best]` | — | Launch the interactive numbered account selector (or pass `--best` for highest quota) |
| `agm copy <src> <dst>` | `agm cp` | Copy OAuth credentials directly from one profile to another |
| `agm whoami [-s] [-g]` | — | Show current terminal (`$AGM_PROFILE`) and global active profile (`-s`: short name; `-g`: force global name) |
| `agm rename <old> <new>` | — | Safely rename a profile, its shadow home directory, and active tracker if currently active |
| `agm remove <name> [-y]` | `agm rm` | Delete a profile, its shadow home, and its isolated state (`-y` skips confirmation) |

### Quota, Failover & Maintenance

| Command | Alias | Description |
| :--- | :--- | :--- |
| `agm usage [name]` | `agm quota` | Concurrent dashboard of live 5-hour/weekly quota, reset countdowns, conversations, prompts, disk usage & best-account pick |
| `agm pool [args...]` | — | Execute `agy` with quota-aware failover across accounts (orders by highest quota; `--cached`, `--no-quota-sort`) |
| `agm sync [src] [dst]` | — | Sync `settings.json`, `skills/`, and `mcp/` across profiles without touching tokens or history (`--all`, `--dry-run`) |
| `agm clean [name]` | — | Remove `cli-*.log`, crash dumps, and cache files older than `--days N` (default: `7`; `--all` or omit name for all profiles) |
| `agm doctor [--fix]` | — | Run 9 system health diagnostics (`--fix` auto-repairs active file, `.config/antigravity`, `0600` perms, and stale links) |
| `agm --version` | `-V` | Print the installed `agm` version |

### Project Links, Config, Backup & Shell Tools

| Command | Alias | Description |
| :--- | :--- | :--- |
| `agm link [profile] [-d dir]` | — | Bind a directory (default: current directory) to a profile (default: active profile) for automatic account switching |
| `agm unlink [dir]` | — | Remove a directory-to-profile link (default: current directory) |
| `agm links` | — | Display a table of all linked directories, target profiles, emails, and whether you are currently inside one |
| `agm config <name> [key] [val]` | — | View, update, or `--unset` per-profile settings (`git.name`, `git.email`, `description`, `auto_refresh`) |
| `agm export [-o file] [-p pass]` | — | Export all profiles, tokens, settings, links, and custom `.gitconfig` into a portable `.agm` backup (`--no-passphrase` for plain) |
| `agm import <archive> [-p pass]` | — | Restore profiles, tokens, and settings from an encrypted or plain `.agm` backup archive |
| `agm env <name>` | — | Print `export HOME=...`, `AGM_PROFILE`, and D-Bus isolation exports to pin a terminal tab (`eval "$(agm env work)"`) |
| `agm prompt [-p]` | — | Fast active-profile indicator `(agy:<profile>)` for PS1/Starship prompts (`-p`/`--plain` strips ANSI colors) |
| `agm completion [shell]` | — | Print autocompletion script (`bash`, `zsh`, `fish`) or pass `--install` to install for detected shells |
| `agm init-shell [shell]` | — | Install or `--print` the `agy @profile` shell wrapper and Tab completions (`bash`, `zsh`, `fish`) |

---

## 📊 Unified Account Usage & Quota (`agm usage`)

Check live 5-hour and weekly quota limits, color-coded progress bars, reset countdowns, local disk/brain size, conversations, and prompt counts across all configured Google accounts in a single concurrent dashboard:

```bash
# Live quota + local usage across all accounts (fetched concurrently)
agm usage
agm quota

# Quick view embedded inside `agm list`
agm list -u

# Inspect a single profile in detail (automatically expands verbose breakdown)
agm usage work

# Sort by highest remaining quota and show detailed reset timestamps & storage breakdown
agm usage --sort quota -v

# Other sort modes: weekly, 5h, disk, name, default
agm usage --sort weekly

# Use cached quota snapshot (default TTL: 300s) or instant offline local stats
agm usage --cached
agm usage --cached --cache-ttl 60
agm usage --local

# Machine-readable JSON output for scripts or status bars
agm usage --json
```

When live quota is fetched, `agm usage` automatically highlights the best account to switch to next:
```text
★ Best available quota: @work (work-email@company.com) — 5h: 99%, Weekly: 88%  (switch: agm switch work)
```

---

## ⚡ Simultaneous Multi-Account Execution

With `agm`, you can work across multiple Google accounts in parallel terminal tabs without logging out or causing token collisions:

```bash
# Terminal Tab 1: Personal Account
agy @personal

# Terminal Tab 2: Work Account (simultaneous session)
agy @work

# Terminal Tab 3: Auto-select whichever account currently has the highest quota
agy @best -p "Review this pull request"

# Terminal Tab 4: Alternative explicit flag syntax
agy --profile client -p "Review this pull request"
agy -P work -p "Summarize recent commits"

# Switch your global default directly to the highest-headroom account
agm switch --best
agm switch --best --cached   # Instant switch using recent cached quota
```

### Locking a Specific Shell Session
To pin an entire terminal tab to an account permanently (takes priority over directory links and global default):
```bash
eval "$(agm env work)"
# All subsequent bare agy commands in this tab run under 'work'
agy
```

### Quota-Aware Automatic Failover (`agm pool`)
`agm pool` ranks your authenticated accounts by highest remaining quota, skips profiles already at `0%`, and automatically fails over if an execution hits an error or rate limit:
```bash
agm pool -p "Generate unit tests for auth.py"
agm pool --cached -p "Generate unit tests"          # Reuse recent quota snapshot
agm pool --no-quota-sort -p "Generate unit tests"   # Try active account first without sorting
```

---

## 📂 Directory Auto-Switching (`agm link` & `.agmrc`)

Stop manually switching accounts when moving between personal side-projects and company repositories. Link any project directory to an account profile so bare `agy` or `agm run` automatically selects it—including inside subdirectories:

```bash
# Link the current directory to 'work'
cd ~/Projects/company-app
agm link work

# Or link an explicit directory path
agm link client -d ~/Projects/client-portal

# List all directory links (marks whichever link covers your cwd)
agm links

# Remove a link
agm unlink
agm unlink ~/Projects/client-portal
```

You can also commit or place a `.agmrc` file in a repository root containing just the profile name (e.g., `work`). When resolving a profile for `agy` / `agm run` without an explicit `@profile`, `agm` checks in this order:
1. `$AGM_PROFILE` in the current shell session (set via `eval "$(agm env <name>)"`)
2. `.agmrc` in the current or any parent directory
3. `directory_links` registered via `agm link` for the current or any parent directory
4. Your global active profile (`~/.config/agy-accounts/config.json`)

---

## 🛠️ Per-Profile Git Identity & Configuration (`agm config`)

By default, every shadow home symlinks your real `~/.gitconfig`. If different Google accounts correspond to different Git identities (e.g., personal GitHub vs. work Git author), configure per-profile overrides:

```bash
# Override Git author identity for the 'work' profile
agm config work git.name "Alice Developer"
agm config work git.email "alice@company.com"

# Store a note or toggle profile metadata
agm config work description "Company Enterprise Account"
agm config work auto_refresh true

# Inspect all settings or a single key for a profile
agm config work
agm config work git.email

# Unset an override (restores symlink to your real ~/.gitconfig if both name & email are unset)
agm config work --unset git.name
agm config work --unset git.email
```

When `git.name` or `git.email` is set, `agm` generates an isolated `.gitconfig` inside that profile's shadow home that `[include]`s your real `~/.gitconfig` (keeping aliases, signing, credential helpers, etc.) while overriding `[user]`.

---

## 🧹 Profile Maintenance (`agm sync`, `agm rename`, `agm clean`)

### Sync Non-Sensitive Configs Across Profiles (`agm sync`)
Share `settings.json`, custom `skills/`, and `mcp/` server configurations from one profile to another **without touching OAuth tokens or conversation history**:

```bash
# Preview what would be synced from active profile to all other profiles
agm sync --all --dry-run

# Sync from active profile to every other profile
agm sync --all

# Sync specifically from 'personal' to 'work'
agm sync personal work
```

### Rename Profiles Safely (`agm rename`)
Rename a profile (`[a-zA-Z0-9_-]+`), moving its shadow home directory, updating `config.json`, and updating `active` if it was the active profile:
```bash
agm rename bot automation
```

### Reclaim Disk Space (`agm clean`)
Remove stale `cli-*.log` logs, crash dumps (`crashes/`), and `cache/` files older than N days (default: `7` days):
```bash
# Clean files older than 7 days across all profiles
agm clean --all

# Clean files older than 14 days for a specific profile
agm clean work --days 14
```

---

## 💾 Encrypted Backup & Restore (`agm export` & `agm import`)

Migrate all configured profiles, OAuth tokens, `settings.json`, `directory_links`, and custom `.gitconfig` files to a new machine or create an encrypted archive:

```bash
# Interactive export (prompts for an optional encryption passphrase)
agm export

# Non-interactive encrypted backup (Fernet + PBKDF2-HMAC-SHA256)
agm export -o ~/backups/agm-accounts.agm -p "my-strong-passphrase"

# Unencrypted .tar.gz export (no extra dependencies required)
agm export --no-passphrase -o ~/backups/agm-plain.agm

# Restore profiles on a new machine (auto-detects encrypted AGM_ENC_V1 archives)
agm import ~/backups/agm-accounts.agm
```

*Note: Encrypted backups require the `cryptography` Python package (`pip install cryptography`). Unencrypted backups use Python's built-in `tarfile` and `gzip` modules.*

---

## 🖥️ Shell Integration, Tab Completion & Prompt (`agm completion`, `agm prompt`)

### Interactive Account Selector (`agm select`)
Run `agm select` (or `agm switch` with no arguments) to pick an account from a numbered menu with readline `Tab` completion:
```bash
agm select
```

### Interactive Shell Wrapper (`agm init-shell`)
If you installed `antigravity-manager` via `apt` (or want to configure `agy @profile` in a new shell), run:
```bash
agm init-shell          # Configures `agy()` wrapper + Tab completions for detected shells
agm init-shell --print  # Print the shell function without editing rc files
```

### Tab Autocompletion (`agm completion`)
`./install.sh` automatically configures completion for detected shells. You can also generate or install completions anytime for **Bash**, **Zsh**, and **Fish** (canonical scripts live in [completions/](completions/)):

```bash
# Install automatically for all detected shells (~/.bashrc, ~/.zshrc, Fish)
agm completion --install

# Or install/print for a specific shell
agm completion --install fish
agm completion bash
agm completion zsh
agm completion fish > ~/.config/fish/completions/agm.fish
```

### Prompt Status Indicator (`agm prompt`)
Add the active profile `(agy:work)` directly to your shell prompt (`PS1`, Starship, etc.) with minimal overhead:
```bash
# Colored output for interactive terminals
export PS1='$(agm prompt) \w \$ '

# Plain text output (no ANSI escape sequences)
agm prompt --plain
```

---

## 🔄 Persistent Active Profile Across Reboots

On standard Linux setups, restarting your machine or opening new shell tabs can revert your default CLI account back to whatever token is cached in the desktop GNOME Keyring.

`agm` solves this through a two-tier persistence layer:
1. **Dedicated State File**:
   Whenever you switch accounts using `agm switch <name>`, `agm` atomically updates `~/.config/agy-accounts/active` and clears stale desktop keyring tokens.
2. **Reboot-Safe Shell Dispatcher**:
   The `agy()` shell function in `~/.bashrc` and `~/.zshrc` delegates through `agm run`, resolving `$AGM_PROFILE`, directory links, or `~/.config/agy-accounts/active` every time you invoke `agy`.

Your active account selection remains intact across full system reboots, terminal restarts, and logout/login cycles.

---

## 🩺 System Diagnostics (`agm doctor`)

Run environment diagnostics anytime to verify complete system health, isolation, and zero duplicate-account collisions:

```bash
agm doctor
agm doctor --fix   # Auto-repair active file, .config/antigravity isolation, 0600 perms, and stale links
```

Sample Output:
```text
   ___    ____  __  ___
  / _ |  / ___//  |/  /
 / __ | / (_ // /|_/ / 
/_/ |_| \___//_/  /_/  Antigravity Multi-Account Manager v1.1.0
Simultaneous sessions, zero token collisions, automatic pooling.

Antigravity System Diagnostics (agm doctor):

┌────────────────────────────────────┬─────────────┬───────────────────────────────────────────────────────────────────────────────────────┐
│ CHECK                              │ STATUS      │ DETAILS                                                                               │
├────────────────────────────────────┼─────────────┼───────────────────────────────────────────────────────────────────────────────────────┤
│ Antigravity CLI Binary (`agy`)     │ ✔ OK        │ Found at /home/user/.local/bin/agy (Executable: True)                                 │
│ Configuration Directory            │ ✔ OK        │ Writable at ~/.config/agy-accounts                                                    │
│ Antigravity State Directory        │ ✔ Found     │ ~/.gemini/antigravity-cli                                                             │
│ User Git Configuration             │ ✔ Found     │ ~/.gitconfig (Mirrored into shadow homes)                                             │
│ Shell Integration (`agy @profile`) │ ✔ Enabled   │ Configured in Bash (~/.bashrc)                                                        │
│ Persistent Active Profile State    │ ✔ Synced    │ Tracks reboot-safe active profile at ~/.config/agy-accounts/active                     │
│ GNOME Keyring Isolation            │ ✔ Isolated  │ Desktop keyring blocked from leaking default token across profiles                    │
│ Account Profiles & Credentials     │ ✔ 2/2 Ready │ 2 active accounts ready for simultaneous execution                                    │
│ Multi-Account Identity Isolation   │ ✔ Isolated  │ All configured profiles use distinct Google accounts (zero collision)                 │
└────────────────────────────────────┴─────────────┴───────────────────────────────────────────────────────────────────────────────────────┘

✔ All systems healthy! Antigravity multi-account environment is ready.
```

---

## 🧪 Automated Testing

`agm` comes with a comprehensive test suite covering CLI dispatching, live quota parsing and caching, token decoding, shadow home mirroring, directory links, encrypted export/import, keyring isolation, and diagnostic checks:

```bash
pytest
```

Output:
```text
============================== 58 passed in 2.22s ==============================
tests/test_cli.py .......................                                [ 39%]
tests/test_core.py .............................                         [ 89%]
tests/test_doctor.py ......                                              [100%]
```

---

## 📦 Publishing APT Releases (Maintainer Guide)

[apt-release.yml](.github/workflows/apt-release.yml) automatically builds `antigravity-manager_<version>_all.deb`, signs APT metadata (`Release.gpg` / `InRelease`), attaches the `.deb` to a GitHub Release, and publishes the APT repository to `gh-pages`.

### One-Time Repository Setup
1. Generate or export a GPG signing key:
   ```bash
   gpg --full-generate-key   # Or choose an existing key
   gpg --list-secret-keys --keyid-format=long
   gpg --armor --export-secret-keys <KEY_ID>
   ```
2. In GitHub **Settings → Secrets and variables → Actions**, add:
   - `APT_GPG_PRIVATE_KEY`: the armored private key exported above
   - `APT_GPG_PASSPHRASE` *(optional)*: if your signing key has a passphrase
3. In GitHub **Settings → Pages**, set **Source** to **Deploy from a branch** → **`gh-pages`** (`/ (root)`).

### Releasing a New Version
1. Bump `__version__` in [agm/__init__.py](agm/__init__.py) and [pyproject.toml](pyproject.toml).
2. Commit and push a version tag:
   ```bash
   git tag v1.2.0
   git push origin v1.2.0
   ```
   GitHub Actions builds, tests, signs, and updates the APT repository automatically so users get the update on their next `sudo apt update && sudo apt upgrade`.

---

## 🛡️ Security & Isolation

- **Local Machine Storage**: All tokens remain strictly stored on your local machine with `0600` (`-rw-------`) permissions.
- **Encrypted Portable Backups**: `agm export -p` encrypts archives using Fernet symmetric encryption with a 100,000-iteration PBKDF2-HMAC-SHA256 key derivation (`AGM_ENC_V1`).
- **Zero Cloud Transmission**: `agm` communicates exclusively with your local `agy` binary and official Google OAuth endpoints; credentials are never sent to external servers.
- **Duplicate Collision Guard**: Automatically rejects and wipes duplicate Google account tokens during `add`, `auth`, and `run`.
- **Strict `.gitignore`**: Pre-configured to prevent credential files, tokens, or shadow homes from ever being committed to Git.
- **Desktop Secret Service Neutralization**: Secondary profiles are shielded from unauthorized token leakage from GNOME Keyring and KDE Wallet via D-Bus session masking.

---

## 📄 License

Distributed under the [MIT License](LICENSE).  
Copyright (c) 2026 Arun Roshan.
