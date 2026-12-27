"""Settings, read once from the environment."""

import os
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///dayclose.db")
    timezone: str = os.getenv("BUSINESS_TIMEZONE", "Asia/Kolkata")
    # Turning this off refuses every write. It is the rollback switch.
    writes_enabled: bool = _flag("WRITES_ENABLED", True)
    # Shows the made-up people on the sign-in page. Never enable with real staff.
    demo_mode: bool = _flag("DEMO_MODE", False)
    # G7 only counts once the MilkMaster boundary is agreed.
    milkmaster_boundary_confirmed: bool = _flag("MILKMASTER_BOUNDARY_CONFIRMED", False)
    # Placeholder collection cut-offs. The real SOP times must come from the business.
    morning_cutoff: time = time.fromisoformat(os.getenv("MORNING_CUTOFF", "08:00"))
    evening_cutoff: time = time.fromisoformat(os.getenv("EVENING_CUTOFF", "19:00"))
    session_hours: int = int(os.getenv("SESSION_HOURS", "12"))

    def today(self) -> date:
        return datetime.now(ZoneInfo(self.timezone)).date()


settings = Settings()
