"""
System diagnostics and environment health checker for Antigravity Multi-Account Manager.
"""

from pathlib import Path
import os
import shutil
import stat
from typing import List, Tuple

from agm.models import HealthCheckItem
from agm.ui import BOLD, GREEN, RED, RESET, YELLOW, DIM, colorize, render_table


def run_doctor_checks(core_module) -> List[HealthCheckItem]:
    """Execute all system health checks."""
    checks: List[HealthCheckItem] = []

    # 1. Check Antigravity CLI binary
    agy_path = shutil.which("agy")
    if agy_path:
        is_exec = os.access(agy_path, os.X_OK)
        checks.append(
            HealthCheckItem(
                name="Antigravity CLI Binary (`agy`)",
                passed=is_exec,
                status="OK" if is_exec else "Permission Issue",
                details=f"Found at {agy_path} (Executable: {is_exec})",
            )
        )
    else:
        checks.append(
            HealthCheckItem(
                name="Antigravity CLI Binary (`agy`)",
                passed=False,
                status="Missing",
                details="`agy` executable not found in PATH",
            )
        )

    # 2. Base Configuration Directory
    config_dir = core_module.CONFIG_DIR
    can_write_config = os.access(config_dir.parent, os.W_OK) if not config_dir.exists() else os.access(config_dir, os.W_OK)
    checks.append(
        HealthCheckItem(
            name="Configuration Directory",
            passed=can_write_config,
            status="OK" if can_write_config else "Permission Denied",
            details=f"Writable at {config_dir}",
        )
    )

    # 3. Base Antigravity Runtime Directory
    cli_dir = core_module.DEFAULT_CLI_DIR
    checks.append(
        HealthCheckItem(
            name="Antigravity State Directory",
            passed=cli_dir.exists(),
            status="Found" if cli_dir.exists() else "Not Found",
            details=f"{cli_dir}",
        )
    )

    # 4. User System Dotfiles
    real_home = core_module.REAL_HOME
    gitconfig = real_home / ".gitconfig"
    checks.append(
        HealthCheckItem(
            name="User Git Configuration",
            passed=gitconfig.exists(),
            status="Found" if gitconfig.exists() else "Missing",
            details=f"{gitconfig} (Mirrored into shadow homes)",
        )
    )

    # 5. Shell Integration across Bash, Zsh, Fish, shared shell env, and system profile.d
    configured_shells = []
    for label, rc_path in [
        ("Bash (~/.bashrc)", real_home / ".bashrc"),
        ("Zsh (~/.zshrc)", real_home / ".zshrc"),
        ("Shared Shell (~/.config/shell/env.sh)", real_home / ".config" / "shell" / "env.sh"),
        ("Shell Aliases (~/.config/shell/aliases.sh)", real_home / ".config" / "shell" / "aliases.sh"),
        ("Bash Aliases (~/.bash_aliases)", real_home / ".bash_aliases"),
        ("System Profile (/etc/profile.d/antigravity-manager.sh)", Path("/etc/profile.d/antigravity-manager.sh")),
    ]:
        if rc_path.exists():
            try:
                content = rc_path.read_text(encoding="utf-8")
                if "agy()" in content and "agm run" in content:
                    configured_shells.append(label)
            except Exception:
                pass

    fish_candidates = [
        real_home / ".config" / "fish" / "config.fish",
        real_home / ".config" / "fish" / "functions" / "agy.fish",
    ]
    for fish_path in fish_candidates:
        if fish_path.exists():
            try:
                content = fish_path.read_text(encoding="utf-8")
                if "function agy" in content and "agm run" in content:
                    configured_shells.append("Fish")
                    break
            except Exception:
                pass

    has_integration = len(configured_shells) > 0
    checks.append(
        HealthCheckItem(
            name="Shell Integration (`agy @profile`)",
            passed=has_integration,
            status="Enabled" if has_integration else "Not Configured",
            details=(
                f"Configured in {', '.join(configured_shells)}"
                if has_integration
                else "Run `agm init-shell` or `./install.sh` to configure `agy()` wrapper"
            ),
        )
    )

    # 6. Active Profile State File
    active_file = core_module.ACTIVE_PROFILE_FILE
    has_active_file = active_file.exists()
    checks.append(
        HealthCheckItem(
            name="Persistent Active Profile State",
            passed=has_active_file,
            status="Synced" if has_active_file else "Missing",
            details=f"Tracks reboot-safe active profile at {active_file}",
        )
    )

    # 7. Keyring & Config Isolation Health
    test_env = core_module.get_profile_env("default")
    is_keyring_isolated = test_env.get("DBUS_SESSION_BUS_ADDRESS") == "unix:path=/dev/null"
    checks.append(
        HealthCheckItem(
            name="GNOME Keyring Isolation",
            passed=is_keyring_isolated,
            status="Isolated" if is_keyring_isolated else "Vulnerable",
            details="Desktop keyring blocked from leaking default token across profiles",
        )
    )

    # 8. Profile Tokens Health
    profiles = core_module.list_profiles()
    valid_count = 0
    total_profiles = len(profiles)
    seen_emails = {}
    duplicate_profiles = []

    for p in profiles:
        if "Active" in p["status"]:
            valid_count += 1
        em = (p.get("email") or "").strip().lower()
        if em and em not in ("none", "unknown", "error"):
            if em in seen_emails:
                duplicate_profiles.append((seen_emails[em], p["name"], em))
            else:
                seen_emails[em] = p["name"]

    checks.append(
        HealthCheckItem(
            name="Account Profiles & Credentials",
            passed=(total_profiles > 0 and valid_count > 0),
            status=f"{valid_count}/{total_profiles} Ready",
            details=f"{valid_count} active accounts ready for simultaneous execution",
        )
    )

    # 9. Duplicate Account Collision Check
    has_dup = len(duplicate_profiles) > 0
    if has_dup:
        dup_desc = ", ".join(f"'{p1}' & '{p2}' ({em})" for p1, p2, em in duplicate_profiles)
        checks.append(
            HealthCheckItem(
                name="Duplicate Account Collision",
                passed=False,
                status="Collision",
                details=f"Profiles share same account: {dup_desc}. Run `agm auth <profile>` to re-login.",
            )
        )
    else:
        checks.append(
            HealthCheckItem(
                name="Multi-Account Identity Isolation",
                passed=True,
                status="Isolated",
                details="All configured profiles use distinct Google accounts (zero collision)",
            )
        )

    return checks


def fix_doctor_issues(core_module) -> List[str]:
    """Repair safe, deterministic environment state issues and return descriptions of actions taken."""
    actions: List[str] = []
    core_module.ensure_base_dirs()
    cfg = core_module.load_config()
    profiles = cfg.get("profiles", {})

    # 1. Repair active profile pointer and sync active file
    active = cfg.get("active_profile", "default")
    if profiles and active not in profiles:
        new_active = "default" if "default" in profiles else next(iter(profiles))
        cfg["active_profile"] = new_active
        core_module.save_config(cfg)
        actions.append(f"Updated invalid active profile '{active}' to '{new_active}'.")
        active = new_active

    active_file = core_module.ACTIVE_PROFILE_FILE
    if not active_file.exists() or active_file.read_text(encoding="utf-8").strip() != active:
        try:
            active_file.write_text(f"{active}\n", encoding="utf-8")
            actions.append(f"Synchronized active profile state file at {active_file}.")
        except OSError:
            pass

    # 2. Repair shadow home isolation & enforce 0600 token permissions
    if core_module.PROFILES_DIR.is_dir():
        for prof_dir in core_module.PROFILES_DIR.iterdir():
            if not prof_dir.is_dir():
                continue
            antigravity_cfg = prof_dir / ".config" / "antigravity"
            if antigravity_cfg.is_symlink():
                core_module.repair_profile_isolation(prof_dir)
                actions.append(f"Replaced symlinked .config/antigravity with isolated directory for '{prof_dir.name}'.")

            tok_file = prof_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
            if tok_file.is_file():
                try:
                    mode = stat.S_IMODE(tok_file.stat().st_mode)
                    if mode != 0o600:
                        os.chmod(tok_file, 0o600)
                        actions.append(f"Secured token file permissions (0600) for '{prof_dir.name}'.")
                except OSError:
                    pass

    # 3. Prune stale directory links (missing profile or missing directory)
    links = cfg.get("directory_links", {})
    if isinstance(links, dict) and links:
        stale: List[Tuple[str, str]] = [
            (d, p) for d, p in links.items() if p not in profiles or not Path(d).exists()
        ]
        if stale:
            for d, _ in stale:
                del links[d]
            core_module.save_config(cfg)
            actions.append(f"Removed {len(stale)} stale directory link(s).")

    return actions


def print_doctor_report(checks: List[HealthCheckItem]):
    """Print formatted doctor diagnostic report."""
    print(f"\n{BOLD}Antigravity System Diagnostics (agm doctor):{RESET}\n")

    headers = ["CHECK", "STATUS", "DETAILS"]
    rows = []
    all_passed = True

    for c in checks:
        if c.passed:
            status_str = colorize(f"✔ {c.status}", GREEN + BOLD)
        else:
            all_passed = False
            status_str = colorize(f"✖ {c.status}", RED + BOLD)
        rows.append([c.name, status_str, c.details])

    render_table(headers, rows, alignments=["L", "L", "L"])

    print()
    if all_passed:
        print(colorize("✔ All systems healthy! Antigravity multi-account environment is ready.", GREEN + BOLD))
    else:
        print(colorize("⚠ Some checks had warnings. Please review the table above.", YELLOW + BOLD))
    print()
