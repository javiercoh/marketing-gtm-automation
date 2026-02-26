"""Tests for shared.enrichment.waterfall."""

from unittest.mock import MagicMock, patch

import pytest

from shared.enrichment.waterfall import EmailEnrichmentEngine


def _make_contact(**overrides) -> dict:
    """Create a minimal contact dict for testing."""
    base = {
        "linkedin_url": "https://linkedin.com/in/alice",
        "first_name": "Alice",
        "last_name": "Smith",
        "company_domain": "acme.com",
        "corporate_email": "",
        "personal_email": "",
        "engagement_score": "10",
        "email_enrichment_source": "",
        "email_enrichment_date": "",
    }
    base.update(overrides)
    return base


@pytest.fixture
def pb_client():
    return MagicMock()


@pytest.fixture
def hunter_client():
    return MagicMock()


@pytest.fixture
def apollo_client():
    return MagicMock()


@pytest.fixture
def engine(pb_client, hunter_client, apollo_client):
    return EmailEnrichmentEngine(
        pb_client=pb_client,
        hunter_client=hunter_client,
        apollo_client=apollo_client,
    )


# ------------------------------------------------------------------
# enrich_corporate_email — waterfall steps
# ------------------------------------------------------------------


class TestEnrichCorporateEmail:
    def test_skips_if_already_has_email(self, engine):
        contact = _make_contact(corporate_email="existing@acme.com")
        result = engine.enrich_corporate_email(contact)
        assert result["corporate_email"] == "existing@acme.com"

    def test_step1_phantombuster_hit(self, engine, pb_client):
        """PB finds email → should stop waterfall."""
        pb_client.launch_email_finder.return_value = "container_1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = [{"email": "alice@acme.com"}]

        contact = _make_contact()
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == "alice@acme.com"
        assert result["email_enrichment_source"] == "phantombuster"
        assert result["email_enrichment_date"]  # non-empty
        # Hunter should NOT be called
        engine._hunter.find_email.assert_not_called()

    def test_step2_hunter_fallback(self, engine, pb_client, hunter_client):
        """PB fails → Hunter succeeds."""
        # PB returns no email
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = [{"email": ""}]

        hunter_client.find_email.return_value = {
            "email": "alice@acme.com",
            "score": 92,
        }

        contact = _make_contact()
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == "alice@acme.com"
        assert result["email_enrichment_source"] == "hunter"

    def test_step2_hunter_low_score_rejected(self, engine, pb_client, hunter_client):
        """Hunter returns email with low score → treated as no-hit."""
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = []

        hunter_client.find_email.return_value = {"email": "maybe@acme.com", "score": 40}

        contact = _make_contact()
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == ""

    def test_step3_apollo_last_resort(
        self, engine, pb_client, hunter_client, apollo_client
    ):
        """PB + Hunter fail, engagement >= 20 → Apollo enriches."""
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = []

        hunter_client.find_email.return_value = {"email": None, "score": 0}

        apollo_client.enrich_person.return_value = {
            "email": "alice@acme.com",
            "name": "Alice Smith",
        }

        contact = _make_contact(engagement_score="25")
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == "alice@acme.com"
        assert result["email_enrichment_source"] == "apollo"

    def test_step3_apollo_blocked_by_low_engagement(
        self, engine, pb_client, hunter_client, apollo_client
    ):
        """Engagement < 20 → Apollo NOT called."""
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = []

        hunter_client.find_email.return_value = {"email": None, "score": 0}

        contact = _make_contact(engagement_score="10")
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == ""
        apollo_client.enrich_person.assert_not_called()

    def test_missing_name_skips_pb_and_hunter(
        self, engine, pb_client, hunter_client, apollo_client
    ):
        """No first_name/domain → PB + Hunter skipped, Apollo tried if score."""
        contact = _make_contact(
            first_name="", company_domain="", engagement_score="25"
        )
        apollo_client.enrich_person.return_value = {"email": "a@b.com"}

        result = engine.enrich_corporate_email(contact)

        pb_client.launch_email_finder.assert_not_called()
        hunter_client.find_email.assert_not_called()
        assert result["corporate_email"] == "a@b.com"
        assert result["email_enrichment_source"] == "apollo"

    def test_pb_exception_falls_through(self, engine, pb_client, hunter_client):
        """PB raises → continues to Hunter."""
        pb_client.launch_email_finder.side_effect = Exception("PB down")

        hunter_client.find_email.return_value = {
            "email": "alice@acme.com",
            "score": 95,
        }

        contact = _make_contact()
        result = engine.enrich_corporate_email(contact)

        assert result["corporate_email"] == "alice@acme.com"
        assert result["email_enrichment_source"] == "hunter"


# ------------------------------------------------------------------
# enrich_batch
# ------------------------------------------------------------------


class TestEnrichBatch:
    def test_prioritises_by_engagement(self, engine, pb_client):
        """Higher engagement contacts enriched first."""
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = [{"email": "found@x.com"}]

        contacts = [
            _make_contact(first_name="Low", engagement_score="3"),
            _make_contact(first_name="High", engagement_score="30"),
            _make_contact(first_name="Mid", engagement_score="15"),
        ]

        results = engine.enrich_batch(contacts, max_pb_credits=50)

        # All 3 should be processed
        assert len(results) == 3
        # The first PB call should have been for "High"
        first_call_args = pb_client.launch_email_finder.call_args_list[0]
        assert first_call_args[0][0][0]["firstName"] == "High"

    def test_respects_pb_credit_budget(self, engine, pb_client, hunter_client):
        """After budget exhausted, only Hunter/Apollo are tried."""
        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = []

        hunter_client.find_email.return_value = {"email": None, "score": 0}

        contacts = [
            _make_contact(first_name="A", engagement_score="5"),
            _make_contact(first_name="B", engagement_score="5"),
            _make_contact(first_name="C", engagement_score="5"),
        ]

        engine.enrich_batch(contacts, max_pb_credits=2)

        # PB should be called only 2 times (budget = 2)
        assert pb_client.launch_email_finder.call_count == 2

    def test_skips_already_enriched(self, engine, pb_client):
        """Contacts with existing corporate_email are returned as-is."""
        contacts = [
            _make_contact(corporate_email="has@it.com"),
            _make_contact(first_name="Needs"),
        ]

        pb_client.launch_email_finder.return_value = "c1"
        pb_client.wait_for_completion.return_value = {"status": "finished"}
        pb_client.download_results.return_value = []

        results = engine.enrich_batch(contacts, max_pb_credits=10)
        assert len(results) == 2
        assert results[0]["corporate_email"] == "has@it.com"


# ------------------------------------------------------------------
# extract_personal_emails
# ------------------------------------------------------------------


class TestExtractPersonalEmails:
    def test_launches_pb_connections_phantom(self, engine, pb_client):
        pb_client.launch_connections_to_emails.return_value = "container_99"

        cid = engine.extract_personal_emails(max_per_day=75)

        assert cid == "container_99"
        pb_client.launch_connections_to_emails.assert_called_once_with(
            max_per_day=75
        )


# ------------------------------------------------------------------
# get_credit_status
# ------------------------------------------------------------------


class TestGetCreditStatus:
    def test_returns_credit_summary(self, engine, pb_client, hunter_client):
        pb_client.get_remaining_email_credits.return_value = 420
        hunter_client.get_account_info.return_value = {
            "requests": {"searches": {"used": 10, "available": 25}},
        }

        status = engine.get_credit_status()

        assert status["phantombuster"] == 420
        assert status["hunter"] == 15
        assert status["apollo"] == 100  # hardcoded lifetime cap

    def test_hunter_credits_floor_at_zero(self, engine, pb_client, hunter_client):
        pb_client.get_remaining_email_credits.return_value = 0
        hunter_client.get_account_info.return_value = {
            "requests": {"searches": {"used": 30, "available": 25}},
        }

        status = engine.get_credit_status()

        assert status["hunter"] == 0  # clamped to 0, not negative
