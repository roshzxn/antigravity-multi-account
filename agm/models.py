"""
Data models and typed structures for Antigravity Multi-Account Manager.
"""

from dataclasses import dataclass, field
import datetime
from enum import Enum
from pathlib import Path
import re
from typing import Any, Dict, List, Optional


def parse_iso_datetime(iso_str: Optional[str]) -> Optional[datetime.datetime]:
    """Parse an ISO-8601 timestamp (including trailing 'Z') on Python 3.8+."""
    if not iso_str or not isinstance(iso_str, str):
        return None
    s = iso_str.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    # Truncate fractional seconds beyond 6 digits (e.g. Go nanoseconds) for Python < 3.11
    s = re.sub(r"\.(\d{6})\d+", r".\1", s)
    try:
        return datetime.datetime.fromisoformat(s)
    except ValueError:
        return None


class TokenStatus(str, Enum):
    ACTIVE_AUTO_REFRESH = "Active (Auto-refresh)"
    ACTIVE = "Active"
    EXPIRED = "Expired"
    MISSING = "Needs Login"
    ERROR = "Error"


@dataclass
class TokenMetadata:
    email: str
    status: TokenStatus
    expiry_str: Optional[str] = None
    expiry_dt: Optional[datetime.datetime] = None
    has_refresh: bool = False
    auth_method: str = "consumer"
    sub: Optional[str] = None
    raw_data: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_valid(self) -> bool:
        return self.status in (TokenStatus.ACTIVE_AUTO_REFRESH, TokenStatus.ACTIVE)


@dataclass
class AccountProfile:
    name: str
    email: str
    path: Path
    created_at: Optional[str] = None
    last_used: Optional[str] = None
    is_active: bool = False
    token_meta: Optional[TokenMetadata] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "email": self.email,
            "path": str(self.path),
            "created_at": self.created_at,
            "last_used": self.last_used,
        }


@dataclass
class HealthCheckItem:
    name: str
    passed: bool
    status: str
    details: str


@dataclass
class QuotaBucket:
    id: str
    name: str
    window: str
    remaining_fraction: float
    reset_time: Optional[str] = None
    description: Optional[str] = None

    @property
    def remaining_percent(self) -> float:
        """Return clamped remaining percentage rounded to one decimal place."""
        clamped = max(0.0, min(1.0, float(self.remaining_fraction)))
        return round(clamped * 100.0, 1)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "window": self.window,
            "remaining_fraction": float(self.remaining_fraction),
            "remaining_percent": self.remaining_percent,
            "reset_time": self.reset_time,
            "description": self.description,
        }


@dataclass
class QuotaGroup:
    name: str
    description: Optional[str] = None
    buckets: List[QuotaBucket] = field(default_factory=list)

    def get_bucket(self, window: str) -> Optional[QuotaBucket]:
        """Find a bucket matching the given window identifier (e.g. '5h', 'weekly')."""
        target = window.lower()
        for b in self.buckets:
            if b.window.lower() == target or target in b.id.lower():
                return b
        return None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "buckets": [b.to_dict() for b in self.buckets],
        }


@dataclass
class ProfileQuota:
    profile: str
    status: str
    groups: List[QuotaGroup] = field(default_factory=list)
    description: Optional[str] = None
    error: Optional[str] = None
    fetched_at: Optional[str] = None
    from_cache: bool = False

    def min_fraction(self, window: Optional[str] = None) -> Optional[float]:
        """Return the lowest remaining fraction across groups (optionally filtered by window)."""
        fractions: List[float] = []
        for g in self.groups:
            for b in g.buckets:
                if window is None or b.window.lower() == window.lower() or window.lower() in b.id.lower():
                    fractions.append(max(0.0, min(1.0, float(b.remaining_fraction))))
        return min(fractions) if fractions else None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "profile": self.profile,
            "status": self.status,
            "groups": [g.to_dict() for g in self.groups],
            "description": self.description,
            "error": self.error,
            "fetched_at": self.fetched_at,
            "from_cache": self.from_cache,
        }
