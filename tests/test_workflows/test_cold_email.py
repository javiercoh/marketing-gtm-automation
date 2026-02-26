"""Tests for shared.workflows.cold_email (v3 — Klenty)."""

from unittest.mock import MagicMock, patch

import pytest

from shared.workflows.cold_email import run_cold_email


@pytest.fixture
def seeded_store(store):
    """Store with contacts ready for cold email."""
    for i in range(3):
        store.upsert_contact({
            "linkedin_url": f"https://linkedin.com/in/user{i}",
            "first_name": f"User{i}",
            "last_name": "Test",
            "corporate_email": f"user{i}@example.com",
            "company": "Acme",
            "company_domain": "acme.com",
            "engagement_score": "10",
            "in_email_cadence": "",
            "source": "apollo",
        })
    # Contact without corporate email — should be excluded.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/noemail",
        "first_name": "NoEmail",
        "engagement_score": "15",
        "in_email_cadence": "",
    })
    # Contact already in cadence — should be excluded.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/already",
        "first_name": "Already",
        "corporate_email": "already@example.com",
        "engagement_score": "20",
        "in_email_cadence": "true",
    })
    return store


class TestRunColdEmail:
    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.KlentyClient")
    async def test_adds_eligible_contacts_to_klenty(self, mock_klenty_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_klenty = MagicMock()
        mock_klenty_cls.return_value = mock_klenty
        mock_klenty.import_prospects_to_list.return_value = {"imported": 3, "results": []}

        result = await run_cold_email()

        assert result["added"] == 3
        assert result["cadence"] == "cold-intro"
        mock_klenty.import_prospects_to_list.assert_called_once()

        # All args should use corporate_email as "Email".
        call_args = mock_klenty.import_prospects_to_list.call_args
        prospects = call_args[0][0]
        assert all(p.get("Email") for p in prospects)
        assert call_args[0][1] == "cold-outreach"

        # Contacts should be marked as in_email_cadence.
        contacts = seeded_store.read_csv("contacts.csv")
        for c in contacts:
            if c.get("corporate_email") and c.get("first_name", "").startswith("User"):
                assert c["in_email_cadence"] == "true"
                assert c["klenty_cadence_name"] == "cold-intro"

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    async def test_no_eligible_contacts(self, mock_store_fn, store):
        mock_store_fn.return_value = store
        result = await run_cold_email()
        assert result["added"] == 0
        assert result["reason"] == "no_eligible_contacts"

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.KlentyClient")
    async def test_handles_klenty_error(self, mock_klenty_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_klenty = MagicMock()
        mock_klenty_cls.return_value = mock_klenty
        mock_klenty.import_prospects_to_list.side_effect = Exception("Klenty down")

        result = await run_cold_email()
        assert result["added"] == 0
        assert "error" in result

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.KlentyClient")
    async def test_excludes_low_engagement(self, mock_klenty_cls, mock_store_fn, store):
        """Contacts with engagement_score < 5 should be excluded."""
        store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/low",
            "corporate_email": "low@test.com",
            "engagement_score": "2",
            "in_email_cadence": "",
        })
        mock_store_fn.return_value = store

        result = await run_cold_email()
        assert result["added"] == 0
        assert result["reason"] == "no_eligible_contacts"
