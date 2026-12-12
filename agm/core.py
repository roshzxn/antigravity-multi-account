"""
Core profile and account management logic for Antigravity Multi-Account Manager (agm).
"""

import base64
import concurrent.futures
import datetime
import io
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from agm.models import (
    AccountProfile,
    ProfileQuota,
    QuotaBucket,
    QuotaGroup,
    TokenMetadata,
    TokenStatus,
    parse_iso_datetime,
)


def get_real_home() -> Path:
    """Return the user's true home directory, unaffected by temporary HOME overrides."""
    if "AGM_REAL_HOME" in os.environ and os.environ["AGM_REAL_HOME"]:
        return Path(os.environ["AGM_REAL_HOME"]).resolve()
    try:
        return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except Exception:
        return Path(os.path.expanduser("~")).resolve()


REAL_HOME = get_real_home()
CONFIG_DIR = REAL_HOME / ".config" / "agy-accounts"
PROFILES_DIR = CONFIG_DIR / "profiles"
CONFIG_FILE = CONFIG_DIR / "config.json"
ACTIVE_PROFILE_FILE = CONFIG_DIR / "active"

DEFAULT_GEMINI_DIR = REAL_HOME / ".gemini"
DEFAULT_CLI_DIR = DEFAULT_GEMINI_DIR / "antigravity-cli"
DEFAULT_TOKEN_FILE = DEFAULT_CLI_DIR / "antigravity-oauth-token"
DEFAULT_SETTINGS_FILE = DEFAULT_CLI_DIR / "settings.json"


def decode_jwt_payload(token_str: str) -> Dict[str, Any]:
    """Decode the payload of a JWT without external libraries."""
    if not token_str:
        return {}
    parts = token_str.strip().split(".")
    if len(parts) < 2:
        return {}
    payload_b64 = parts[1]
    # Add padding if needed
    rem = len(payload_b64) % 4
    if rem > 0:
        payload_b64 += "=" * (4 - rem)
    try:
        payload_json = base64.urlsafe_b64decode(payload_b64).decode(
            "utf-8", errors="replace"
        )
        return json.loads(payload_json)
    except Exception:
        return {}


def inspect_token_file(token_file: Path) -> TokenMetadata:
    """Read an antigravity-oauth-token file and extract typed metadata."""
    if not token_file.exists():
        return TokenMetadata(
            email="None",
            status=TokenStatus.MISSING,
            expiry_str=None,
            expiry_dt=None,
            has_refresh=False,
        )

    try:
        with open(token_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        token_info = data.get("token", {})
        id_token_str = data.get("id_token", "")
        payload = decode_jwt_payload(id_token_str) if id_token_str else {}
        if not payload and "access_token" in token_info:
            payload = decode_jwt_payload(token_info.get("access_token", ""))

        email = (
            data.get("id_token_email")
            or data.get("email")
            or payload.get("email")
            or "Unknown"
        )
        expiry_str = token_info.get("expiry")
        has_refresh = bool(token_info.get("refresh_token"))

        is_expired = False
        expiry_dt = None
        if expiry_str:
            try:
                clean_exp = expiry_str.split(".")[0]
                if "+" in expiry_str:
                    clean_exp += "+" + expiry_str.split("+")[-1]
                elif "-" in expiry_str and len(expiry_str.split("-")) > 3:
                    clean_exp += "-" + expiry_str.split("-")[-1]
                expiry_dt = datetime.datetime.fromisoformat(clean_exp)
                now = datetime.datetime.now(expiry_dt.tzinfo) if expiry_dt.tzinfo else datetime.datetime.now()
                is_expired = now > expiry_dt
            except Exception:
                pass

        if has_refresh:
            status = TokenStatus.ACTIVE_AUTO_REFRESH
        elif is_expired:
            status = TokenStatus.EXPIRED
        else:
            status = TokenStatus.ACTIVE

        return TokenMetadata(
            email=email,
            status=status,
            expiry_str=expiry_str,
            expiry_dt=expiry_dt,
            has_refresh=has_refresh,
            auth_method=data.get("auth_method", "consumer"),
            sub=payload.get("sub"),
            raw_data=data,
        )
    except Exception:
        return TokenMetadata(
            email="Error",
            status=TokenStatus.ERROR,
            expiry_str=None,
            expiry_dt=None,
            has_refresh=False,
        )


def ensure_base_dirs():
    """Ensure configuration and profile directories exist and profiles are repaired."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        initial_cfg = {
            "active_profile": "default",
            "profiles": {},
        }
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(initial_cfg, f, indent=2)
    if not ACTIVE_PROFILE_FILE.exists():
        try:
            cfg = load_config()
            active = cfg.get("active_profile", "default")
            ACTIVE_PROFILE_FILE.write_text(f"{active}\n", encoding="utf-8")
        except Exception:
            pass

    for p in PROFILES_DIR.iterdir():
        if p.is_dir():
            repair_profile_isolation(p)


def load_config() -> Dict[str, Any]:
    """Load configuration from config.json."""
    ensure_base_dirs()
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"active_profile": "default", "profiles": {}}


def save_config(cfg: Dict[str, Any]):
    """Save configuration to config.json and active state file."""
    ensure_base_dirs()
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    active = cfg.get("active_profile", "default")
    try:
        ACTIVE_PROFILE_FILE.write_text(f"{active}\n", encoding="utf-8")
    except Exception:
        pass


def get_profile_dir(profile_name: str) -> Path:
    """Return the filesystem path for a profile's shadow home."""
    return PROFILES_DIR / profile_name


def repair_profile_isolation(profile_dir: Path):
    """Ensure sensitive Antigravity config in .config is an isolated directory and not symlinked."""
    antigravity_cfg = profile_dir / ".config" / "antigravity"
    if antigravity_cfg.is_symlink():
        try:
            antigravity_cfg.unlink()
        except OSError:
            pass
    antigravity_cfg.mkdir(parents=True, exist_ok=True)


def setup_shadow_home(profile_dir: Path):
    """
    Set up a shadow home directory with symlinks to user config/tools
    while isolating the .gemini/antigravity-cli runtime directory.
    """
    profile_dir.mkdir(parents=True, exist_ok=True)

    # 1. Private Antigravity CLI and state directories for this profile
    gemini_cli_dir = profile_dir / ".gemini" / "antigravity-cli"
    gemini_cli_dir.mkdir(parents=True, exist_ok=True)
    gemini_app_dir = profile_dir / ".gemini" / "antigravity"
    gemini_app_dir.mkdir(parents=True, exist_ok=True)

    # 2. Shared Antigravity config (rules, mcp_config, projects)
    profile_gemini_config = profile_dir / ".gemini" / "config"
    real_gemini_config = REAL_HOME / ".gemini" / "config"
    if real_gemini_config.exists() and not profile_gemini_config.exists():
        try:
            profile_gemini_config.symlink_to(real_gemini_config, target_is_directory=True)
        except OSError:
            pass

    # 3. Git identity configuration: custom profile identity or symlink to user's real .gitconfig
    cfg = load_config()
    profile_info = cfg.get("profiles", {}).get(profile_dir.name, {})
    git_name = profile_info.get("git_name")
    git_email = profile_info.get("git_email")
    dest_gitconfig = profile_dir / ".gitconfig"

    if git_name or git_email:
        if dest_gitconfig.is_symlink() or dest_gitconfig.exists():
            try:
                dest_gitconfig.unlink()
            except OSError:
                pass
        real_gitconfig = REAL_HOME / ".gitconfig"
        content = ""
        if real_gitconfig.exists():
            content += f"[include]\n    path = {real_gitconfig}\n\n"
        content += "[user]\n"
        if git_name:
            content += f"    name = {git_name}\n"
        if git_email:
            content += f"    email = {git_email}\n"
        try:
            dest_gitconfig.write_text(content, encoding="utf-8")
        except OSError:
            pass
    else:
        if dest_gitconfig.is_file() and not dest_gitconfig.is_symlink():
            try:
                dest_gitconfig.unlink()
            except OSError:
                pass
        source = REAL_HOME / ".gitconfig"
        if source.exists() and not dest_gitconfig.exists():
            try:
                dest_gitconfig.symlink_to(source, target_is_directory=False)
            except OSError:
                pass

    # Essential user dotfiles for SSH, shells, toolchains
    dotfiles_to_link = [
        ".ssh",
        ".bashrc",
        ".profile",
        ".cargo",
        ".rustup",
        ".local",
    ]

    for item in dotfiles_to_link:
        source = REAL_HOME / item
        dest = profile_dir / item
        if source.exists() and not dest.exists():
            try:
                dest.symlink_to(source, target_is_directory=source.is_dir())
            except OSError:
                pass

    # 4. Mirror ~/.config subdirectories (e.g. gh, git, code) except agy-accounts & antigravity
    real_user_config = REAL_HOME / ".config"
    profile_user_config = profile_dir / ".config"
    profile_user_config.mkdir(parents=True, exist_ok=True)

    if real_user_config.exists():
        for child in real_user_config.iterdir():
            if child.name in ("agy-accounts", "antigravity"):
                continue
            dest_child = profile_user_config / child.name
            if not dest_child.exists():
                try:
                    dest_child.symlink_to(child, target_is_directory=child.is_dir())
                except OSError:
                    pass

    # Ensure antigravity in profile .config is an isolated directory
    repair_profile_isolation(profile_dir)

    # 5. Copy base settings.json if profile doesn't have one yet
    profile_settings = gemini_cli_dir / "settings.json"
    if not profile_settings.exists() and DEFAULT_SETTINGS_FILE.exists():
        try:
            shutil.copy2(DEFAULT_SETTINGS_FILE, profile_settings)
        except OSError:
            pass


def import_existing_account_if_needed() -> Optional[str]:
    """
    If this is the first run and the user already has an authenticated account
    in ~/.gemini/antigravity-cli, import it into the 'default' profile.
    Also synchronizes token metadata if 'default' email is Unknown.
    """
    ensure_base_dirs()
    cfg = load_config()

    default_dir = get_profile_dir("default")
    profile_token = default_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"

    if "default" not in cfg.get("profiles", {}):
        if DEFAULT_TOKEN_FILE.exists():
            setup_shadow_home(default_dir)
            if not profile_token.exists():
                shutil.copy2(DEFAULT_TOKEN_FILE, profile_token)
                try:
                    os.chmod(profile_token, 0o600)
                except OSError:
                    pass

            meta = inspect_token_file(profile_token)
            cfg.setdefault("profiles", {})["default"] = {
                "name": "default",
                "email": meta.email,
                "created_at": datetime.datetime.now().isoformat(),
                "last_used": datetime.datetime.now().isoformat(),
                "path": str(default_dir),
            }
            if not cfg.get("active_profile"):
                cfg["active_profile"] = "default"
            save_config(cfg)
            return "default"
    else:
        # If default profile token is missing or has Unknown email, refresh from source
        if DEFAULT_TOKEN_FILE.exists() and not profile_token.exists():
            setup_shadow_home(default_dir)
            shutil.copy2(DEFAULT_TOKEN_FILE, profile_token)
            try:
                os.chmod(profile_token, 0o600)
            except OSError:
                pass

        meta = inspect_token_file(profile_token)
        if meta.email not in ("Unknown", "None", "Error"):
            current_saved = cfg.get("profiles", {}).get("default", {}).get("email")
            if current_saved != meta.email:
                cfg.setdefault("profiles", {}).setdefault("default", {})["email"] = meta.email
                save_config(cfg)

    return None


def get_default_authenticated_profile() -> str:
    """Find a configured profile that has valid credentials, defaulting to 'default'."""
    cfg = load_config()
    active = cfg.get("active_profile", "default")

    # 1. Check active profile
    active_tok = get_profile_dir(active) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if active_tok.exists() and inspect_token_file(active_tok).status != TokenStatus.MISSING:
        return active

    # 2. Check "default" profile
    default_tok = get_profile_dir("default") / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if default_tok.exists() and inspect_token_file(default_tok).status != TokenStatus.MISSING:
        return "default"

    # 3. Check any configured profile with active credentials
    for name in cfg.get("profiles", {}).keys():
        tok = get_profile_dir(name) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        if tok.exists() and inspect_token_file(tok).status != TokenStatus.MISSING:
            return name

    # 4. Check real base token file
    if DEFAULT_TOKEN_FILE.exists():
        import_existing_account_if_needed()
        return "default"

    return "default"


def get_effective_profile(requested_name: Optional[str] = None):
    """
    Resolve the target profile to use for execution.
    - If no profile is requested (None or empty), checks $AGM_PROFILE, then directory link,
      then falls back to the global active profile.
    - If a specific profile is requested, it MUST run under that profile so credentials
      and sessions are never cross-pollinated or silently redirected.
    - If the profile does not exist, returns (None, False, error_message).

    Returns: (target_profile_name, was_redirected, error_or_reason)
    """
    import_existing_account_if_needed()
    cfg = load_config()
    profiles = cfg.get("profiles", {})

    if not requested_name:
        env_profile = os.environ.get("AGM_PROFILE")
        if env_profile and env_profile in profiles:
            return (env_profile, False, None)
        linked = resolve_directory_profile()
        if linked and linked in profiles:
            return (linked, False, None)
        active = cfg.get("active_profile", "default")
        return (active, False, None)

    if requested_name not in profiles:
        return (
            None,
            False,
            f"Profile '{requested_name}' does not exist.",
        )

    return (requested_name, False, None)


def copy_profile_credentials(src_name: str, dst_name: str) -> bool:
    """Copy authentication credentials from one profile to another."""
    cfg = load_config()
    if src_name not in cfg.get("profiles", {}):
        return False

    src_dir = get_profile_dir(src_name)
    src_token = src_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if not src_token.exists():
        return False

    dst_dir = get_profile_dir(dst_name)
    if not dst_dir.exists():
        create_profile(dst_name)

    dst_token = dst_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    shutil.copy2(src_token, dst_token)
    try:
        os.chmod(dst_token, 0o600)
    except OSError:
        pass

    update_profile_info(dst_name)
    return True


def create_profile(name: str, copy_from: Optional[str] = None) -> Path:
    """Create a new profile."""
    ensure_base_dirs()
    cfg = load_config()

    profile_dir = get_profile_dir(name)
    setup_shadow_home(profile_dir)

    target_token = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    target_settings = profile_dir / ".gemini" / "antigravity-cli" / "settings.json"

    if copy_from:
        src_profile_dir = get_profile_dir(copy_from)
        src_token = src_profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        if not src_token.exists() and copy_from == "default":
            src_token = DEFAULT_TOKEN_FILE

        if src_token.exists():
            shutil.copy2(src_token, target_token)
            try:
                os.chmod(target_token, 0o600)
            except OSError:
                pass

        src_settings = src_profile_dir / ".gemini" / "antigravity-cli" / "settings.json"
        if not src_settings.exists() and copy_from == "default":
            src_settings = DEFAULT_SETTINGS_FILE

        if src_settings.exists():
            try:
                shutil.copy2(src_settings, target_settings)
            except OSError:
                pass

    meta = inspect_token_file(target_token)

    cfg.setdefault("profiles", {})[name] = {
        "name": name,
        "email": meta.email,
        "created_at": datetime.datetime.now().isoformat(),
        "last_used": None,
        "path": str(profile_dir),
    }
    save_config(cfg)
    return profile_dir


def update_profile_info(name: str):
    """Re-inspect the profile token and update registry metadata."""
    cfg = load_config()
    if name not in cfg.get("profiles", {}):
        return
    profile_dir = get_profile_dir(name)
    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    meta = inspect_token_file(token_file)
    cfg["profiles"][name]["email"] = meta.email
    save_config(cfg)


def list_profiles() -> List[Dict[str, Any]]:
    """Return all profiles and their runtime metadata."""
    import_existing_account_if_needed()
    cfg = load_config()
    active = cfg.get("active_profile", "default")
    profiles_data = cfg.get("profiles", {})

    result = []
    for name, data in profiles_data.items():
        profile_dir = get_profile_dir(name)
        token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        meta = inspect_token_file(token_file)

        item = {
            "name": name,
            "email": meta.email if meta.email != "Unknown" else data.get("email", "Unknown"),
            "status": meta.status.value,
            "expiry": meta.expiry_str,
            "is_active": (name == active),
            "created_at": data.get("created_at"),
            "last_used": data.get("last_used"),
            "path": str(profile_dir),
        }
        result.append(item)
    return result


def switch_profile(name: str) -> bool:
    """Set the system-wide default active profile."""
    cfg = load_config()
    if name not in cfg.get("profiles", {}):
        return False

    profile_dir = get_profile_dir(name)
    src_token = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    src_settings = profile_dir / ".gemini" / "antigravity-cli" / "settings.json"

    DEFAULT_CLI_DIR.mkdir(parents=True, exist_ok=True)
    if src_token.exists():
        shutil.copy2(src_token, DEFAULT_TOKEN_FILE)
        try:
            os.chmod(DEFAULT_TOKEN_FILE, 0o600)
        except OSError:
            pass

    if src_settings.exists():
        shutil.copy2(src_settings, DEFAULT_SETTINGS_FILE)

    # Invalidate GNOME Keyring token so it does not override the switched profile
    clear_system_keyring()

    cfg["active_profile"] = name
    cfg["profiles"][name]["last_used"] = datetime.datetime.now().isoformat()
    save_config(cfg)
    return True


def delete_profile(name: str) -> bool:
    """Delete a profile, its isolated directory, links, and cached usage."""
    cfg = load_config()
    if name not in cfg.get("profiles", {}):
        return False

    profile_dir = get_profile_dir(name)
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)

    del cfg["profiles"][name]
    if cfg.get("active_profile") == name:
        remaining = list(cfg.get("profiles", {}).keys())
        cfg["active_profile"] = remaining[0] if remaining else "default"

    links = cfg.get("directory_links")
    if isinstance(links, dict):
        stale_paths = [path for path, prof in links.items() if prof == name]
        for path in stale_paths:
            del links[path]

    clear_system_keyring()
    save_config(cfg)

    cache_data = load_usage_cache()
    if name in cache_data.get("profiles", {}):
        del cache_data["profiles"][name]
        save_usage_cache(cache_data)

    return True


def get_real_dbus_address() -> Optional[str]:
    """Get the true desktop D-Bus session bus address."""
    orig = os.environ.get("AGM_ORIG_DBUS_SESSION_BUS_ADDRESS")
    if orig and orig != "unix:path=/dev/null":
        return orig
    cur = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if cur and cur != "unix:path=/dev/null":
        return cur
    try:
        uid = os.getuid()
        bus_path = Path(f"/run/user/{uid}/bus")
        if bus_path.exists():
            return f"unix:path={bus_path}"
    except Exception:
        pass
    return None


def clear_system_keyring():
    """Clear Antigravity credentials from desktop GNOME Keyring to prevent cross-account leaks."""
    real_dbus = get_real_dbus_address()
    env = os.environ.copy()
    if real_dbus:
        env["DBUS_SESSION_BUS_ADDRESS"] = real_dbus
    try:
        subprocess.run(
            ["secret-tool", "clear", "service", "gemini", "username", "antigravity"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    except Exception:
        pass


def check_duplicate_account(profile_name: str) -> Optional[Tuple[str, str]]:
    """
    Check if the token in profile_name has an email that matches an already-configured profile.
    Returns (email, other_profile_name) if duplicate found, or None if unique.
    """
    cfg = load_config()
    profile_dir = get_profile_dir(profile_name)
    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    meta = inspect_token_file(token_file)

    if meta.status == TokenStatus.MISSING or meta.email in ("None", "Unknown", "Error"):
        return None

    email_lower = meta.email.strip().lower()
    for name, pdata in cfg.get("profiles", {}).items():
        if name == profile_name:
            continue
        p_tok = get_profile_dir(name) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        p_meta = inspect_token_file(p_tok)
        other_email = (p_meta.email or pdata.get("email", "")).strip().lower()
        if other_email and other_email not in ("none", "unknown", "error") and other_email == email_lower:
            return (meta.email, name)
    return None


def clear_profile_token(profile_name: str) -> bool:
    """Remove the token file from a profile to wipe invalid or duplicate credentials."""
    profile_dir = get_profile_dir(profile_name)
    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    if token_file.exists():
        try:
            token_file.unlink()
            update_profile_info(profile_name)
            return True
        except OSError:
            pass
    return False


def get_profile_env(name: str) -> Dict[str, str]:
    """Get environment variables for executing commands in this profile."""
    profile_dir = get_profile_dir(name)
    repair_profile_isolation(profile_dir)
    env = os.environ.copy()
    env["HOME"] = str(profile_dir)
    env["AGM_PROFILE"] = name
    env["AGM_REAL_HOME"] = str(REAL_HOME)

    # Preserve real DBUS address for the browser launcher and secret-tool if needed
    real_dbus = get_real_dbus_address()
    if real_dbus:
        env["AGM_ORIG_DBUS_SESSION_BUS_ADDRESS"] = real_dbus

    # Isolate from global desktop GNOME Keyring / Secret Service so that
    # keyringAuth does not load or overwrite the default Google account token.
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/dev/null"
    return env


def setup_oauth_interceptor() -> Path:
    """
    Create an xdg-open wrapper that forces Google OAuth account selection
    and uses the user's default browser or an isolated window to prevent auto-login collisions.
    """
    bin_dir = CONFIG_DIR / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    xdg_open_script = bin_dir / "xdg-open"

    content = """#!/usr/bin/env bash
# Antigravity Multi-Account OAuth Interceptor
URL="$1"

# Restore desktop D-Bus address for browser launch if preserved
if [ -n "$AGM_ORIG_DBUS_SESSION_BUS_ADDRESS" ]; then
    export DBUS_SESSION_BUS_ADDRESS="$AGM_ORIG_DBUS_SESSION_BUS_ADDRESS"
elif [ -S "/run/user/$(id -u)/bus" ]; then
    export DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus"
fi

if [[ "$URL" == *"accounts.google.com"* ]]; then
    # 1. Force account selection parameter so Google always shows the account chooser
    if [[ "$URL" == *"prompt="* ]]; then
        if [[ "$URL" != *"select_account"* ]]; then
            URL=$(echo "$URL" | sed -E 's/prompt=([^&]*)/prompt=select_account%20\1/')
        fi
    else
        if [[ "$URL" == *"?"* ]]; then
            URL="${URL}&prompt=select_account"
        else
            URL="${URL}?prompt=select_account"
        fi
    fi

    # 2. Print clear instructions in terminal
    echo "" >&2
    echo "================================================================================" >&2
    echo "  ANTIGRAVITY GOOGLE OAUTH SIGN-IN" >&2
    echo "================================================================================" >&2
    echo "  Opening browser for Google Authentication with account chooser protection." >&2
    echo "" >&2
    echo "  Direct OAuth URL:" >&2
    echo "  $URL" >&2
    echo "" >&2
    echo "  IMPORTANT INSTRUCTIONS:" >&2
    echo "  1. An Incognito / Private window is opened so Google won't auto-pick your default account." >&2
    echo "  2. Sign into your OTHER / SECOND Google account in that window." >&2
    echo "  3. If you are already signed into your second account in a regular browser profile," >&2
    echo "     simply copy the Direct OAuth URL above and paste it into that browser tab." >&2
    echo "================================================================================" >&2
    echo "" >&2

    # 3. Detect default browser and launch in Incognito / Private mode
    DEFAULT_DESKTOP=$(xdg-settings get default-web-browser 2>/dev/null || true)

    if [ -n "$BROWSER" ] && command -v "$BROWSER" &>/dev/null; then
        "$BROWSER" --incognito "$URL" >/dev/null 2>&1 || "$BROWSER" "$URL" >/dev/null 2>&1 &
        exit 0
    fi

    if [[ "$DEFAULT_DESKTOP" == *"brave"* ]] && command -v brave-browser &>/dev/null; then
        brave-browser --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif [[ "$DEFAULT_DESKTOP" == *"chrome"* ]] && command -v google-chrome &>/dev/null; then
        google-chrome --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif [[ "$DEFAULT_DESKTOP" == *"chrome"* ]] && command -v google-chrome-stable &>/dev/null; then
        google-chrome-stable --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif [[ "$DEFAULT_DESKTOP" == *"firefox"* ]] && command -v firefox &>/dev/null; then
        firefox --private-window "$URL" >/dev/null 2>&1 &
        exit 0
    fi

    # Fallback to available browsers
    if command -v brave-browser &>/dev/null; then
        brave-browser --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif command -v google-chrome &>/dev/null; then
        google-chrome --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif command -v google-chrome-stable &>/dev/null; then
        google-chrome-stable --incognito "$URL" >/dev/null 2>&1 &
        exit 0
    elif command -v firefox &>/dev/null; then
        firefox --private-window "$URL" >/dev/null 2>&1 &
        exit 0
    fi
fi

# Fallback to system xdg-open
if [ -x /usr/bin/xdg-open ]; then
    exec /usr/bin/xdg-open "$@"
elif [ -x /bin/xdg-open ]; then
    exec /bin/xdg-open "$@"
else
    echo "Open URL in your browser: $URL" >&2
fi
"""
    with open(xdg_open_script, "w", encoding="utf-8") as f:
        f.write(content)
    try:
        os.chmod(xdg_open_script, 0o755)
    except OSError:
        pass
    return bin_dir


def run_profile_command(
    name: str,
    cmd_args: List[str],
    cwd: Optional[str] = None,
    stream_output: bool = True,
    use_interceptor: bool = False,
) -> int:
    """Run an arbitrary command under the profile's environment."""
    profile_dir = get_profile_dir(name)
    if not profile_dir.exists():
        setup_shadow_home(profile_dir)

    env = get_profile_env(name)

    if use_interceptor:
        interceptor_bin = setup_oauth_interceptor()
        env["PATH"] = f"{interceptor_bin}:{env.get('PATH', '')}"

    cfg = load_config()
    if name in cfg.get("profiles", {}):
        cfg["profiles"][name]["last_used"] = datetime.datetime.now().isoformat()
        save_config(cfg)

    exec_cwd = cwd or os.getcwd()

    if stream_output:
        proc = subprocess.run(cmd_args, env=env, cwd=exec_cwd)
        update_profile_info(name)
        return proc.returncode
    else:
        proc = subprocess.run(
            cmd_args, env=env, cwd=exec_cwd, capture_output=True, text=True
        )
        update_profile_info(name)
        return proc.returncode


def rename_profile(old_name: str, new_name: str) -> Tuple[bool, str]:
    """Rename an existing profile, its shadow home, and associated metadata."""
    cfg = load_config()
    profiles = cfg.get("profiles", {})
    if old_name not in profiles:
        return False, f"Profile '{old_name}' does not exist."

    if not new_name or not re.match(r"^[a-zA-Z0-9_\-]+$", new_name):
        return False, "New profile name must contain only letters, numbers, underscores, or hyphens."

    if new_name in profiles:
        return False, f"A profile named '{new_name}' already exists."

    old_dir = get_profile_dir(old_name)
    new_dir = get_profile_dir(new_name)

    if old_dir.exists():
        try:
            old_dir.rename(new_dir)
        except OSError as e:
            return False, f"Failed to rename directory: {e}"

    profile_data = profiles.pop(old_name)
    profile_data["name"] = new_name
    profile_data["path"] = str(new_dir)
    profiles[new_name] = profile_data

    if cfg.get("active_profile") == old_name:
        cfg["active_profile"] = new_name
        try:
            ACTIVE_PROFILE_FILE.write_text(f"{new_name}\n", encoding="utf-8")
        except Exception:
            pass

    links = cfg.get("directory_links")
    if isinstance(links, dict):
        for path, prof in list(links.items()):
            if prof == old_name:
                links[path] = new_name

    save_config(cfg)

    cache_data = load_usage_cache()
    cached_profiles = cache_data.get("profiles", {})
    if old_name in cached_profiles:
        entry = cached_profiles.pop(old_name)
        if isinstance(entry, dict):
            entry["profile"] = new_name
        cached_profiles[new_name] = entry
        save_usage_cache(cache_data)

    return True, f"Renamed profile '{old_name}' to '{new_name}'."


def sync_profile_assets(
    src_profile: str, dst_profile: str, dry_run: bool = False
) -> Tuple[bool, List[str], str]:
    """
    Synchronize non-sensitive configuration assets (settings.json, skills, mcp)
    from src_profile to dst_profile while preserving tokens and conversation history.
    """
    cfg = load_config()
    profiles = cfg.get("profiles", {})
    if src_profile not in profiles:
        return False, [], f"Source profile '{src_profile}' does not exist."
    if dst_profile not in profiles:
        return False, [], f"Destination profile '{dst_profile}' does not exist."
    if src_profile == dst_profile:
        return False, [], "Source and destination profiles cannot be the same."

    src_gemini_cli = get_profile_dir(src_profile) / ".gemini" / "antigravity-cli"
    dst_gemini_cli = get_profile_dir(dst_profile) / ".gemini" / "antigravity-cli"
    dst_gemini_cli.mkdir(parents=True, exist_ok=True)

    synced_items: List[str] = []

    # 1. settings.json
    src_settings = src_gemini_cli / "settings.json"
    dst_settings = dst_gemini_cli / "settings.json"
    if src_settings.is_file():
        synced_items.append("settings.json")
        if not dry_run:
            shutil.copy2(src_settings, dst_settings)

    # 2. skills/
    src_skills = src_gemini_cli / "skills"
    dst_skills = dst_gemini_cli / "skills"
    if src_skills.is_dir():
        synced_items.append("skills/")
        if not dry_run:
            shutil.copytree(src_skills, dst_skills, dirs_exist_ok=True)

    # 3. mcp/
    src_mcp = src_gemini_cli / "mcp"
    dst_mcp = dst_gemini_cli / "mcp"
    if src_mcp.is_dir():
        synced_items.append("mcp/")
        if not dry_run:
            shutil.copytree(src_mcp, dst_mcp, dirs_exist_ok=True)

    if not synced_items:
        return True, [], f"No transferable configuration assets found in '{src_profile}'."

    action = "Would sync" if dry_run else "Successfully synchronized"
    return True, synced_items, f"{action} assets from '{src_profile}' to '{dst_profile}'."


def clean_profile_cache(profile_name: str, max_age_days: int = 7) -> Dict[str, Any]:
    """Clean old logs, crash reports, and temporary caches in a profile."""
    profile_dir = get_profile_dir(profile_name)
    gemini_cli = profile_dir / ".gemini" / "antigravity-cli"

    cutoff_time = time.time() - (max_age_days * 86400)
    files_removed = 0
    bytes_freed = 0

    if not gemini_cli.exists():
        return {"profile": profile_name, "files_removed": 0, "bytes_freed": 0}

    # Clean logs
    log_dir = gemini_cli / "log"
    if log_dir.is_dir():
        for f in log_dir.glob("cli-*.log"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff_time:
                    bytes_freed += f.stat().st_size
                    f.unlink()
                    files_removed += 1
            except OSError:
                pass

    # Clean crashes
    crashes_dir = gemini_cli / "crashes"
    if crashes_dir.is_dir():
        for f in crashes_dir.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < cutoff_time:
                    bytes_freed += f.stat().st_size
                    f.unlink()
                    files_removed += 1
            except OSError:
                pass

    # Clean cache
    cache_dir = gemini_cli / "cache"
    if cache_dir.is_dir():
        for f in cache_dir.rglob("*"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff_time:
                    bytes_freed += f.stat().st_size
                    f.unlink()
                    files_removed += 1
            except OSError:
                pass

    return {
        "profile": profile_name,
        "files_removed": files_removed,
        "bytes_freed": bytes_freed,
    }


def clean_all_profiles_cache(max_age_days: int = 7) -> Dict[str, Any]:
    """Clean old logs and caches across all configured profiles."""
    cfg = load_config()
    total_files = 0
    total_bytes = 0
    details = []

    for name in cfg.get("profiles", {}).keys():
        res = clean_profile_cache(name, max_age_days)
        total_files += res["files_removed"]
        total_bytes += res["bytes_freed"]
        details.append(res)

    return {
        "total_files_removed": total_files,
        "total_bytes_freed": total_bytes,
        "details": details,
    }


def link_directory(dir_path: Union[str, Path], profile_name: str) -> Tuple[bool, str]:
    """Link a filesystem directory to an Antigravity account profile."""
    cfg = load_config()
    if profile_name not in cfg.get("profiles", {}):
        return False, f"Profile '{profile_name}' does not exist."

    resolved = str(Path(dir_path).expanduser().resolve())
    cfg.setdefault("directory_links", {})
    cfg["directory_links"][resolved] = profile_name
    save_config(cfg)
    return True, f"Directory '{resolved}' successfully linked to profile '{profile_name}'."


def unlink_directory(dir_path: Union[str, Path]) -> Tuple[bool, str]:
    """Unlink a filesystem directory from its profile."""
    cfg = load_config()
    resolved = str(Path(dir_path).expanduser().resolve())
    links = cfg.get("directory_links", {})
    if resolved in links:
        prof = links.pop(resolved)
        save_config(cfg)
        return True, f"Unlinked directory '{resolved}' (was linked to profile '{prof}')."
    return False, f"No link found for directory '{resolved}'."


def list_directory_links() -> Dict[str, str]:
    """Return dictionary of linked directory paths to profile names."""
    cfg = load_config()
    return dict(cfg.get("directory_links", {}))


def resolve_directory_profile(target_dir: Optional[Union[str, Path]] = None) -> Optional[str]:
    """
    Find which profile is associated with target_dir.
    Checks:
      1. .agmrc in target_dir or any parent directory.
      2. directory_links in config.json matching target_dir or any parent directory.
    """
    if target_dir is None:
        target_dir = Path.cwd()
    else:
        target_dir = Path(target_dir).expanduser()

    try:
        resolved = target_dir.resolve()
    except Exception:
        resolved = target_dir

    cfg = load_config()
    links = cfg.get("directory_links", {})
    valid_profiles = set(cfg.get("profiles", {}).keys())

    curr = resolved
    for p in [curr] + list(curr.parents):
        agmrc = p / ".agmrc"
        if agmrc.is_file():
            try:
                prof = agmrc.read_text(encoding="utf-8").strip()
                if prof in valid_profiles:
                    return prof
            except Exception:
                pass

        p_str = str(p)
        if p_str in links:
            prof = links[p_str]
            if prof in valid_profiles:
                return prof

    return None


_VALID_CONFIG_KEYS = {"git_name", "git_email", "description", "auto_refresh"}


def _normalize_config_key(key: str) -> str:
    """Normalize dotted/dashed profile config keys into canonical snake_case."""
    return key.lower().replace(".", "_").replace("-", "_")


def set_profile_config(profile_name: str, key: str, value: Any) -> Tuple[bool, str]:
    """Set a configuration property for a profile (e.g. git.name, git.email, description)."""
    cfg = load_config()
    if profile_name not in cfg.get("profiles", {}):
        return False, f"Profile '{profile_name}' does not exist."

    norm_key = _normalize_config_key(key)
    if norm_key not in _VALID_CONFIG_KEYS:
        return False, f"Invalid config key '{key}'. Valid keys: {', '.join(sorted(_VALID_CONFIG_KEYS))}"

    if norm_key == "auto_refresh":
        if isinstance(value, str):
            value = value.lower() in ("true", "1", "yes")
        else:
            value = bool(value)

    cfg["profiles"][profile_name][norm_key] = value
    save_config(cfg)

    # If git configuration was modified, refresh shadow home
    if norm_key in ("git_name", "git_email"):
        prof_dir = get_profile_dir(profile_name)
        if prof_dir.is_dir():
            setup_shadow_home(prof_dir)

    return True, f"Updated '{key}' = '{value}' for profile '{profile_name}'."


def unset_profile_config(profile_name: str, key: str) -> Tuple[bool, str]:
    """Remove a configuration property from a profile (restoring defaults such as ~/.gitconfig symlink)."""
    cfg = load_config()
    if profile_name not in cfg.get("profiles", {}):
        return False, f"Profile '{profile_name}' does not exist."

    norm_key = _normalize_config_key(key)
    if norm_key not in _VALID_CONFIG_KEYS:
        return False, f"Invalid config key '{key}'. Valid keys: {', '.join(sorted(_VALID_CONFIG_KEYS))}"

    prof_data = cfg["profiles"][profile_name]
    if norm_key not in prof_data:
        return True, f"Setting '{key}' was not set on profile '{profile_name}'."

    del prof_data[norm_key]
    save_config(cfg)

    if norm_key in ("git_name", "git_email"):
        prof_dir = get_profile_dir(profile_name)
        if prof_dir.is_dir():
            setup_shadow_home(prof_dir)

    return True, f"Removed '{key}' from profile '{profile_name}'."


def get_profile_config(profile_name: str, key: Optional[str] = None) -> Any:
    """Get configuration dictionary or specific key for a profile."""
    cfg = load_config()
    if profile_name not in cfg.get("profiles", {}):
        return None
    prof_data = cfg["profiles"][profile_name]
    if key is None:
        return dict(prof_data)
    return prof_data.get(_normalize_config_key(key))


def _get_usage_cache_file() -> Path:
    """Return the path to the usage cache file under the active CONFIG_DIR."""
    return CONFIG_DIR / "usage_cache.json"


def _dir_size_bytes(path: Path) -> int:
    """Recursively compute size in bytes of regular non-symlink files in path."""
    if not path.is_dir() or path.is_symlink():
        return 0
    total = 0
    stack = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def _count_db_conversations(db_path: Path) -> int:
    """Count conversations recorded in conversation_summaries.db using read-only SQLite."""
    if not db_path.is_file():
        return 0
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
        try:
            cur = conn.execute("SELECT COUNT(*) FROM conversation_summaries")
            row = cur.fetchone()
            return int(row[0]) if row and row[0] is not None else 0
        finally:
            conn.close()
    except Exception:
        return 0


def _count_history_prompts(history_path: Path) -> int:
    """Count non-empty prompt entries in history.jsonl."""
    if not history_path.is_file():
        return 0
    try:
        with open(history_path, "r", encoding="utf-8", errors="replace") as f:
            return sum(1 for line in f if line.strip())
    except OSError:
        return 0


def get_profile_usage(
    profile_name: str,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Collect local disk, cache, prompt, and conversation usage stats for a profile."""
    cfg_data = cfg if cfg is not None else load_config()
    active_profile = cfg_data.get("active_profile", "default")
    prof_data = cfg_data.get("profiles", {}).get(profile_name, {})

    prof_dir = get_profile_dir(profile_name)
    gemini_cli = prof_dir / ".gemini" / "antigravity-cli"

    brain_dir = gemini_cli / "brain"
    conv_dir = gemini_cli / "conversations"

    brain_bytes = _dir_size_bytes(brain_dir)
    total_bytes = _dir_size_bytes(prof_dir)
    cache_bytes = (
        _dir_size_bytes(gemini_cli / "log")
        + _dir_size_bytes(gemini_cli / "crashes")
        + _dir_size_bytes(gemini_cli / "cache")
    )

    conv_file_count = 0
    if conv_dir.is_dir():
        try:
            conv_file_count = sum(1 for f in conv_dir.iterdir() if f.suffix in (".db", ".jsonl"))
        except OSError:
            pass

    db_conv_count = _count_db_conversations(gemini_cli / "conversation_summaries.db")
    conv_count = max(conv_file_count, db_conv_count)
    prompts_count = _count_history_prompts(gemini_cli / "history.jsonl")

    tok_file = gemini_cli / "antigravity-oauth-token"
    meta = inspect_token_file(tok_file)
    email = meta.email if meta.email != "Unknown" else prof_data.get("email", "Unknown")

    return {
        "profile": profile_name,
        "email": email,
        "status": meta.status,
        "is_active": (profile_name == active_profile),
        "created_at": prof_data.get("created_at"),
        "last_used": prof_data.get("last_used"),
        "total_bytes": total_bytes,
        "brain_bytes": brain_bytes,
        "cache_bytes": cache_bytes,
        "conversations": conv_count,
        "prompts": prompts_count,
    }


def get_all_profiles_usage() -> List[Dict[str, Any]]:
    """Return local usage statistics for all configured profiles."""
    cfg = load_config()
    return [get_profile_usage(name, cfg=cfg) for name in cfg.get("profiles", {}).keys()]


_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def _strip_ansi(text: str) -> str:
    return _ANSI_ESCAPE_RE.sub("", text or "")


def _extract_json_object(text: str) -> Optional[Dict[str, Any]]:
    """Parse JSON object from CLI stdout, tolerating leading spinner or diagnostic lines."""
    clean = _strip_ansi(text).strip()
    if not clean:
        return None
    try:
        parsed = json.loads(clean)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    start = clean.find("{")
    end = clean.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(clean[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_agy_usage_output(
    profile_name: str,
    stdout: str,
    stderr: str,
    returncode: int,
) -> ProfileQuota:
    """Parse output from `agy usage --json` into a typed ProfileQuota object."""
    now_iso = _utc_now_iso()
    payload = _extract_json_object(stdout)
    combined_text = _strip_ansi(f"{stderr}\n{stdout}").strip()
    lower_text = combined_text.lower()

    if payload and payload.get("status") == "SUCCESS":
        cmd_data = payload.get("command", {}).get("data", {})
        if not isinstance(cmd_data, dict):
            cmd_data = {}

        groups: List[QuotaGroup] = []
        raw_groups = cmd_data.get("groups") or []
        if isinstance(raw_groups, list):
            for raw_group in raw_groups:
                if not isinstance(raw_group, dict):
                    continue
                buckets: List[QuotaBucket] = []
                for raw_b in raw_group.get("buckets") or []:
                    if not isinstance(raw_b, dict):
                        continue
                    raw_frac = raw_b.get("remaining_fraction")
                    try:
                        frac = float(raw_frac) if raw_frac is not None else 0.0
                    except (TypeError, ValueError):
                        frac = 0.0
                    buckets.append(
                        QuotaBucket(
                            id=str(raw_b.get("id", "")),
                            name=str(raw_b.get("name", "")),
                            window=str(raw_b.get("window", "")),
                            remaining_fraction=frac,
                            reset_time=raw_b.get("reset_time"),
                            description=raw_b.get("description"),
                        )
                    )
                groups.append(
                    QuotaGroup(
                        name=str(raw_group.get("name", "Models")),
                        description=raw_group.get("description"),
                        buckets=buckets,
                    )
                )

        return ProfileQuota(
            profile=profile_name,
            status="ok",
            groups=groups,
            description=cmd_data.get("description"),
            fetched_at=now_iso,
        )

    if "please sign in" in lower_text or "not logged in" in lower_text or "unauthenticated" in lower_text:
        return ProfileQuota(
            profile=profile_name,
            status="needs_login",
            error="Needs login",
            fetched_at=now_iso,
        )

    if "not eligible" in lower_text or "eligibility check" in lower_text:
        lines = [ln.strip() for ln in combined_text.splitlines() if ln.strip()]
        detail = lines[0] if lines else "Account is not eligible for Antigravity"
        return ProfileQuota(
            profile=profile_name,
            status="ineligible",
            error=detail[:200],
            fetched_at=now_iso,
        )

    if payload:
        err_msg = payload.get("error") or payload.get("response") or f"Status: {payload.get('status', 'error')}"
        if isinstance(err_msg, dict):
            err_msg = err_msg.get("message") or json.dumps(err_msg)
        clean_err = re.sub(r"^error:\s*", "", str(err_msg).strip(), flags=re.IGNORECASE)
        return ProfileQuota(
            profile=profile_name,
            status="error",
            error=clean_err[:120],
            fetched_at=now_iso,
        )

    lines = [ln.strip() for ln in combined_text.splitlines() if ln.strip()]
    err_detail = lines[0] if lines else f"agy exited with code {returncode}"
    err_detail = re.sub(r"^error:\s*", "", err_detail, flags=re.IGNORECASE)
    return ProfileQuota(
        profile=profile_name,
        status="error",
        error=err_detail[:120],
        fetched_at=now_iso,
    )


def get_profile_quota(profile_name: str, timeout: int = 25) -> ProfileQuota:
    """
    Fetch live Antigravity quota usage for a profile using `agy usage --json`
    under its isolated shadow home without mutating `last_used`.
    """
    profile_dir = get_profile_dir(profile_name)
    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    meta = inspect_token_file(token_file)

    if meta.status == TokenStatus.MISSING:
        return ProfileQuota(profile=profile_name, status="needs_login", error="No OAuth token")
    if meta.status == TokenStatus.EXPIRED:
        return ProfileQuota(profile=profile_name, status="expired", error="Token expired")
    if meta.status == TokenStatus.ERROR:
        return ProfileQuota(profile=profile_name, status="error", error="Invalid token file")

    agy_bin = shutil.which("agy")
    if not agy_bin:
        return ProfileQuota(
            profile=profile_name,
            status="missing_binary",
            error="`agy` binary not found in PATH",
        )

    env = get_profile_env(profile_name)
    try:
        proc = subprocess.run(
            [agy_bin, "usage", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return parse_agy_usage_output(profile_name, proc.stdout, proc.stderr, proc.returncode)
    except subprocess.TimeoutExpired:
        return ProfileQuota(
            profile=profile_name,
            status="timeout",
            error=f"Timed out after {timeout}s",
            fetched_at=_utc_now_iso(),
        )
    except OSError as exc:
        return ProfileQuota(
            profile=profile_name,
            status="error",
            error=str(exc)[:120],
            fetched_at=_utc_now_iso(),
        )


def quota_from_dict(data: Dict[str, Any]) -> ProfileQuota:
    """Reconstruct a ProfileQuota object from serialized JSON dictionary."""
    groups: List[QuotaGroup] = []
    for raw_g in data.get("groups") or []:
        if not isinstance(raw_g, dict):
            continue
        buckets: List[QuotaBucket] = []
        for raw_b in raw_g.get("buckets") or []:
            if not isinstance(raw_b, dict):
                continue
            raw_frac = raw_b.get("remaining_fraction")
            frac = float(raw_frac) if raw_frac is not None else 0.0
            buckets.append(
                QuotaBucket(
                    id=str(raw_b.get("id", "")),
                    name=str(raw_b.get("name", "")),
                    window=str(raw_b.get("window", "")),
                    remaining_fraction=frac,
                    reset_time=raw_b.get("reset_time"),
                    description=raw_b.get("description"),
                )
            )
        groups.append(
            QuotaGroup(
                name=str(raw_g.get("name", "Models")),
                description=raw_g.get("description"),
                buckets=buckets,
            )
        )
    return ProfileQuota(
        profile=str(data.get("profile", "")),
        status=str(data.get("status", "error")),
        groups=groups,
        description=data.get("description"),
        error=data.get("error"),
        fetched_at=data.get("fetched_at"),
        from_cache=bool(data.get("from_cache", False)),
    )


def load_usage_cache() -> Dict[str, Any]:
    """Load cached per-profile quota snapshots from usage_cache.json."""
    cache_file = _get_usage_cache_file()
    if not cache_file.is_file():
        return {"profiles": {}}
    try:
        with open(cache_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("profiles"), dict):
            return data
    except Exception:
        pass
    return {"profiles": {}}


def save_usage_cache(cache_data: Dict[str, Any]) -> None:
    """Persist per-profile quota snapshots to usage_cache.json."""
    ensure_base_dirs()
    cache_file = _get_usage_cache_file()
    try:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(cache_data, f, indent=2)
    except OSError:
        pass


def _is_cache_entry_fresh(entry: Dict[str, Any], max_age_seconds: int) -> bool:
    if entry.get("status") not in ("ok", "ineligible", "needs_login", "expired"):
        return False
    fetched_dt = parse_iso_datetime(entry.get("fetched_at"))
    if fetched_dt is None:
        return False
    now = datetime.datetime.now(datetime.timezone.utc)
    if fetched_dt.tzinfo is None:
        fetched_dt = fetched_dt.replace(tzinfo=datetime.timezone.utc)
    age_seconds = (now - fetched_dt).total_seconds()
    return 0 <= age_seconds <= max_age_seconds


def quota_rank_key(entry: Dict[str, Any], window: Optional[str] = None) -> Tuple[int, float, float, float, int]:
    """
    Compute a comparable descending sort key for a usage entry's quota headroom.
    Tuple shape: (has_usable_quota, primary_fraction, weekly_fraction, five_hour_fraction, is_active).
    """
    quota: Optional[ProfileQuota] = entry.get("quota")
    if quota is None or quota.status != "ok" or not quota.groups:
        return (0, -1.0, -1.0, -1.0, 0)

    primary = quota.min_fraction(window)
    if primary is None:
        primary = quota.min_fraction(None)
    if primary is None:
        return (0, -1.0, -1.0, -1.0, 0)

    min_weekly = quota.min_fraction("weekly")
    min_5h = quota.min_fraction("5h")
    weekly_score = min_weekly if min_weekly is not None else primary
    five_h_score = min_5h if min_5h is not None else primary
    usable = 1 if primary > 0.0 else 0
    active_tie = 1 if entry.get("is_active") else 0
    return (usable, primary, weekly_score, five_h_score, active_tie)


def _select_recommended_profile(entries: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Select the authenticated profile with the highest remaining quota headroom."""
    candidates: List[Tuple[Tuple[int, float, float, float, int], Dict[str, Any], ProfileQuota]] = []
    for entry in entries:
        score = quota_rank_key(entry)
        if score[0] == 0:
            continue
        quota = entry.get("quota")
        if quota is not None:
            candidates.append((score, entry, quota))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_entry, best_quota = candidates[0]

    min_5h = best_quota.min_fraction("5h")
    min_weekly = best_quota.min_fraction("weekly")
    return {
        "profile": best_entry["profile"],
        "email": best_entry["email"],
        "is_active": best_entry["is_active"],
        "min_5h_percent": round(min_5h * 100.0, 1) if min_5h is not None else None,
        "min_weekly_percent": round(min_weekly * 100.0, 1) if min_weekly is not None else None,
    }


def get_best_quota_profile(
    use_cache: bool = False,
    cache_ttl: int = 300,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """Evaluate configured profiles and return (recommended_profile_dict, full_usage_report)."""
    report = get_all_profiles_usage_details(
        include_quota=True,
        use_cache=use_cache,
        cache_ttl=cache_ttl,
        on_progress=on_progress,
    )
    return report["summary"].get("recommended_profile"), report


def get_pool_candidate_profiles(
    use_cache: bool = True,
    cache_ttl: int = 120,
    use_quota_ranking: bool = True,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[Dict[str, Any]]:
    """
    Build an ordered list of authenticated pool candidate dictionaries.
    When quota ranking is enabled, usable accounts are ordered by highest remaining quota,
    unmeasured accounts (errors/timeouts) follow as fallback, and known 0% accounts are skipped
    unless no other candidates exist.
    """
    import_existing_account_if_needed()
    cfg = load_config()
    profiles = cfg.get("profiles", {})
    active = cfg.get("active_profile", "default")

    ordered_names = list(profiles.keys())
    if active in ordered_names:
        ordered_names.remove(active)
        ordered_names.insert(0, active)

    auth_candidates: List[Dict[str, Any]] = []
    for name in ordered_names:
        tok = get_profile_dir(name) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
        meta = inspect_token_file(tok)
        if meta.status in (TokenStatus.MISSING, TokenStatus.EXPIRED, TokenStatus.ERROR):
            continue
        email = meta.email if meta.email != "Unknown" else profiles.get(name, {}).get("email", "Unknown")
        auth_candidates.append({
            "profile": name,
            "email": email,
            "is_active": (name == active),
            "quota": None,
        })

    if not auth_candidates or not use_quota_ranking:
        return auth_candidates

    report = get_all_profiles_usage_details(
        profile_names=[c["profile"] for c in auth_candidates],
        include_quota=True,
        use_cache=use_cache,
        cache_ttl=cache_ttl,
        on_progress=on_progress,
    )
    entries_by_name = {e["profile"]: e for e in report["profiles"]}

    usable: List[Dict[str, Any]] = []
    unknown: List[Dict[str, Any]] = []
    exhausted: List[Dict[str, Any]] = []

    for cand in auth_candidates:
        entry = entries_by_name.get(cand["profile"], cand)
        q: Optional[ProfileQuota] = entry.get("quota")
        if q and q.status == "ok" and q.groups:
            min_all = q.min_fraction(None)
            if min_all is not None and min_all > 0.0:
                usable.append(entry)
            else:
                exhausted.append(entry)
        elif q and q.status in ("ineligible", "needs_login", "expired"):
            continue
        else:
            unknown.append(entry)

    usable.sort(key=quota_rank_key, reverse=True)
    ranked = usable + unknown
    return ranked if ranked else exhausted


def get_all_profiles_usage_details(
    profile_names: Optional[List[str]] = None,
    include_quota: bool = True,
    use_cache: bool = False,
    cache_ttl: int = 300,
    max_workers: int = 6,
    timeout: int = 25,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Aggregate local usage/activity stats and live Antigravity quota across profiles.
    Fetches live quota concurrently across profiles using isolated shadow homes.
    """
    import_existing_account_if_needed()
    cfg = load_config()
    configured_profiles = cfg.get("profiles", {})

    if profile_names is not None:
        target_names = [p for p in profile_names if p in configured_profiles]
    else:
        target_names = list(configured_profiles.keys())

    entries: List[Dict[str, Any]] = [
        get_profile_usage(name, cfg=cfg) for name in target_names
    ]

    if include_quota and target_names:
        cache_data = load_usage_cache()
        cached_profiles = cache_data.get("profiles", {})
        quotas_by_name: Dict[str, ProfileQuota] = {}
        to_fetch: List[str] = []

        for name in target_names:
            if use_cache and name in cached_profiles and _is_cache_entry_fresh(cached_profiles[name], cache_ttl):
                q = quota_from_dict(cached_profiles[name])
                q.from_cache = True
                quotas_by_name[name] = q
            else:
                to_fetch.append(name)

        if to_fetch:
            total_fetch = len(to_fetch)
            completed = 0
            worker_count = max(1, min(total_fetch, max_workers))
            with concurrent.futures.ThreadPoolExecutor(max_workers=worker_count) as executor:
                future_map = {
                    executor.submit(get_profile_quota, name, timeout): name
                    for name in to_fetch
                }
                for future in concurrent.futures.as_completed(future_map):
                    name = future_map[future]
                    try:
                        quota_res = future.result()
                    except Exception as exc:
                        quota_res = ProfileQuota(
                            profile=name,
                            status="error",
                            error=str(exc)[:120],
                            fetched_at=_utc_now_iso(),
                        )
                    quotas_by_name[name] = quota_res
                    if quota_res.status in ("ok", "ineligible", "needs_login", "expired"):
                        cached_profiles[name] = quota_res.to_dict()
                        cached_profiles[name]["from_cache"] = False
                    completed += 1
                    if on_progress:
                        on_progress(completed, total_fetch, name)

            cache_data["profiles"] = cached_profiles
            save_usage_cache(cache_data)

        for entry in entries:
            entry["quota"] = quotas_by_name.get(entry["profile"])
    else:
        for entry in entries:
            entry["quota"] = None

    total_disk = sum(e["total_bytes"] for e in entries)
    total_brain = sum(e["brain_bytes"] for e in entries)
    total_cache = sum(e["cache_bytes"] for e in entries)
    total_convs = sum(e["conversations"] for e in entries)
    total_prompts = sum(e["prompts"] for e in entries)
    authenticated = sum(
        1
        for e in entries
        if e["status"] in (TokenStatus.ACTIVE_AUTO_REFRESH, TokenStatus.ACTIVE)
    )
    quota_ok = sum(1 for e in entries if e.get("quota") and e["quota"].status == "ok")
    needs_login = sum(
        1
        for e in entries
        if (e["status"] == TokenStatus.MISSING)
        or (e.get("quota") and e["quota"].status == "needs_login")
    )
    rate_limited = sum(
        1
        for e in entries
        if e.get("quota")
        and e["quota"].status == "ok"
        and e["quota"].min_fraction(None) is not None
        and e["quota"].min_fraction(None) <= 0.0
    )

    recommended = _select_recommended_profile(entries) if include_quota else None

    return {
        "profiles": entries,
        "summary": {
            "total_profiles": len(entries),
            "active_profile": cfg.get("active_profile", "default"),
            "authenticated_profiles": authenticated,
            "quota_ok_profiles": quota_ok,
            "needs_login_profiles": needs_login,
            "rate_limited_profiles": rate_limited,
            "total_bytes": total_disk,
            "total_brain_bytes": total_brain,
            "total_cache_bytes": total_cache,
            "total_conversations": total_convs,
            "total_prompts": total_prompts,
            "recommended_profile": recommended,
        },
    }


def export_profiles(output_file: Union[str, Path], passphrase: Optional[str] = None) -> Tuple[bool, str]:
    """
    Export all profiles, oauth tokens, settings, and configs into a portable archive.
    If passphrase is provided, the archive is encrypted with AES-256 (Fernet with PBKDF2).
    """
    ensure_base_dirs()
    output_path = Path(output_file).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        if CONFIG_FILE.exists():
            tar.add(CONFIG_FILE, arcname="config.json")

        cfg = load_config()
        for name in cfg.get("profiles", {}).keys():
            pdir = get_profile_dir(name)
            if not pdir.is_dir():
                continue

            cli_dir = pdir / ".gemini" / "antigravity-cli"
            token_file = cli_dir / "antigravity-oauth-token"
            settings_file = cli_dir / "settings.json"
            gitconfig_file = pdir / ".gitconfig"

            if token_file.exists():
                tar.add(token_file, arcname=f"profiles/{name}/antigravity-oauth-token")
            if settings_file.exists():
                tar.add(settings_file, arcname=f"profiles/{name}/settings.json")
            if gitconfig_file.is_file() and not gitconfig_file.is_symlink():
                tar.add(gitconfig_file, arcname=f"profiles/{name}/.gitconfig")

    raw_bytes = buf.getvalue()

    if passphrase:
        try:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            from cryptography.hazmat.primitives import hashes

            salt = os.urandom(16)
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=100000,
            )
            key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
            f = Fernet(key)
            encrypted = f.encrypt(raw_bytes)

            with open(output_path, "wb") as out:
                out.write(b"AGM_ENC_V1\n" + salt + b"\n" + encrypted)
            return True, f"Encrypted backup successfully exported to '{output_path}'."
        except Exception as e:
            return False, f"Encryption failed: {e}"
    else:
        with open(output_path, "wb") as out:
            out.write(raw_bytes)
        return True, f"Backup successfully exported to '{output_path}'."


def import_profiles(archive_file: Union[str, Path], passphrase: Optional[str] = None) -> Tuple[bool, str]:
    """
    Import and restore profiles, tokens, and settings from a backup archive.
    """
    archive_path = Path(archive_file).expanduser().resolve()
    if not archive_path.is_file():
        return False, f"File '{archive_path}' does not exist."

    with open(archive_path, "rb") as f:
        data = f.read()

    enc_prefix = b"AGM_ENC_V1\n"
    if data.startswith(enc_prefix):
        if not passphrase:
            return False, "This backup is encrypted. A passphrase is required."
        try:
            from cryptography.fernet import Fernet
            from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
            from cryptography.hazmat.primitives import hashes

            # Salt is always 16 raw bytes; slice by fixed offset so 0x0a bytes in salt cannot break parsing
            salt_start = len(enc_prefix)
            salt_end = salt_start + 16
            if len(data) > salt_end + 1 and data[salt_end : salt_end + 1] == b"\n":
                salt = data[salt_start:salt_end]
                encrypted = data[salt_end + 1 :]
            else:
                _, salt, encrypted = data.split(b"\n", 2)
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=100000,
            )
            key = base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))
            f = Fernet(key)
            raw_bytes = f.decrypt(encrypted)
        except Exception:
            return False, "Failed to decrypt archive. Invalid passphrase or corrupted file."
    else:
        raw_bytes = data

    try:
        buf = io.BytesIO(raw_bytes)
        with tarfile.open(fileobj=buf, mode="r:gz") as tar:
            members = tar.getmembers()
            for m in members:
                if m.name == "config.json":
                    extracted = tar.extractfile(m)
                    if extracted:
                        new_cfg = json.load(extracted)
                        curr_cfg = load_config()
                        curr_cfg.setdefault("profiles", {}).update(new_cfg.get("profiles", {}))
                        if "directory_links" in new_cfg:
                            curr_cfg.setdefault("directory_links", {}).update(new_cfg["directory_links"])
                        save_config(curr_cfg)
                elif m.name.startswith("profiles/"):
                    parts = m.name.split("/")
                    if len(parts) >= 3:
                        pname = parts[1]
                        fname = parts[2]
                        pdir = get_profile_dir(pname)
                        setup_shadow_home(pdir)
                        cli_dir = pdir / ".gemini" / "antigravity-cli"
                        cli_dir.mkdir(parents=True, exist_ok=True)
                        extracted = tar.extractfile(m)
                        if extracted:
                            if fname in ("antigravity-oauth-token", "settings.json"):
                                target_path = cli_dir / fname
                                target_path.write_bytes(extracted.read())
                                if fname == "antigravity-oauth-token":
                                    target_path.chmod(0o600)
                            elif fname == ".gitconfig":
                                target_path = pdir / fname
                                target_path.write_bytes(extracted.read())

        cfg = load_config()
        for name in cfg.get("profiles", {}).keys():
            update_profile_info(name)
            setup_shadow_home(get_profile_dir(name))

        return True, f"Successfully restored {len(cfg.get('profiles', {}))} profiles from backup."
    except Exception as e:
        return False, f"Failed to import backup: {e}"


def get_active_profile_fast() -> str:
    """Fast check for currently active profile (optimized for shell prompts)."""
    env_prof = os.environ.get("AGM_PROFILE")
    if env_prof:
        return env_prof
    try:
        if ACTIVE_PROFILE_FILE.exists():
            val = ACTIVE_PROFILE_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
    except Exception:
        pass
    return "default"


_COMPLETIONS_DIR = Path(__file__).resolve().parent.parent / "completions"


def _load_completion_script(shell: str) -> str:
    """Load completion script from the repository's completions/ directory."""
    script_path = _COMPLETIONS_DIR / f"agm.{shell}"
    if not script_path.is_file():
        raise FileNotFoundError(f"Completion script not found at {script_path}")
    return script_path.read_text(encoding="utf-8")


def get_bash_completion_script() -> str:
    return _load_completion_script("bash")


def get_zsh_completion_script() -> str:
    return _load_completion_script("zsh")


def get_fish_completion_script() -> str:
    return _load_completion_script("fish")


def get_shell_wrapper_script(shell: str = "bash") -> str:
    """Return the shell wrapper function (`agy @profile`) for bash/zsh/posix or fish."""
    if shell == "fish":
        return """function agy --description "Run Antigravity CLI with agm multi-account routing"
    if test (count $argv) -ge 1
        switch $argv[1]
            case '@*'
                set -l prof (string sub -s 2 -- $argv[1])
                agm run $prof $argv[2..-1]
                return $status
            case --profile -P
                if test (count $argv) -ge 2
                    agm run $argv[2] $argv[3..-1]
                    return $status
                end
        end
    end
    agm run $argv
end
"""
    return """agy() {
    case "${1:-}" in
        @*)
            _agm_prof="${1#@}"
            shift
            agm run "$_agm_prof" "$@"
            ;;
        --profile|-P)
            _agm_prof="${2:-}"
            if [ "$#" -ge 2 ]; then
                shift 2
            else
                shift "$#"
            fi
            agm run "$_agm_prof" "$@"
            ;;
        *)
            agm run "$@"
            ;;
    esac
}
"""


def _upsert_rc_block(
    rc_path: Path,
    marker_start: str,
    marker_end: str,
    body: str,
    extra_patterns: Tuple[str, ...] = (),
) -> None:
    """Replace any existing marked/legacy block in rc_path and append a fresh marked block."""
    content = rc_path.read_text(encoding="utf-8")
    patterns = (rf"\n?{re.escape(marker_start)}.*?{re.escape(marker_end)}\n?",) + extra_patterns
    for pat in patterns:
        content = re.sub(pat, "", content, flags=re.DOTALL)
    if content and not content.endswith("\n"):
        content += "\n"
    content += f"\n{marker_start}\n{body.strip()}\n{marker_end}\n"
    rc_path.write_text(content, encoding="utf-8")


def install_shell_completions(target_shell: Optional[str] = None) -> Tuple[bool, str]:
    """Install shell completion hooks for bash (~/.bashrc), zsh (~/.zshrc), and/or fish."""
    real_home = REAL_HOME
    installed_files = []

    bash_rc = real_home / ".bashrc"
    zsh_rc = real_home / ".zshrc"
    custom_zsh_comp = real_home / ".local" / "share" / "zsh" / "agm-completion.zsh"
    fish_dir = real_home / ".config" / "fish"
    fish_comp_file = fish_dir / "completions" / "agm.fish"

    rc_targets = []
    if target_shell in ("bash", None) and bash_rc.exists():
        rc_targets.append((bash_rc, get_bash_completion_script()))
    update_custom_zsh = False
    if target_shell in ("zsh", None) and zsh_rc.exists():
        try:
            zsh_text = zsh_rc.read_text(encoding="utf-8")
        except Exception:
            zsh_text = ""
        if custom_zsh_comp.is_file() and "agm-completion.zsh" in zsh_text:
            update_custom_zsh = True
        else:
            rc_targets.append((zsh_rc, get_zsh_completion_script()))

    install_fish = (target_shell == "fish") or (target_shell is None and fish_dir.is_dir())

    if not rc_targets and not update_custom_zsh and not install_fish:
        return False, "No supported shell configuration (~/.bashrc, ~/.zshrc, or ~/.config/fish) found."

    marker_start = "# Antigravity Multi-Account Completion"
    marker_end = "# End Antigravity Multi-Account Completion"
    legacy_pats = (
        rf"\n?{re.escape(marker_start)}.*?complete -F _agy_completions agy[^\n]*\n?",
        rf"\n?{re.escape(marker_start)}.*?compdef _agy agy[^\n]*\n?",
    )

    for rc_path, script in rc_targets:
        try:
            _upsert_rc_block(rc_path, marker_start, marker_end, script, extra_patterns=legacy_pats)
            installed_files.append(str(rc_path.name))
        except Exception as e:
            return False, f"Failed to update {rc_path}: {e}"

    if update_custom_zsh:
        try:
            custom_zsh_comp.write_text(get_zsh_completion_script(), encoding="utf-8")
            installed_files.append("agm-completion.zsh")
        except Exception as e:
            return False, f"Failed to update {custom_zsh_comp}: {e}"

    if install_fish:
        try:
            fish_comp_file.parent.mkdir(parents=True, exist_ok=True)
            fish_comp_file.write_text(get_fish_completion_script(), encoding="utf-8")
            installed_files.append("fish/completions/agm.fish")
        except Exception as e:
            return False, f"Failed to write {fish_comp_file}: {e}"

    return True, f"Installed autocompletion in: {', '.join(installed_files)}"


def install_shell_integration(target_shell: Optional[str] = None) -> Tuple[bool, str]:
    """Install `agy @profile` shell wrapper and completions into the user's shell configs."""
    real_home = REAL_HOME
    updated = []

    shared_env = real_home / ".config" / "shell" / "env.sh"
    shared_has_agy = False
    if shared_env.is_file():
        try:
            shared_has_agy = "agy()" in shared_env.read_text(encoding="utf-8")
        except Exception:
            pass

    marker_start = "# Antigravity Multi-Account Integration"
    marker_end = "# End Antigravity Multi-Account Integration"
    legacy_pats = (
        rf"\n?{re.escape(marker_start)}.*?complete -F _agy_completions agy[^\n]*\n?",
        rf"\n?{re.escape(marker_start)}.*?\n\}}\n?",
    )
    wrapper_posix = get_shell_wrapper_script("bash")

    if not shared_has_agy:
        for shell_name, rc_path in [("bash", real_home / ".bashrc"), ("zsh", real_home / ".zshrc")]:
            if target_shell in (shell_name, None) and rc_path.exists():
                try:
                    _upsert_rc_block(rc_path, marker_start, marker_end, wrapper_posix, extra_patterns=legacy_pats)
                    updated.append(rc_path.name)
                except Exception as e:
                    return False, f"Failed to update {rc_path}: {e}"
    elif target_shell in ("bash", "zsh", None):
        updated.append("~/.config/shell/env.sh (already configured)")

    fish_dir = real_home / ".config" / "fish"
    if (target_shell == "fish") or (target_shell is None and fish_dir.is_dir()):
        fish_fn = fish_dir / "functions" / "agy.fish"
        try:
            fish_fn.parent.mkdir(parents=True, exist_ok=True)
            fish_fn.write_text(get_shell_wrapper_script("fish"), encoding="utf-8")
            updated.append("fish/functions/agy.fish")
        except Exception as e:
            return False, f"Failed to write {fish_fn}: {e}"

    comp_ok, comp_msg = install_shell_completions(target_shell)
    if not updated and not comp_ok:
        return False, "No supported shell configuration (~/.bashrc, ~/.zshrc, or ~/.config/fish) found."

    parts = []
    if updated:
        parts.append(f"wrapper in {', '.join(updated)}")
    if comp_ok:
        parts.append(comp_msg.lower())
    return True, "Configured shell integration: " + "; ".join(parts)


