"""Tests for shared.utils.rate_limiter."""

from datetime import datetime, timezone

import pytest

from shared.utils.rate_limiter import LinkedInRateLimiter, DAILY_LIMITS


@pytest.fixture
def limiter(store):
    return LinkedInRateLimiter(store)


class TestCanPerform:
    def test_can_perform_when_no_actions(self, limiter):
        assert limiter.can_perform("connection_request") is True
        assert limiter.can_perform("message_sent") is True

    def test_cannot_perform_after_daily_limit(self, limiter, store):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        blob_path = f"campaign_log/{today}.csv"

        # Fill up to the daily limit for connection_request (20)
        rows = [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "campaign_type": "poll_connect",
                "poll_id": "",
                "action": "connection_request",
                "contact_id": f"c{i}",
                "status": "success",
                "details": "",
            }
            for i in range(20)
        ]
        store.write_csv(blob_path, rows)

        assert limiter.can_perform("connection_request") is False

    def test_failed_actions_dont_count(self, limiter, store):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        blob_path = f"campaign_log/{today}.csv"

        rows = [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "campaign_type": "poll_connect",
                "poll_id": "",
                "action": "connection_request",
                "contact_id": f"c{i}",
                "status": "failed",
                "details": "",
            }
            for i in range(20)
        ]
        store.write_csv(blob_path, rows)

        assert limiter.can_perform("connection_request") is True

    def test_unknown_action_type_always_allowed(self, limiter):
        assert limiter.can_perform("some_unknown_action") is True


class TestGetRemainingToday:
    def test_full_capacity(self, limiter):
        assert limiter.get_remaining_today("connection_request") == 20
        assert limiter.get_remaining_today("message_sent") == 50

    def test_partial_usage(self, limiter, store):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        rows = [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "campaign_type": "test",
                "poll_id": "",
                "action": "message_sent",
                "contact_id": f"c{i}",
                "status": "success",
                "details": "",
            }
            for i in range(10)
        ]
        store.write_csv(f"campaign_log/{today}.csv", rows)

        assert limiter.get_remaining_today("message_sent") == 40


class TestRecordAction:
    def test_record_creates_log_entry(self, limiter, store):
        limiter.record_action(
            action_type="message_sent",
            contact_id="c1",
            campaign_type="poll_promote",
            poll_id="poll_001",
        )

        blobs = store.list_blobs("campaign_log/")
        assert len(blobs) == 1
        rows = store.read_csv(blobs[0])
        assert len(rows) == 1
        assert rows[0]["action"] == "message_sent"
