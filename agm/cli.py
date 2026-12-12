"""
Command Line Interface for Antigravity Multi-Account Manager (agm).
"""

import argparse
import datetime
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Tuple

from agm import __version__, core
from agm.doctor import fix_doctor_issues, print_doctor_report, run_doctor_checks
from agm.models import ProfileQuota, QuotaGroup, TokenStatus
from agm.ui import (
    BOLD,
    CYAN,
    DIM,
    GREEN,
    RED,
    RESET,
    YELLOW,
    badge,
    colorize,
    format_bytes,
    format_local_reset_time,
    format_quota_cell,
    format_relative_age,
    is_color_enabled,
    print_banner,
    print_step,
    render_table,
    setup_readline_completion,
)


def _format_last_used(last_used: Optional[str]) -> str:
    """Format an ISO timestamp into YYYY-MM-DD or 'Never'."""
    if not last_used:
        return "Never"
    try:
        return last_used.split("T")[0]
    except Exception:
        return str(last_used)


def _format_quota_error(quota: Optional[ProfileQuota], fallback_status: Optional[TokenStatus] = None) -> str:
    """Render a compact colored status when live quota is unavailable."""
    if quota is None:
        return badge(fallback_status.value) if fallback_status else colorize("—", DIM)
    if quota.status == "needs_login":
        return colorize("○ Needs Login", YELLOW)
    if quota.status == "ineligible":
        return colorize("✖ Not Eligible", RED)
    if quota.status == "expired":
        return colorize("⚠ Expired", RED + BOLD)
    if quota.status == "timeout":
        return colorize("⏱ Timeout", YELLOW + BOLD)
    if quota.status == "missing_binary":
        return colorize("✖ Missing agy", RED)
    err = quota.error or "Error"
    return colorize(f"✖ {err[:24]}", RED)


def _extract_group_buckets(grp: QuotaGroup):
    """Extract (5h_bucket, weekly_bucket) from a QuotaGroup with graceful fallback."""
    b_5h = grp.get_bucket("5h")
    b_weekly = grp.get_bucket("weekly")
    if b_5h is None and b_weekly is None and grp.buckets:
        b_5h = grp.buckets[0]
        if len(grp.buckets) > 1:
            b_weekly = grp.buckets[1]
    return b_5h, b_weekly


def _make_progress_printer(enabled: bool) -> Tuple[Optional[Callable[[int, int, str], None]], Callable[[], None]]:
    """Create a TTY-safe stderr progress callback and cleanup function."""
    if not enabled or not sys.stderr.isatty():
        return None, (lambda: None)

    def on_progress(done: int, total: int, profile_name: str):
        msg = f"\r{colorize('⠋', CYAN)} Fetching account quota ({done}/{total}): {profile_name}...\033[K"
        sys.stderr.write(msg)
        sys.stderr.flush()

    def clear():
        sys.stderr.write("\r\033[K")
        sys.stderr.flush()

    sys.stderr.write(f"{colorize('⠋', CYAN)} Fetching live quota across profiles...\033[K")
    sys.stderr.flush()
    return on_progress, clear


def cmd_list(args: Optional[argparse.Namespace] = None):
    """List all configured Google accounts and profiles."""
    if args and getattr(args, "names_only", False):
        cfg = core.load_config()
        for name in cfg.get("profiles", {}).keys():
            print(name)
        return

    profiles = core.list_profiles()

    if not profiles:
        print(colorize("No Antigravity accounts configured yet.", YELLOW))
        print("Run `agm add <profile_name>` to add your first account.")
        return

    with_usage = bool(args and getattr(args, "usage", False))
    quotas_by_name: Dict[str, ProfileQuota] = {}
    if with_usage:
        on_progress, clear_progress = _make_progress_printer(True)
        try:
            report = core.get_all_profiles_usage_details(
                include_quota=True,
                on_progress=on_progress,
            )
            for entry in report["profiles"]:
                if entry.get("quota") is not None:
                    quotas_by_name[entry["profile"]] = entry["quota"]
        finally:
            clear_progress()

    print_banner()
    print(f"{BOLD}Configured Google Accounts & Profiles:{RESET}\n")

    headers = ["ACTIVE", "PROFILE", "GOOGLE ACCOUNT", "STATUS", "LAST USED"]
    alignments = ["C", "L", "L", "L", "L"]
    if with_usage:
        headers.extend(["5H QUOTA", "WEEKLY QUOTA"])
        alignments.extend(["L", "L"])

    rows = []

    for p in profiles:
        active_mark = colorize("● active", GREEN + BOLD) if p["is_active"] else ""
        name_str = colorize(p["name"], CYAN + BOLD) if p["is_active"] else p["name"]
        email_str = p["email"]
        status_badge = badge(p["status"])
        last_used = _format_last_used(p["last_used"])

        row = [active_mark, name_str, email_str, status_badge, last_used]
        if with_usage:
            q = quotas_by_name.get(p["name"])
            if q and q.status == "ok" and q.groups:
                b_5h, b_weekly = _extract_group_buckets(q.groups[0])
                c_5h = format_quota_cell(b_5h.remaining_fraction, b_5h.reset_time) if b_5h else colorize("—", DIM)
                c_wk = format_quota_cell(b_weekly.remaining_fraction, b_weekly.reset_time) if b_weekly else colorize("—", DIM)
                row.extend([c_5h, c_wk])
            else:
                row.extend([_format_quota_error(q), colorize("—", DIM)])
        rows.append(row)

    render_table(headers, rows, alignments=alignments)

    print()
    current_env = os.environ.get("AGM_PROFILE")
    if current_env:
        print(colorize(f"Current terminal session pinned to: {current_env}", YELLOW + BOLD))
    print(colorize("Simultaneous execution:  agm run <profile> [agy args...] (or agy @<profile>)", DIM))
    print(colorize("All accounts usage:      agm usage", DIM))
    print(colorize("Global default switch:   agm switch <profile>", DIM))
    print(colorize("System health check:     agm doctor\n", DIM))


def cmd_add(args: argparse.Namespace):
    """Add a new profile with an interactive, friendly guide."""
    core.import_existing_account_if_needed()
    name = args.name
    cfg = core.load_config()

    if name in cfg.get("profiles", {}):
        print(colorize(f"Profile '{name}' already exists.", YELLOW + BOLD))
        print(f"To launch this profile, run: `agm run {name}` (or `agy @{name}`)")
        return

    print_banner()
    print(f"{BOLD}Adding New Google Account Profile: {colorize(name, CYAN + BOLD)}{RESET}")

    print_step(1, 3, "Provisioning Isolated Environment")
    profile_dir = core.create_profile(name, copy_from=args.copy_from)
    print(f"  ✔ Shadow filesystem initialized at: {colorize(profile_dir, DIM)}")
    print("  ✔ Linked developer tools: ~/.gitconfig, ~/.ssh, ~/.cargo, ~/.config/gh")

    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"

    if getattr(args, "token_file", None):
        import shutil
        from pathlib import Path
        src_path = Path(args.token_file).expanduser().resolve()

        if not src_path.exists():
            print(colorize(f"\nError: Token file '{args.token_file}' not found.", RED + BOLD))
            sys.exit(1)
        shutil.copy2(src_path, token_file)
        try:
            os.chmod(token_file, 0o600)
        except OSError:
            pass
        core.update_profile_info(name)
        meta = core.inspect_token_file(token_file)
        print(colorize(f"\n✔ Successfully imported token for: {meta.email}", GREEN + BOLD))
        print(f"✔ Ready for simultaneous use! Launch anytime via: {colorize('agy @' + name, CYAN + BOLD)}")
        return

    if args.copy_from:
        core.update_profile_info(name)
        meta = core.inspect_token_file(token_file)
        print(colorize(f"\n✔ Copied credentials from '{args.copy_from}' ({meta.email})", GREEN + BOLD))
        return

    if args.no_login:
        print_step(2, 3, "Skipping Login (--no-login)")
        print(colorize(f"Profile '{name}' created in waiting state.", YELLOW))
        print(f"When ready to sign in, run: `agm run {name}`")
        return

    print_step(2, 3, "Google OAuth Authentication")
    print("  Antigravity will launch Google sign-in with account chooser protection:")
    print(f"  {CYAN}● Incognito / Private Window{RESET} will open to prevent auto-login.")
    print(f"  {CYAN}● Account Selector forced{RESET} so Google displays the account chooser.")
    print(f"  ● Please sign into your {BOLD}OTHER / SECOND Google account{RESET}.")
    print(f"  ● Once signed in via browser, exit Antigravity ({CYAN}/exit{RESET} or {CYAN}Ctrl+C{RESET}) to finish.")
    print(f"\nPress {colorize('Enter', BOLD)} to begin sign-in...")

    try:
        input()
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.")
        return

    # Run agy with our OAuth interceptor to force account selection & incognito mode
    try:
        core.run_profile_command(name, ["agy"], stream_output=True, use_interceptor=True)
    except KeyboardInterrupt:
        print("\n\n" + colorize("Returned from Antigravity session.", DIM))

    print_step(3, 3, "Verifying Credentials")
    core.update_profile_info(name)
    meta = core.inspect_token_file(token_file)

    if meta.status != TokenStatus.MISSING and meta.email != "None":
        dup_info = core.check_duplicate_account(name)
        if dup_info:
            dup_email, other_profile = dup_info
            core.clear_profile_token(name)
            print(colorize(f"\n❌ Duplicate Account Blocked: Authenticated as '{dup_email}'", RED + BOLD))
            print(f"This Google account is ALREADY used by profile '{colorize(other_profile, CYAN + BOLD)}'!")
            print("Your browser automatically selected your existing Google account instead of your other account.")
            print("The duplicate token was removed to prevent multi-account session collision.")
            print(f"\nTo retry with your secondary Google account:")
            print(f"  1. Run: {CYAN}agm auth {name}{RESET}")
            print("  2. In the browser Account Chooser, click 'Use another account' or select your OTHER account.\n")
        else:
            print(colorize(f"\n✔ Successfully authenticated as: {meta.email}", GREEN + BOLD))
            print(f"✔ Ready for simultaneous use! Launch anytime via: {colorize('agy @' + name, CYAN + BOLD)}\n")
    else:
        print(colorize(f"\nAuthentication incomplete. Run `agm auth {name}` to complete login.", YELLOW + BOLD))


def cmd_auth(args: argparse.Namespace):
    """Authenticate or re-authenticate an existing profile."""
    core.import_existing_account_if_needed()
    name = args.profile
    cfg = core.load_config()

    if name not in cfg.get("profiles", {}):
        print(colorize(f"Error: Profile '{name}' does not exist.", RED + BOLD))
        print(f"Create it first with: `agm add {name}`")
        sys.exit(1)

    profile_dir = core.get_profile_dir(name)
    token_file = profile_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"

    print_banner()
    print(f"{BOLD}Authenticating Profile: {colorize(name, CYAN + BOLD)}{RESET}")
    print("  Antigravity will launch Google sign-in with account chooser protection:")
    print(f"  ● Please sign into or choose your {BOLD}Google account for this profile{RESET}.")
    print(f"  ● Once signed in via browser, exit Antigravity ({CYAN}/exit{RESET} or {CYAN}Ctrl+C{RESET}) to finish.")
    print(f"\nPress {colorize('Enter', BOLD)} to begin sign-in...")

    try:
        input()
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.")
        return

    try:
        core.run_profile_command(name, ["agy"], stream_output=True, use_interceptor=True)
    except KeyboardInterrupt:
        print("\n\n" + colorize("Returned from Antigravity session.", DIM))

    core.update_profile_info(name)
    meta = core.inspect_token_file(token_file)

    if meta.status != TokenStatus.MISSING and meta.email != "None":
        dup_info = core.check_duplicate_account(name)
        if dup_info:
            dup_email, other_profile = dup_info
            core.clear_profile_token(name)
            print(colorize(f"\n❌ Duplicate Account Blocked: Authenticated as '{dup_email}'", RED + BOLD))
            print(f"This Google account is ALREADY used by profile '{colorize(other_profile, CYAN + BOLD)}'!")
            print("Your browser automatically selected your existing Google account instead of your other account.")
            print("The duplicate token was removed to prevent multi-account session collision.")
            print(f"\nTo retry, run: {CYAN}agm auth {name}{RESET}")
            sys.exit(1)
        else:
            print(colorize(f"\n✔ Successfully authenticated as: {meta.email}", GREEN + BOLD))
            print(f"✔ Ready for use! Launch anytime via: {colorize('agy @' + name, CYAN + BOLD)}\n")
    else:
        print(colorize(f"\nAuthentication incomplete. Run `agm auth {name}` to complete login.", YELLOW + BOLD))


def _format_quota_summary(five_h: Optional[float], weekly: Optional[float]) -> str:
    """Format 5h and weekly quota percentages cleanly for status lines."""
    five_str = f"{int(round(five_h))}%" if five_h is not None else "N/A"
    wk_str = f"{int(round(weekly))}%" if weekly is not None else "N/A"
    return f"5h: {five_str}, Weekly: {wk_str}"


def cmd_run(args: argparse.Namespace, extra_args: List[str]):
    """Run agy within the specified profile's environment."""
    core.import_existing_account_if_needed()

    requested_profile = args.profile
    # If the user ran `agm run -p "prompt"`: args.profile might start with '-'
    if requested_profile and requested_profile.startswith("-"):
        extra_args.insert(0, requested_profile)
        requested_profile = None

    # Strip redundant 'agy' if provided (e.g. `agm run default agy -p "hello"`)
    if extra_args and extra_args[0] == "agy":
        extra_args = extra_args[1:]

    cfg = core.load_config()
    profiles = cfg.get("profiles", {})

    if requested_profile == "best" and "best" not in profiles:
        on_progress, clear_progress = _make_progress_printer(True)
        try:
            rec, _ = core.get_best_quota_profile(use_cache=False, on_progress=on_progress)
        finally:
            clear_progress()
        if not rec:
            print(colorize("Error: No authenticated profile with available quota found.", RED + BOLD), file=sys.stderr)
            sys.exit(1)
        requested_profile = rec["profile"]
        summary_str = _format_quota_summary(rec.get("min_5h_percent"), rec.get("min_weekly_percent"))
        print(
            colorize(
                f"★ Auto-selected best available quota: @{requested_profile} ({rec['email']}) — {summary_str}",
                GREEN + BOLD,
            )
        )
    elif not requested_profile:
        env_prof = os.environ.get("AGM_PROFILE")
        if not (env_prof and env_prof in profiles):
            linked = core.resolve_directory_profile(Path.cwd())
            if linked and linked in profiles:
                print(colorize(f"ℹ Auto-detected directory link for '{Path.cwd().name}': running as @{linked}", CYAN))

    target_profile, _, err_msg = core.get_effective_profile(requested_profile)

    if err_msg:
        print(colorize(f"Error: {err_msg}", RED + BOLD), file=sys.stderr)
        cfg = core.load_config()
        available = ", ".join(cfg.get("profiles", {}).keys())
        print(f"Available profiles: {available}", file=sys.stderr)
        print(f"Create it with: `agm add {requested_profile}`", file=sys.stderr)
        sys.exit(1)

    cmd = ["agy"] + extra_args
    ret = core.run_profile_command(target_profile, cmd, stream_output=True, use_interceptor=True)

    # After session exits, check if a login occurred and if it was a duplicate
    dup_info = core.check_duplicate_account(target_profile)
    if dup_info:
        dup_email, other_profile = dup_info
        core.clear_profile_token(target_profile)
        print(
            colorize(
                f"\n⚠ Duplicate Account Detected: Authenticated as '{dup_email}', which is ALREADY used by profile '{other_profile}'!\n"
                f"The duplicate token was removed to prevent account collision.\n"
                f"Run `agm auth {target_profile}` to sign in with your other account.\n",
                YELLOW + BOLD,
            ),
            file=sys.stderr,
        )

    sys.exit(ret)


def cmd_copy(args: argparse.Namespace):
    """Copy authentication credentials from one profile to another."""
    core.import_existing_account_if_needed()
    src = args.src
    dst = args.dst
    if core.copy_profile_credentials(src, dst):
        cfg = core.load_config()
        email = cfg.get("profiles", {}).get(dst, {}).get("email", "Unknown")
        print(colorize(f"✔ Copied credentials from '{src}' to '{dst}' ({email})", GREEN + BOLD))
    else:
        print(colorize(f"Error: Could not copy credentials from '{src}' to '{dst}'.", RED + BOLD))
        sys.exit(1)


def cmd_switch(args: argparse.Namespace):
    """Switch the system-wide active account, with --best or interactive selection."""
    core.import_existing_account_if_needed()
    name = getattr(args, "profile", None)
    use_best = bool(getattr(args, "best", False))
    use_cached = bool(getattr(args, "cached", False))

    if use_best:
        on_progress, clear_progress = _make_progress_printer(True)
        try:
            rec, report = core.get_best_quota_profile(use_cache=use_cached, on_progress=on_progress)
        finally:
            clear_progress()
        if report["summary"]["total_profiles"] == 0:
            print(colorize("No Antigravity accounts configured yet.", YELLOW))
            print("Run `agm add <profile_name>` to add your first account.")
            sys.exit(1)
        if not rec:
            print(colorize("Error: No authenticated account with remaining quota is currently available.", RED + BOLD))
            sys.exit(1)
        name = rec["profile"]
        summary_str = _format_quota_summary(rec.get("min_5h_percent"), rec.get("min_weekly_percent"))
        print(colorize(f"★ Best available quota: @{name} ({rec['email']}) — {summary_str}", CYAN + BOLD))

    if not name:
        cfg = core.load_config()
        profiles = cfg.get("profiles", {})
        if not profiles:
            print(colorize("No Antigravity accounts configured yet.", YELLOW))
            print("Run `agm add <profile_name>` to add your first account.")
            sys.exit(1)

        active = cfg.get("active_profile", "default")
        profile_names = list(profiles.keys())
        setup_readline_completion(profile_names)
        print(colorize("\nSelect an Antigravity account to switch to:\n", CYAN + BOLD))
        for idx, p_name in enumerate(profile_names, 1):
            email = profiles[p_name].get("email", "Unknown")
            is_active = (p_name == active)
            mark = colorize(" [ACTIVE]", GREEN + BOLD) if is_active else ""
            print(f"  {colorize(f'[{idx}]', BOLD)} {colorize(p_name, CYAN)} ({email}){mark}")
        print()
        try:
            choice = input(f"Enter profile number (1-{len(profile_names)}) or name [Tab to complete]: ").strip()
            if not choice:
                print("Selection cancelled.")
                return
            if choice.isdigit():
                num = int(choice)
                if 1 <= num <= len(profile_names):
                    name = profile_names[num - 1]
                else:
                    print(colorize(f"Invalid selection: {choice}", RED + BOLD))
                    sys.exit(1)
            elif choice in profiles:
                name = choice
            else:
                print(colorize(f"Unknown profile: '{choice}'", RED + BOLD))
                sys.exit(1)
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled.")
            return

    if core.switch_profile(name):
        cfg = core.load_config()
        email = cfg.get("profiles", {}).get(name, {}).get("email", "Unknown")
        print(colorize(f"✔ Switched global active Antigravity account to '{name}' ({email})", GREEN + BOLD))
        print("Default `agy` commands will now use this account.")
    else:
        print(colorize(f"Error: Profile '{name}' not found.", RED + BOLD))
        sys.exit(1)


def cmd_whoami(args: argparse.Namespace):
    """Display active account details."""
    core.import_existing_account_if_needed()
    cfg = core.load_config()
    active_name = cfg.get("active_profile", "default")
    env_name = os.environ.get("AGM_PROFILE")

    if getattr(args, "short", False):
        if getattr(args, "global_only", False) or not env_name:
            print(active_name)
        else:
            print(env_name)
        return

    print_banner()
    print(f"{BOLD}Active Antigravity Account Identity:{RESET}\n")

    if env_name:
        env_dir = core.get_profile_dir(env_name)
        meta = core.inspect_token_file(env_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token")
        print(f"  {BOLD}Current Terminal Profile:{RESET} {colorize(env_name, CYAN + BOLD)} ({meta.email}) [via $AGM_PROFILE]")

    active_dir = core.get_profile_dir(active_name)
    meta_global = core.inspect_token_file(active_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token")
    print(f"  {BOLD}Global Default Profile:{RESET}   {colorize(active_name, GREEN + BOLD)} ({meta_global.email})")
    print(f"  {BOLD}Token Status:{RESET}             {badge(meta_global.status.value)}")
    print()


def cmd_remove(args: argparse.Namespace):
    """Remove a profile and its isolated data."""
    core.import_existing_account_if_needed()
    name = args.profile
    cfg = core.load_config()

    if name not in cfg.get("profiles", {}):
        print(colorize(f"Error: Profile '{name}' does not exist.", RED + BOLD))
        sys.exit(1)

    if not args.yes:
        confirm = input(f"Are you sure you want to delete profile '{name}' and its sessions? [y/N]: ")
        if confirm.lower() not in ("y", "yes"):
            print("Cancelled.")
            return

    core.delete_profile(name)
    print(colorize(f"✔ Removed profile '{name}'.", GREEN))


def cmd_env(args: argparse.Namespace):
    """Output shell environment variables for this profile."""
    core.import_existing_account_if_needed()
    name = args.profile
    cfg = core.load_config()
    if name not in cfg.get("profiles", {}):
        print(f"echo 'Profile {name} not found' >&2; return 1 2>/dev/null || exit 1")
        return

    profile_dir = core.get_profile_dir(name)
    print(f'export HOME="{profile_dir}"')
    print(f'export AGM_PROFILE="{name}"')
    print(f'export AGM_REAL_HOME="{core.REAL_HOME}"')
    real_dbus = core.get_real_dbus_address()
    if real_dbus:
        print(f'export AGM_ORIG_DBUS_SESSION_BUS_ADDRESS="{real_dbus}"')
    print('export DBUS_SESSION_BUS_ADDRESS="unix:path=/dev/null"')
    print(f"# Active Antigravity profile set to: {name}")


def cmd_doctor(args: argparse.Namespace):
    """Run diagnostic checks on the Antigravity multi-account environment."""
    core.import_existing_account_if_needed()
    print_banner()
    if getattr(args, "fix", False):
        actions = fix_doctor_issues(core)
        if actions:
            print(colorize("Applied Environment Repairs:", CYAN + BOLD))
            for act in actions:
                print(colorize(f"  ✔ {act}", GREEN))
            print()
        else:
            print(colorize("✔ No auto-repairable issues found.\n", DIM))
    checks = run_doctor_checks(core)
    print_doctor_report(checks)


def cmd_pool(args: argparse.Namespace, extra_args: List[str]):
    """Execute a prompt with quota-aware automatic failover across configured accounts."""
    core.import_existing_account_if_needed()
    cfg = core.load_config()
    if not cfg.get("profiles"):
        print(colorize("No profiles available for pooling.", RED + BOLD))
        sys.exit(1)

    use_quota_ranking = not bool(getattr(args, "no_quota_sort", False))
    use_cached = bool(getattr(args, "cached", False))

    on_progress, clear_progress = _make_progress_printer(use_quota_ranking)
    try:
        candidates = core.get_pool_candidate_profiles(
            use_cache=use_cached,
            cache_ttl=120,
            use_quota_ranking=use_quota_ranking,
            on_progress=on_progress,
        )
    finally:
        clear_progress()

    if not candidates:
        print(colorize("No authenticated profiles available for pooling.", RED + BOLD))
        sys.exit(1)

    cmd = ["agy"] + extra_args
    success = False

    for cand in candidates:
        profile_name = cand["profile"]
        email = cand.get("email", "Unknown")
        quota: Optional[ProfileQuota] = cand.get("quota")
        quota_hint = ""
        if quota and quota.status == "ok" and quota.groups:
            f_5h = quota.min_fraction("5h")
            f_wk = quota.min_fraction("weekly")
            quota_hint = f" [{_format_quota_summary(f_5h * 100.0 if f_5h is not None else None, f_wk * 100.0 if f_wk is not None else None)}]"

        print(colorize(f"Attempting execution using account '{profile_name}' ({email}){quota_hint}...", CYAN))
        ret = core.run_profile_command(profile_name, cmd, stream_output=True)
        if ret == 0:
            success = True
            break
        else:
            print(colorize(f"Execution failed or rate-limited on '{profile_name}'. Failing over to next account...", YELLOW))

    if not success:
        print(colorize("All configured accounts failed or exhausted quotas.", RED + BOLD))
        sys.exit(1)


def cmd_sync(args: argparse.Namespace):
    """Synchronize configuration assets (settings, skills, mcp) across profiles."""
    core.import_existing_account_if_needed()
    cfg = core.load_config()
    profiles = cfg.get("profiles", {})
    if not profiles:
        print(colorize("No profiles configured.", YELLOW))
        sys.exit(1)

    src = args.src or cfg.get("active_profile", "default")
    if src not in profiles:
        print(colorize(f"Error: Source profile '{src}' does not exist.", RED + BOLD))
        sys.exit(1)

    targets = []
    if getattr(args, "all_profiles", False):
        targets = [p for p in profiles.keys() if p != src]
        if not targets:
            print(colorize(f"No other profiles found to sync from '{src}'.", YELLOW))
            return
    else:
        dst = getattr(args, "dst", None)
        if not dst:
            print(colorize("Error: Destination profile or --all required.", RED + BOLD))
            print(f"Usage: `agm sync {src} <target>` or `agm sync --all`")
            sys.exit(1)
        targets = [dst]

    dry_run = getattr(args, "dry_run", False)
    prefix = "[DRY-RUN] " if dry_run else ""

    print(colorize(f"\n{prefix}Synchronizing configurations from source profile '{src}':", CYAN + BOLD))
    for target in targets:
        success, items, msg = core.sync_profile_assets(src, target, dry_run=dry_run)
        if success:
            if items:
                items_str = ", ".join(items)
                print(colorize(f"  ✔ {target}: Synced {items_str}", GREEN))
            else:
                print(colorize(f"  ● {target}: {msg}", DIM))
        else:
            print(colorize(f"  ✖ {target}: {msg}", RED))
    print()


def cmd_rename(args: argparse.Namespace):
    """Rename an existing profile."""
    core.import_existing_account_if_needed()
    old_name = args.old_name
    new_name = args.new_name
    success, msg = core.rename_profile(old_name, new_name)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
    else:
        print(colorize(f"Error: {msg}", RED + BOLD))
        sys.exit(1)


def cmd_clean(args: argparse.Namespace):
    """Clean old logs, crash dumps, and caches across profiles."""
    core.import_existing_account_if_needed()
    max_days = getattr(args, "days", 7)
    target = getattr(args, "profile", None)

    if getattr(args, "all_profiles", False) or not target:
        res = core.clean_all_profiles_cache(max_age_days=max_days)
        total_files = res["total_files_removed"]
        bytes_freed = res["total_bytes_freed"]
        formatted_bytes = format_bytes(bytes_freed)
        print(colorize(f"\n✔ Cleaned {total_files} stale logs and cache files across all profiles ({formatted_bytes} freed).\n", GREEN + BOLD))
    else:
        cfg = core.load_config()
        if target not in cfg.get("profiles", {}):
            print(colorize(f"Error: Profile '{target}' does not exist.", RED + BOLD))
            sys.exit(1)
        res = core.clean_profile_cache(target, max_age_days=max_days)
        files = res["files_removed"]
        freed = format_bytes(res["bytes_freed"])
        print(colorize(f"\n✔ Cleaned {files} stale logs and cache files in profile '{target}' ({freed} freed).\n", GREEN + BOLD))


def cmd_prompt(args: argparse.Namespace):
    """Fast status indicator for shell prompts (PS1, Starship, etc.)."""
    profile = core.get_active_profile_fast()
    if getattr(args, "plain", False) or not is_color_enabled():
        print(f"(agy:{profile})")
    else:
        print(f"({colorize('agy:' + profile, CYAN + BOLD)})")


def cmd_completion(args: argparse.Namespace):
    """Generate or install shell autocompletion script."""
    if getattr(args, "install", False):
        success, msg = core.install_shell_completions(getattr(args, "shell", None))
        if success:
            print(colorize(f"✔ {msg}", GREEN + BOLD))
            print(colorize("⚡ Reload your shell (e.g. 'source ~/.bashrc' or restart your terminal).", YELLOW))
        else:
            print(colorize(f"✖ Error: {msg}", RED + BOLD))
            sys.exit(1)
        return

    shell = (getattr(args, "shell", None) or "bash").lower()
    if shell == "bash":
        print(core.get_bash_completion_script())
    elif shell == "zsh":
        print(core.get_zsh_completion_script())
    elif shell == "fish":
        print(core.get_fish_completion_script())
    else:
        print(f"Unsupported shell: {shell}. Supported: bash, zsh, fish", file=sys.stderr)
        sys.exit(1)


def cmd_init_shell(args: argparse.Namespace):
    """Install or print the `agy @profile` shell integration function."""
    shell_arg = getattr(args, "shell", None)
    if getattr(args, "print_only", False):
        print(core.get_shell_wrapper_script((shell_arg or "bash").lower()), end="")
        return

    success, msg = core.install_shell_integration(shell_arg)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
        print(colorize("⚡ Reload your shell (e.g. 'source ~/.bashrc' or restart your terminal).", YELLOW))
    else:
        print(colorize(f"✖ Error: {msg}", RED + BOLD))
        sys.exit(1)


def cmd_link(args: argparse.Namespace):
    """Link a directory to an account profile."""
    core.import_existing_account_if_needed()
    target_dir = getattr(args, "directory", None) or Path.cwd()
    target_profile = getattr(args, "profile", None)
    if not target_profile:
        cfg = core.load_config()
        target_profile = cfg.get("active_profile", "default")

    success, msg = core.link_directory(target_dir, target_profile)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
        print(colorize(f"⚡ Any `agy` command inside this directory will automatically run under '@{target_profile}'", DIM))
    else:
        print(colorize(f"Error: {msg}", RED + BOLD))
        sys.exit(1)


def cmd_unlink(args: argparse.Namespace):
    """Unlink a directory from its account profile."""
    core.import_existing_account_if_needed()
    target_dir = getattr(args, "directory", None) or Path.cwd()
    success, msg = core.unlink_directory(target_dir)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
    else:
        print(colorize(f"Error: {msg}", RED + BOLD))
        sys.exit(1)


def cmd_links(args: argparse.Namespace):
    """List all directory account auto-switching links."""
    core.import_existing_account_if_needed()
    links = core.list_directory_links()
    if not links:
        print(colorize("\nNo directories currently linked to accounts.", DIM))
        print(f"To link current directory: {CYAN}agm link [profile]{RESET}\n")
        return

    cfg = core.load_config()
    profiles = cfg.get("profiles", {})
    current_dir = str(Path.cwd().resolve())

    headers = ["Directory Path", "Profile", "Account Email", "Active Here"]
    rows = []
    for path_str, prof_name in sorted(links.items()):
        prof_info = profiles.get(prof_name, {})
        email = prof_info.get("email", "Unknown")
        is_here = "● (active)" if current_dir == path_str or current_dir.startswith(path_str + "/") else ""
        rows.append([
            path_str,
            colorize(prof_name, CYAN + BOLD),
            email,
            colorize(is_here, GREEN + BOLD) if is_here else "",
        ])

    print(colorize("\nDirectory Account Links:", BOLD))
    render_table(headers, rows, ["L", "L", "L", "C"])
    print()


def cmd_config(args: argparse.Namespace):
    """View, update, or unset profile configuration (e.g. git.name, git.email, description)."""
    core.import_existing_account_if_needed()
    profile = args.profile
    key = getattr(args, "key", None)
    val = getattr(args, "value", None)
    unset = bool(getattr(args, "unset", False))

    if unset:
        if not key:
            print(colorize("Error: Specify a setting key to unset (e.g. `agm config work --unset git.email`).", RED + BOLD))
            sys.exit(1)
        success, msg = core.unset_profile_config(profile, key)
        if success:
            print(colorize(f"✔ {msg}", GREEN + BOLD))
        else:
            print(colorize(f"Error: {msg}", RED + BOLD))
            sys.exit(1)
    elif key and val is not None:
        success, msg = core.set_profile_config(profile, key, val)
        if success:
            print(colorize(f"✔ {msg}", GREEN + BOLD))
        else:
            print(colorize(f"Error: {msg}", RED + BOLD))
            sys.exit(1)
    elif key:
        curr_val = core.get_profile_config(profile, key)
        if curr_val is not None:
            print(curr_val)
        else:
            print(colorize("(not set)", DIM))
    else:
        conf = core.get_profile_config(profile)
        if conf is None:
            print(colorize(f"Error: Profile '{profile}' does not exist.", RED + BOLD))
            sys.exit(1)
        headers = ["Property", "Value"]
        rows = []
        for k, v in sorted(conf.items()):
            rows.append([k, str(v)])
        print(colorize(f"\nConfiguration for profile '{profile}':", BOLD))
        render_table(headers, rows, ["L", "L"])
        print()


def _sort_usage_entries(entries: List[Dict[str, Any]], sort_by: str) -> List[Dict[str, Any]]:
    """Sort unified usage entries according to the requested sort key."""
    if sort_by == "name":
        return sorted(entries, key=lambda e: e["profile"].lower())
    if sort_by == "disk":
        return sorted(entries, key=lambda e: e["total_bytes"], reverse=True)
    if sort_by in ("quota", "weekly", "5h"):
        window = None if sort_by == "quota" else sort_by
        return sorted(entries, key=lambda e: core.quota_rank_key(e, window=window), reverse=True)
    return entries


def _serialize_usage_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a usage report dictionary into JSON-serializable primitives."""
    serialized_profiles = []
    for entry in report["profiles"]:
        quota: Optional[ProfileQuota] = entry.get("quota")
        status_val = entry["status"].value if isinstance(entry["status"], TokenStatus) else str(entry["status"])
        serialized_profiles.append(
            {
                "profile": entry["profile"],
                "email": entry["email"],
                "status": status_val,
                "is_active": entry["is_active"],
                "created_at": entry["created_at"],
                "last_used": entry["last_used"],
                "total_bytes": entry["total_bytes"],
                "brain_bytes": entry["brain_bytes"],
                "cache_bytes": entry["cache_bytes"],
                "conversations": entry["conversations"],
                "prompts": entry["prompts"],
                "quota": quota.to_dict() if quota is not None else None,
            }
        )
    return {
        "profiles": serialized_profiles,
        "summary": report["summary"],
    }


def _render_verbose_usage_details(entries: List[Dict[str, Any]], include_quota: bool):
    """Print detailed per-account storage, token, and exact local reset breakdown."""
    print(f"\n{BOLD}Detailed Account Breakdown:{RESET}\n")
    for entry in entries:
        active_tag = colorize(" [ACTIVE]", GREEN + BOLD) if entry["is_active"] else ""
        print(f"  {colorize(entry['profile'], CYAN + BOLD)} ({entry['email']}){active_tag}")
        print(
            f"    Token: {badge(entry['status'].value)}  "
            f"| Last Used: {_format_last_used(entry.get('last_used'))}  "
            f"| Conversations: {entry['conversations']}  "
            f"| Prompts: {entry['prompts']}"
        )
        print(
            f"    Storage: {format_bytes(entry['total_bytes'])} total "
            f"(Brain: {format_bytes(entry['brain_bytes'])}, "
            f"Cache/Logs: {format_bytes(entry['cache_bytes'])})"
        )
        quota: Optional[ProfileQuota] = entry.get("quota")
        if include_quota and quota is not None:
            if quota.status == "ok" and quota.groups:
                cache_note = ""
                if quota.from_cache and quota.fetched_at:
                    cache_note = colorize(f" [cached {format_relative_age(quota.fetched_at)}]", DIM)
                for grp in quota.groups:
                    desc = f" — {colorize(grp.description, DIM)}" if grp.description else ""
                    print(f"    {BOLD}{grp.name}{RESET}{desc}{cache_note}")
                    for b in grp.buckets:
                        reset_local = format_local_reset_time(b.reset_time) if b.reset_time else "N/A"
                        bar_cell = format_quota_cell(b.remaining_fraction, b.reset_time)
                        print(f"      • {b.name}: {bar_cell}  {colorize('Resets: ' + reset_local, DIM)}")
            else:
                print(f"    Quota: {_format_quota_error(quota, entry['status'])}" + (f" ({quota.error})" if quota.error else ""))
        print()


def cmd_usage(args: Optional[argparse.Namespace] = None):
    """Display unified live quota, storage, and conversation usage across profiles."""
    core.import_existing_account_if_needed()

    target_profile = getattr(args, "profile", None) if args else None
    json_out = bool(getattr(args, "json", False)) if args else False
    local_only = bool(getattr(args, "local", False)) if args else False
    use_cached = bool(getattr(args, "cached", False)) if args else False
    cache_ttl = int(getattr(args, "cache_ttl", 300)) if args else 300
    verbose = bool(getattr(args, "verbose", False)) if args else False
    sort_by = getattr(args, "sort", "default") if args else "default"

    cfg = core.load_config()
    configured = cfg.get("profiles", {})
    if not configured:
        if json_out:
            print(json.dumps({"profiles": [], "summary": {"total_profiles": 0}}, indent=2))
        else:
            print(colorize("No Antigravity accounts configured yet.", YELLOW))
            print("Run `agm add <profile_name>` to add your first account.")
        return

    profile_filter: Optional[List[str]] = None
    if target_profile:
        if target_profile not in configured:
            print(colorize(f"Error: Profile '{target_profile}' does not exist.", RED + BOLD), file=sys.stderr)
            sys.exit(1)
        profile_filter = [target_profile]

    include_quota = not local_only
    on_progress, clear_progress = _make_progress_printer(include_quota and not json_out)
    try:
        report = core.get_all_profiles_usage_details(
            profile_names=profile_filter,
            include_quota=include_quota,
            use_cache=use_cached,
            cache_ttl=cache_ttl,
            on_progress=on_progress,
        )
    finally:
        clear_progress()

    report["profiles"] = _sort_usage_entries(report["profiles"], sort_by)

    if json_out:
        print(json.dumps(_serialize_usage_report(report), indent=2))
        return

    entries = report["profiles"]
    summary = report["summary"]

    print_banner()
    if include_quota:
        print(f"{BOLD}All Antigravity Accounts — Unified Quota & Usage:{RESET}\n")
        headers = ["PROFILE", "GOOGLE ACCOUNT", "MODEL GROUP", "5H REMAINING", "WEEKLY REMAINING", "CONVS", "DISK", "LAST USED"]
        alignments = ["L", "L", "L", "L", "L", "R", "R", "L"]
        rows = []

        for entry in entries:
            p_name = entry["profile"]
            prof_cell = f"{colorize('●', GREEN + BOLD)} {colorize(p_name, CYAN + BOLD)}" if entry["is_active"] else f"  {p_name}"
            email_str = entry["email"]
            convs_str = str(entry["conversations"])
            disk_str = format_bytes(entry["total_bytes"])
            last_used_str = _format_last_used(entry.get("last_used"))
            quota: Optional[ProfileQuota] = entry.get("quota")

            if quota is None or quota.status != "ok":
                err_cell = _format_quota_error(quota, entry["status"])
                rows.append([prof_cell, email_str, colorize("—", DIM), err_cell, colorize("—", DIM), convs_str, disk_str, last_used_str])
                continue

            if not quota.groups:
                rows.append([prof_cell, email_str, colorize("None", DIM), colorize("No quota data", DIM), colorize("—", DIM), convs_str, disk_str, last_used_str])
                continue

            for idx, grp in enumerate(quota.groups):
                b_5h, b_weekly = _extract_group_buckets(grp)
                cell_5h = format_quota_cell(b_5h.remaining_fraction, b_5h.reset_time) if b_5h else colorize("—", DIM)
                cell_wk = format_quota_cell(b_weekly.remaining_fraction, b_weekly.reset_time) if b_weekly else colorize("—", DIM)
                if idx == 0:
                    rows.append([prof_cell, email_str, grp.name, cell_5h, cell_wk, convs_str, disk_str, last_used_str])
                else:
                    rows.append(["", "", grp.name, cell_5h, cell_wk, "", "", ""])

        render_table(headers, rows, alignments=alignments)
    else:
        print(f"{BOLD}All Antigravity Accounts — Local Storage & Activity:{RESET}\n")
        headers = ["PROFILE", "GOOGLE ACCOUNT", "TOKEN STATUS", "CONVS", "PROMPTS", "BRAIN", "CACHE/LOGS", "TOTAL DISK", "LAST USED"]
        alignments = ["L", "L", "L", "R", "R", "R", "R", "R", "L"]
        rows = []

        for entry in entries:
            p_name = entry["profile"]
            prof_cell = f"{colorize('●', GREEN + BOLD)} {colorize(p_name, CYAN + BOLD)}" if entry["is_active"] else f"  {p_name}"
            rows.append([
                prof_cell,
                entry["email"],
                badge(entry["status"].value),
                str(entry["conversations"]),
                str(entry["prompts"]),
                format_bytes(entry["brain_bytes"]),
                format_bytes(entry["cache_bytes"]),
                format_bytes(entry["total_bytes"]),
                _format_last_used(entry.get("last_used")),
            ])

        render_table(headers, rows, alignments=alignments)

    if verbose or target_profile:
        _render_verbose_usage_details(entries, include_quota=include_quota)
    else:
        print()

    # Summary footer
    print(
        colorize(
            f"Summary: {summary['total_profiles']} account(s) | "
            f"{format_bytes(summary['total_bytes'])} disk "
            f"({format_bytes(summary['total_brain_bytes'])} brain, {format_bytes(summary['total_cache_bytes'])} cache/logs) | "
            f"{summary['total_conversations']} conversations | {summary['total_prompts']} prompts",
            DIM,
        )
    )

    if include_quota:
        cached_ages = [
            format_relative_age(e["quota"].fetched_at)
            for e in entries
            if e.get("quota") and e["quota"].from_cache and e["quota"].fetched_at
        ]
        if cached_ages:
            print(colorize(f"Cached quota snapshot ({cached_ages[0]}). Omit --cached to fetch live values.", DIM))

        rec = summary.get("recommended_profile")
        if rec:
            five_str = f"{int(round(rec['min_5h_percent']))}%" if rec.get("min_5h_percent") is not None else "N/A"
            wk_str = f"{int(round(rec['min_weekly_percent']))}%" if rec.get("min_weekly_percent") is not None else "N/A"
            switch_hint = "" if rec.get("is_active") else f"  (switch: agm switch {rec['profile']})"
            print(
                colorize(
                    f"★ Best available quota: @{rec['profile']} ({rec['email']}) — 5h: {five_str}, Weekly: {wk_str}{switch_hint}",
                    GREEN + BOLD,
                )
            )
        elif summary.get("quota_ok_profiles", 0) > 0 and summary.get("rate_limited_profiles", 0) > 0:
            print(colorize("⚠ All authenticated accounts currently have 0% remaining quota.", YELLOW + BOLD))
    print()


def cmd_export(args: argparse.Namespace):
    """Export all profiles and tokens to a portable backup archive."""
    core.import_existing_account_if_needed()
    today_str = datetime.date.today().isoformat()
    out_file = args.output or f"agm-backup-{today_str}.agm"
    passphrase = getattr(args, "passphrase", None)

    if not passphrase and not getattr(args, "no_passphrase", False):
        import getpass
        try:
            p1 = getpass.getpass("Enter encryption passphrase (or Enter for unencrypted): ")
            if p1:
                p2 = getpass.getpass("Confirm passphrase: ")
                if p1 != p2:
                    print(colorize("Error: Passphrases do not match.", RED + BOLD))
                    sys.exit(1)
                passphrase = p1
        except (KeyboardInterrupt, EOFError):
            print("\nAborted.")
            return

    success, msg = core.export_profiles(out_file, passphrase=passphrase)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
    else:
        print(colorize(f"Error: {msg}", RED + BOLD))
        sys.exit(1)


def cmd_import(args: argparse.Namespace):
    """Import profiles and tokens from a backup archive."""
    core.import_existing_account_if_needed()
    archive = args.archive
    passphrase = getattr(args, "passphrase", None)

    try:
        with open(archive, "rb") as f:
            first_line = f.readline()
        if first_line.startswith(b"AGM_ENC_V1") and not passphrase:
            import getpass
            try:
                passphrase = getpass.getpass("Enter decryption passphrase: ")
            except (KeyboardInterrupt, EOFError):
                print("\nAborted.")
                return
    except Exception as e:
        print(colorize(f"Error reading file '{archive}': {e}", RED + BOLD))
        sys.exit(1)

    success, msg = core.import_profiles(archive, passphrase=passphrase)
    if success:
        print(colorize(f"✔ {msg}", GREEN + BOLD))
    else:
        print(colorize(f"Error: {msg}", RED + BOLD))
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        prog="agm",
        description="Antigravity Multi-Account Manager - Run multiple Google accounts simultaneously.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    # list
    sub_list = subparsers.add_parser("list", aliases=["ls"], help="List all accounts, emails, and statuses")
    sub_list.add_argument("-n", "--names", dest="names_only", action="store_true", help="Print only profile names")
    sub_list.add_argument("-u", "--usage", dest="usage", action="store_true", help="Include live 5h & weekly quota columns")
    sub_list.set_defaults(func=cmd_list)

    # add
    sub_add = subparsers.add_parser("add", help="Add a new Google account profile")
    sub_add.add_argument("name", help="Unique name/alias for this profile (e.g., work, personal, bot)")
    sub_add.add_argument("--copy-from", help="Copy credentials from an existing profile")
    sub_add.add_argument("--token-file", help="Import an existing antigravity-oauth-token file directly")
    sub_add.add_argument("--no-login", action="store_true", help="Create profile environment without launching OAuth")
    sub_add.set_defaults(func=cmd_add)

    # run
    sub_run = subparsers.add_parser("run", help="Run agy under a specific account profile (or default)")
    sub_run.add_argument("profile", nargs="?", default=None, help="Profile to run under (defaults to active/default account)")
    sub_run.set_defaults(func=cmd_run)

    # copy
    sub_cp = subparsers.add_parser("copy", aliases=["cp"], help="Copy credentials from one profile to another")
    sub_cp.add_argument("src", help="Source profile")
    sub_cp.add_argument("dst", help="Destination profile")
    sub_cp.set_defaults(func=cmd_copy)

    # switch
    sub_switch = subparsers.add_parser("switch", aliases=["use"], help="Set the default active account (or select interactively / --best)")
    sub_switch.add_argument("profile", nargs="?", default=None, help="Profile to set as default (or select interactively)")
    sub_switch.add_argument("--best", action="store_true", help="Automatically switch to the account with the highest remaining quota")
    sub_switch.add_argument("--cached", action="store_true", help="Use cached quota snapshot when selecting --best")
    sub_switch.set_defaults(func=cmd_switch)

    # select (interactive switch alias)
    sub_select = subparsers.add_parser("select", help="Interactively select and switch active account")
    sub_select.add_argument("--best", action="store_true", help="Automatically switch to the account with the highest remaining quota")
    sub_select.add_argument("--cached", action="store_true", help="Use cached quota snapshot when selecting --best")
    sub_select.set_defaults(func=cmd_switch, profile=None)

    # auth / login
    sub_auth = subparsers.add_parser("auth", aliases=["login"], help="Authenticate or log into a profile")
    sub_auth.add_argument("profile", help="Profile to authenticate")
    sub_auth.set_defaults(func=cmd_auth)

    # whoami
    sub_whoami = subparsers.add_parser("whoami", help="Display current active account")
    sub_whoami.add_argument("-s", "--short", action="store_true", help="Print only active profile name")
    sub_whoami.add_argument("-g", "--global", dest="global_only", action="store_true", help="Print global active profile name even inside session")
    sub_whoami.set_defaults(func=cmd_whoami)

    # doctor
    sub_doc = subparsers.add_parser("doctor", help="Run diagnostic health checks on Antigravity setup")
    sub_doc.add_argument("--fix", action="store_true", help="Auto-repair safe state, permission, and stale link issues")
    sub_doc.set_defaults(func=cmd_doctor)

    # remove
    sub_rm = subparsers.add_parser("remove", aliases=["rm"], help="Delete a profile")
    sub_rm.add_argument("profile", help="Profile to delete")
    sub_rm.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt")
    sub_rm.set_defaults(func=cmd_remove)

    # env
    sub_env = subparsers.add_parser("env", help="Print shell export statements for this profile")
    sub_env.add_argument("profile", help="Profile to export")
    sub_env.set_defaults(func=cmd_env)

    # pool
    sub_pool = subparsers.add_parser("pool", help="Execute with quota-aware automatic failover across accounts")
    sub_pool.add_argument("--cached", action="store_true", help="Use cached quota snapshot for failover ordering")
    sub_pool.add_argument("--no-quota-sort", action="store_true", help="Skip quota ranking and try active profile first")
    sub_pool.set_defaults(func=cmd_pool)

    # sync
    sub_sync = subparsers.add_parser("sync", help="Synchronize settings, skills, and MCP servers across profiles")
    sub_sync.add_argument("src", nargs="?", default=None, help="Source profile (default: active profile)")
    sub_sync.add_argument("dst", nargs="?", default=None, help="Target profile")
    sub_sync.add_argument("--all", dest="all_profiles", action="store_true", help="Sync to all other configured profiles")
    sub_sync.add_argument("--dry-run", action="store_true", help="Show what would be synced without copying")
    sub_sync.set_defaults(func=cmd_sync)

    # rename
    sub_rename = subparsers.add_parser("rename", help="Rename an existing profile")
    sub_rename.add_argument("old_name", help="Current name of the profile")
    sub_rename.add_argument("new_name", help="New name for the profile")
    sub_rename.set_defaults(func=cmd_rename)

    # clean
    sub_clean = subparsers.add_parser("clean", help="Clean old logs and cache files to reclaim disk space")
    sub_clean.add_argument("profile", nargs="?", default=None, help="Profile to clean (default: all profiles)")
    sub_clean.add_argument("--all", dest="all_profiles", action="store_true", help="Clean all profiles")
    sub_clean.add_argument("--days", type=int, default=7, help="Minimum age in days of logs to remove (default: 7)")
    sub_clean.set_defaults(func=cmd_clean)

    # prompt
    sub_prompt = subparsers.add_parser("prompt", help="Print active profile indicator for shell prompt")
    sub_prompt.add_argument("-p", "--plain", action="store_true", help="Print without ANSI color codes")
    sub_prompt.set_defaults(func=cmd_prompt)

    # completion
    sub_comp = subparsers.add_parser("completion", help="Generate or install shell autocompletion script")
    sub_comp.add_argument("shell", nargs="?", default=None, choices=["bash", "zsh", "fish"], help="Target shell (default: bash when printing, all detected when --install)")
    sub_comp.add_argument("--install", action="store_true", help="Install completion script for detected shells (bash, zsh, fish)")
    sub_comp.set_defaults(func=cmd_completion)

    # init-shell
    sub_init_shell = subparsers.add_parser("init-shell", help="Install or print `agy @profile` shell wrapper and completions")
    sub_init_shell.add_argument("shell", nargs="?", default=None, choices=["bash", "zsh", "fish"], help="Target shell (default: all detected)")
    sub_init_shell.add_argument("--print", dest="print_only", action="store_true", help="Print shell wrapper function instead of modifying rc files")
    sub_init_shell.set_defaults(func=cmd_init_shell)

    # link
    sub_link = subparsers.add_parser("link", help="Link a directory to an account profile for auto-switching")
    sub_link.add_argument("profile", nargs="?", default=None, help="Profile to link to this directory")
    sub_link.add_argument("-d", "--dir", "--directory", dest="directory", default=None, help="Directory to link (defaults to current working directory)")
    sub_link.set_defaults(func=cmd_link)

    # unlink
    sub_unlink = subparsers.add_parser("unlink", help="Unlink a directory from its account profile")
    sub_unlink.add_argument("directory", nargs="?", default=None, help="Directory to unlink (defaults to current working directory)")
    sub_unlink.set_defaults(func=cmd_unlink)

    # links
    sub_links = subparsers.add_parser("links", help="List all directory account auto-switching links")
    sub_links.set_defaults(func=cmd_links)

    # config
    sub_cfg = subparsers.add_parser("config", help="View or update profile configuration (e.g. git.name, git.email)")
    sub_cfg.add_argument("profile", help="Target profile")
    sub_cfg.add_argument("key", nargs="?", default=None, help="Setting name (e.g. git.name, git.email, description)")
    sub_cfg.add_argument("value", nargs="?", default=None, help="Setting value to set")
    sub_cfg.add_argument("--unset", action="store_true", help="Remove a setting and restore its default")
    sub_cfg.set_defaults(func=cmd_config)

    # usage / quota
    sub_usage = subparsers.add_parser(
        "usage",
        aliases=["quota"],
        help="Display unified live quota, storage, and conversation usage across profiles",
    )
    sub_usage.add_argument("profile", nargs="?", default=None, help="Optional profile name to inspect in detail")
    sub_usage.add_argument("--json", action="store_true", help="Output combined usage and quota report as JSON")
    sub_usage.add_argument("--local", "--no-quota", dest="local", action="store_true", help="Show instant local storage/activity only (skip live quota fetch)")
    sub_usage.add_argument("--cached", action="store_true", help="Use cached quota results within --cache-ttl seconds when available")
    sub_usage.add_argument("--cache-ttl", type=int, default=300, help="Cache freshness window in seconds when --cached is used (default: 300)")
    sub_usage.add_argument("-v", "--verbose", action="store_true", help="Show detailed storage breakdown, descriptions, and exact local reset times")
    sub_usage.add_argument(
        "--sort",
        choices=["default", "quota", "weekly", "5h", "disk", "name"],
        default="default",
        help="Sort accounts by default order, remaining quota, weekly/5h limit, disk usage, or name",
    )
    sub_usage.set_defaults(func=cmd_usage)

    # export
    sub_exp = subparsers.add_parser("export", help="Export all profiles and tokens to a portable backup archive")
    sub_exp.add_argument("-o", "--output", help="Output archive path (default: agm-backup-<date>.agm)")
    sub_exp.add_argument("-p", "--passphrase", help="Passphrase to encrypt the backup")
    sub_exp.add_argument("--no-passphrase", action="store_true", help="Create an unencrypted archive without prompting")
    sub_exp.set_defaults(func=cmd_export)

    # import
    sub_imp = subparsers.add_parser("import", help="Import profiles and tokens from a backup archive")
    sub_imp.add_argument("archive", help="Path to backup archive file")
    sub_imp.add_argument("-p", "--passphrase", help="Passphrase to decrypt the backup")
    sub_imp.set_defaults(func=cmd_import)

    args, extra = parser.parse_known_args()

    if not args.subcommand:
        parser.print_help()
        sys.exit(0)

    try:
        if args.subcommand == "run":
            cmd_run(args, extra)
        elif args.subcommand == "pool":
            cmd_pool(args, extra)
        else:
            args.func(args)
    except KeyboardInterrupt:
        print("\nAborted.")
        sys.exit(130)


if __name__ == "__main__":
    main()
