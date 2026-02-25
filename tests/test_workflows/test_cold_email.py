"""Tests for shared.workflows.cold_email."""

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
            "email": f"user{i}@example.com",
            "apollo_id": f"apollo_{i}",
            "engagement_score": "10",
            "in_email_sequence": "",
            "source": "apollo",
        })
    # One contact without email — should be excluded.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/noemail",
        "first_name": "NoEmail",
        "engagement_score": "15",
        "in_email_sequence": "",
    })
    # One contact already in sequence — should be excluded.
    store.upsert_contact({
        "linkedin_url": "https://linkedin.com/in/already",
        "first_name": "Already",
        "email": "already@example.com",
        "apollo_id": "apollo_x",
        "engagement_score": "20",
        "in_email_sequence": "true",
    })
    return store


class TestRunColdEmail:
    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.ApolloClient")
    async def test_adds_eligible_contacts_to_sequence(self, mock_apollo_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.get_sequences.return_value = [{"id": "seq_1", "name": "Intro"}]
        mock_apollo.add_to_email_sequence.return_value = {"contacts_added": 3}

        result = await run_cold_email()

        assert result["added"] == 3
        assert result["sequence_id"] == "seq_1"
        mock_apollo.add_to_email_sequence.assert_called_once()

        # Contacts should be marked as in_email_sequence.
        contacts = seeded_store.read_csv("contacts.csv")
        for c in contacts:
            if c.get("email") and c.get("apollo_id") and c.get("first_name", "").startswith("User"):
                assert c["in_email_sequence"] == "true"

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    async def test_no_eligible_contacts(self, mock_store_fn, store):
        mock_store_fn.return_value = store
        result = await run_cold_email()
        assert result["added"] == 0
        assert result["reason"] == "no_eligible_contacts"

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.ApolloClient")
    async def test_no_sequences_configured(self, mock_apollo_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.get_sequences.return_value = []

        result = await run_cold_email()
        assert result["added"] == 0
        assert result["reason"] == "no_sequences"

    @pytest.mark.asyncio
    @patch("shared.workflows.cold_email._get_store")
    @patch("shared.workflows.cold_email.ApolloClient")
    async def test_creates_apollo_contacts_when_no_id(self, mock_apollo_cls, mock_store_fn, store):
        # Contact with email but no apollo_id.
        store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/newcontact",
            "first_name": "New",
            "last_name": "Contact",
            "email": "new@example.com",
            "engagement_score": "10",
            "in_email_sequence": "",
        })
        mock_store_fn.return_value = store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.get_sequences.return_value = [{"id": "seq_1", "name": "Intro"}]
        mock_apollo.create_contact.return_value = {"contact": {"id": "new_apollo_id"}}
        mock_apollo.add_to_email_sequence.return_value = {"contacts_added": 1}

        result = await run_cold_email()

        assert result["added"] == 1
        mock_apollo.create_contact.assert_called_once()
