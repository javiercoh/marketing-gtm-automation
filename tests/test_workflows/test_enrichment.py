"""Tests for shared.workflows.enrichment."""

from unittest.mock import MagicMock, patch

import pytest

from shared.workflows.enrichment import run_daily_enrichment, run_personal_email_extraction


@pytest.fixture
def seeded_store(store):
    """Store with contacts that need enrichment."""
    for i in range(3):
        store.upsert_contact({
            "linkedin_url": f"https://linkedin.com/in/user{i}",
            "first_name": f"User{i}",
            "last_name": "Test",
            "company_domain": "acme.com",
            "engagement_score": "10",
            "corporate_email": "",
        })
    # Already enriched — should be skipped.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/enriched",
        "first_name": "Enriched",
        "corporate_email": "enriched@acme.com",
        "engagement_score": "15",
    })
    # Low engagement — should be skipped.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/lowscore",
        "first_name": "Low",
        "engagement_score": "2",
        "corporate_email": "",
    })
    return store


class TestRunDailyEnrichment:
    @pytest.mark.asyncio
    @patch("shared.workflows.enrichment._get_store")
    @patch("shared.workflows.enrichment.EmailEnrichmentEngine")
    async def test_enriches_eligible_contacts(self, mock_engine_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_engine = MagicMock()
        mock_engine_cls.return_value = mock_engine

        def fake_enrich(contacts, max_pb_credits=30):
            for c in contacts:
                c["corporate_email"] = f"{c['first_name'].lower()}@acme.com"
                c["email_enrichment_source"] = "phantombuster"
                c["email_enrichment_date"] = "2026-02-25T10:00:00Z"
            return contacts

        mock_engine.enrich_batch.side_effect = fake_enrich

        result = await run_daily_enrichment()

        assert result["enriched"] == 3
        assert result["total_eligible"] == 3

        contacts = seeded_store.read_csv("contacts.csv")
        user0 = next(c for c in contacts if c["linkedin_url"] == "https://linkedin.com/in/user0")
        assert user0["corporate_email"] == "user0@acme.com"

    @pytest.mark.asyncio
    @patch("shared.workflows.enrichment._get_store")
    async def test_no_eligible_contacts(self, mock_store_fn, store):
        mock_store_fn.return_value = store
        result = await run_daily_enrichment()
        assert result["enriched"] == 0
        assert result["reason"] == "no_eligible"


class TestRunPersonalEmailExtraction:
    @pytest.mark.asyncio
    @patch("shared.workflows.enrichment._get_store")
    @patch("shared.workflows.enrichment.PhantomBusterClient")
    @patch("shared.workflows.enrichment.EmailEnrichmentEngine")
    async def test_extracts_personal_emails(
        self, mock_engine_cls, mock_pb_cls, mock_store_fn, seeded_store
    ):
        mock_store_fn.return_value = seeded_store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.wait_for_completion.return_value = {"status": "finished"}
        mock_pb.download_results.return_value = [
            {"linkedin_url": "https://linkedin.com/in/user0", "email": "user0@gmail.com"},
            {"linkedin_url": "https://linkedin.com/in/user1", "email": "user1@gmail.com"},
        ]

        mock_engine = MagicMock()
        mock_engine_cls.return_value = mock_engine
        mock_engine.extract_personal_emails.return_value = "container_pe"

        result = await run_personal_email_extraction()

        assert result["extracted"] == 2

        contacts = seeded_store.read_csv("contacts.csv")
        user0 = next(c for c in contacts if c["linkedin_url"] == "https://linkedin.com/in/user0")
        assert user0["personal_email"] == "user0@gmail.com"

    @pytest.mark.asyncio
    @patch("shared.workflows.enrichment._get_store")
    @patch("shared.workflows.enrichment.PhantomBusterClient")
    @patch("shared.workflows.enrichment.EmailEnrichmentEngine")
    async def test_handles_unfinished_run(
        self, mock_engine_cls, mock_pb_cls, mock_store_fn, store
    ):
        mock_store_fn.return_value = store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.wait_for_completion.return_value = {"status": "error"}

        mock_engine = MagicMock()
        mock_engine_cls.return_value = mock_engine
        mock_engine.extract_personal_emails.return_value = "container_err"

        result = await run_personal_email_extraction()

        assert result["extracted"] == 0
        assert result["reason"] == "not_finished"
