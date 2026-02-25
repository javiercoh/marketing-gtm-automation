"""LinkedIn rate limiter.

Reads today's (and optionally this week's) campaign-log CSV to count
how many actions of each type have been performed, and refuses to exceed
safe daily/weekly thresholds.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)

# Safe daily/weekly limits for LinkedIn actions via PhantomBuster.
DAILY_LIMITS: dict[str, int] = {
    "connection_request": 20,
    "message_sent": 50,
}

WEEKLY_LIMITS: dict[str, int] = {
    "connection_request": 80,
    "message_sent": 200,
}

MIN_DELAY_SECONDS = 30
JITTER_MAX_SECONDS = 10


class LinkedInRateLimiter:
    """Enforce daily and weekly LinkedIn action limits."""

    def __init__(self, store: BlobCSVStore) -> None:
        self._store = store

    def _count_actions_for_date(self, date_str: str, action_type: str) -> int:
        """Count successful actions of *action_type* on *date_str*."""
        blob_path = f"campaign_log/{date_str}.csv"
        rows = self._store.read_csv(blob_path)
        return sum(
            1 for r in rows
            if r.get("action") == action_type and r.get("status") == "success"
        )

    def _count_today(self, action_type: str) -> int:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return self._count_actions_for_date(today, action_type)

    def _count_this_week(self, action_type: str) -> int:
        now = datetime.now(timezone.utc)
        total = 0
        for i in range(7):
            day = (now - timedelta(days=i)).strftime("%Y-%m-%d")
            total += self._count_actions_for_date(day, action_type)
        return total

    def can_perform(self, action_type: str) -> bool:
        """Return ``True`` if we are below both daily and weekly limits."""
        daily_limit = DAILY_LIMITS.get(action_type)
        weekly_limit = WEEKLY_LIMITS.get(action_type)

        if daily_limit is not None:
            if self._count_today(action_type) >= daily_limit:
                logger.warning("Daily limit reached for '%s'", action_type)
                return False

        if weekly_limit is not None:
            if self._count_this_week(action_type) >= weekly_limit:
                logger.warning("Weekly limit reached for '%s'", action_type)
                return False

        return True

    def get_remaining_today(self, action_type: str) -> int:
        """Return how many more actions of *action_type* can be performed today."""
        daily_limit = DAILY_LIMITS.get(action_type, 0)
        used = self._count_today(action_type)
        return max(0, daily_limit - used)

    def record_action(
        self, action_type: str, contact_id: str = "", campaign_type: str = "",
        poll_id: str = "", details: str = "",
    ) -> None:
        """Log a successful action to today's campaign log."""
        self._store.log_campaign_action(
            campaign_type=campaign_type,
            action=action_type,
            status="success",
            poll_id=poll_id,
            contact_id=contact_id,
            details=details,
        )
