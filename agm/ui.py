"""
Terminal UI, Unicode box-drawing tables, color badges, and formatting for agm.
"""

import datetime
import os
import re
import sys
from typing import Any, List, Optional

from agm import __version__
from agm.models import parse_iso_datetime

# ANSI Color Codes
BOLD = "\033[1m"
DIM = "\033[2m"
ITALIC = "\033[3m"
UNDERLINE = "\033[4m"

GREEN = "\033[92m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BLUE = "\033[94m"
RED = "\033[91m"
MAGENTA = "\033[95m"
WHITE = "\033[97m"
RESET = "\033[0m"


def is_color_enabled() -> bool:
    """Check if color should be rendered."""
    if os.environ.get("NO_COLOR"):
        return False
    return sys.stdout.isatty()


def format_bytes(bytes_count: int) -> str:
    """Format bytes into a human-readable string (B, KB, MB, GB)."""
    if bytes_count < 1024:
        return f"{bytes_count} B"
    elif bytes_count < 1024 * 1024:
        return f"{bytes_count / 1024:.1f} KB"
    elif bytes_count < 1024 * 1024 * 1024:
        return f"{bytes_count / (1024 * 1024):.1f} MB"
    else:
        return f"{bytes_count / (1024 * 1024 * 1024):.2f} GB"


def colorize(text: Any, color: str) -> str:
    """Return text wrapped in color if enabled."""
    text_str = str(text)
    if not is_color_enabled():
        return text_str
    return f"{color}{text_str}{RESET}"


def setup_readline_completion(options: List[str]):
    """Enable smart Tab auto-completion in interactive terminal inputs."""
    try:
        import readline

        def completer(text: str, state: int):
            matches = [opt for opt in options if opt.lower().startswith(text.lower())]
            return matches[state] if state < len(matches) else None

        readline.set_completer(completer)
        readline.parse_and_bind("tab: complete")
        readline.set_completer_delims(" \t\n`~!@#$%^&*()=+[{]}\\|;:'\",<>/?")
    except Exception:
        pass


def badge(status_text: str) -> str:
    """Return a pretty color badge for account status."""
    st = status_text.lower()
    if "auto-refresh" in st:
        return colorize(f"● {status_text}", GREEN + BOLD)
    elif "active" in st:
        return colorize(f"● {status_text}", GREEN)
    elif "expired" in st:
        return colorize(f"⚠ {status_text}", RED + BOLD)
    elif "needs login" in st or "missing" in st:
        return colorize(f"○ {status_text}", YELLOW)
    elif "error" in st or "invalid" in st:
        return colorize(f"✖ {status_text}", RED)
    return status_text


def print_banner():
    """Print a clean CLI header banner."""
    banner = rf"""
{CYAN + BOLD}   ___    ____  __  ___
  / _ |  / ___//  |/  /
 / __ | / (_ // /|_/ / 
/_/ |_| \___//_/  /_/  {RESET}{DIM}Antigravity Multi-Account Manager v{__version__}{RESET}
{DIM}Simultaneous sessions, zero token collisions, automatic pooling.{RESET}
"""
    print(banner)


def render_table(headers: List[str], rows: List[List[str]], alignments: Optional[List[str]] = None):
    """
    Render a modern Unicode box-drawing table.
    Supports alignments: 'L' (left, default), 'R' (right), 'C' (center).
    """
    if not rows:
        return

    num_cols = len(headers)
    aligns = alignments or ["L"] * num_cols

    # Calculate max visible width for each column (stripping ANSI codes for length)
    ansi_escape = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    def visible_len(s: str) -> int:
        return len(ansi_escape.sub("", str(s)))

    col_widths = [visible_len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if i < num_cols:
                col_widths[i] = max(col_widths[i], visible_len(cell))

    # Pad with 1 char margin on each side
    col_widths = [w + 2 for w in col_widths]

    def pad_cell(content: str, width: int, align: str) -> str:
        v_len = visible_len(content)
        extra = width - v_len - 2
        if extra < 0:
            extra = 0
        if align == "R":
            return " " + (" " * extra) + content + " "
        elif align == "C":
            left = extra // 2
            right = extra - left
            return " " + (" " * left) + content + (" " * right) + " "
        else:
            return " " + content + (" " * extra) + " "

    # Unicode border characters
    top_line = "┌" + "┬".join("─" * w for w in col_widths) + "┐"
    mid_line = "├" + "┼".join("─" * w for w in col_widths) + "┤"
    bot_line = "└" + "┴".join("─" * w for w in col_widths) + "┘"

    print(colorize(top_line, DIM))

    # Header row
    hdr_cells = [colorize(pad_cell(headers[i], col_widths[i], aligns[i]), BOLD) for i in range(num_cols)]
    print(colorize("│", DIM) + colorize("│", DIM).join(hdr_cells) + colorize("│", DIM))
    print(colorize(mid_line, DIM))

    # Data rows
    for row in rows:
        cells = []
        for i in range(num_cols):
            val = row[i] if i < len(row) else ""
            cells.append(pad_cell(val, col_widths[i], aligns[i]))
        print(colorize("│", DIM) + colorize("│", DIM).join(cells) + colorize("│", DIM))

    print(colorize(bot_line, DIM))


def print_step(step_num: int, total_steps: int, title: str):
    """Print a progress step."""
    prefix = colorize(f"[{step_num}/{total_steps}]", CYAN + BOLD)
    print(f"\n{prefix} {BOLD}{title}{RESET}")


def _current_time_like(dt: datetime.datetime) -> datetime.datetime:
    """Return current time matching dt's timezone awareness."""
    if dt.tzinfo is not None:
        return datetime.datetime.now(datetime.timezone.utc).astimezone(dt.tzinfo)
    return datetime.datetime.now()


def format_duration_until(iso_str: Optional[str], now: Optional[datetime.datetime] = None) -> str:
    """Format time remaining until an ISO-8601 timestamp (e.g., '4h 58m', '2d 20h')."""
    dt = parse_iso_datetime(iso_str)
    if dt is None:
        return ""
    ref = now or _current_time_like(dt)
    if dt.tzinfo is not None and ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    elif dt.tzinfo is None and ref.tzinfo is not None:
        ref = ref.replace(tzinfo=None)

    total_seconds = int((dt - ref).total_seconds())
    if total_seconds <= 0:
        return "now"
    if total_seconds < 60:
        return "<1m"

    total_minutes = total_seconds // 60
    days, rem_minutes = divmod(total_minutes, 1440)
    hours, minutes = divmod(rem_minutes, 60)

    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def format_relative_age(iso_str: Optional[str], now: Optional[datetime.datetime] = None) -> str:
    """Format elapsed time since an ISO-8601 timestamp (e.g., '15s ago', '3m ago')."""
    dt = parse_iso_datetime(iso_str)
    if dt is None:
        return ""
    ref = now or _current_time_like(dt)
    if dt.tzinfo is not None and ref.tzinfo is None:
        ref = ref.replace(tzinfo=datetime.timezone.utc)
    elif dt.tzinfo is None and ref.tzinfo is not None:
        ref = ref.replace(tzinfo=None)

    total_seconds = max(0, int((ref - dt).total_seconds()))
    if total_seconds < 60:
        return f"{total_seconds}s ago"
    total_minutes = total_seconds // 60
    if total_minutes < 60:
        return f"{total_minutes}m ago"
    hours = total_minutes // 60
    if hours < 24:
        return f"{hours}h ago"
    days = hours // 24
    return f"{days}d ago"


def format_local_reset_time(iso_str: Optional[str]) -> str:
    """Convert an ISO-8601 timestamp into local system time string."""
    dt = parse_iso_datetime(iso_str)
    if dt is None:
        return iso_str or "Unknown"
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    tz_label = dt.tzname() or ""
    formatted = dt.strftime("%Y-%m-%d %H:%M")
    return f"{formatted} {tz_label}".strip()


def quota_color(fraction: float) -> str:
    """Select an ANSI color matching the remaining quota level."""
    clamped = max(0.0, min(1.0, float(fraction)))
    if clamped >= 0.50:
        return GREEN
    if clamped >= 0.20:
        return YELLOW
    if clamped <= 0.05:
        return RED + BOLD
    return RED


def render_quota_bar(fraction: float, width: int = 6) -> str:
    """Render a compact color-coded progress bar for remaining quota."""
    clamped = max(0.0, min(1.0, float(fraction)))
    filled = int(round(clamped * width))
    if clamped > 0.0 and filled == 0:
        filled = 1
    bar = ("█" * filled) + ("░" * (width - filled))
    return colorize(bar, quota_color(clamped))


def format_quota_cell(fraction: float, reset_time: Optional[str] = None, width: int = 6) -> str:
    """Format a table cell combining a progress bar, rounded percentage, and reset countdown."""
    clamped = max(0.0, min(1.0, float(fraction)))
    pct_int = int(round(clamped * 100))
    pct_str = colorize(f"{pct_int}%", quota_color(clamped))
    bar = render_quota_bar(clamped, width=width)
    countdown = format_duration_until(reset_time)
    if countdown:
        return f"{bar} {pct_str} {colorize('(' + countdown + ')', DIM)}"
    return f"{bar} {pct_str}"
