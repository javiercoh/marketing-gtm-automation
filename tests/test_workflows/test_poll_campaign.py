"""Tests for shared.workflows.poll_campaign."""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from shared.workflows.poll_campaign import (
    run_poll_promote,
    run_poll_connect,
    run_poll_extract,
    run_poll_followup,
    run_poll_enrich,
)


@pytest.fixture
def seeded_store(store):
    """Store with a poll and some contacts pre-loaded."""
    store.upsert_poll({
        "id": "poll_001",
        "poll_url": "https://linkedin.com/polls/123",
        "poll_topic": "AI in Marketing",
        "poll_options": "Yes|No|Maybe",
        "blog_url": "https://blog.example.com/ai",
        "posted_date": (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d"),
        "status": "created",
    })

    for i in range(5):
        store.upsert_contact({
            "linkedin_url": f"https://linkedin.com/in/user{i}",
            "first_name": f"User{i}",
            "last_name": "Test",
            "is_1st_connection": "true",
            "has_voted_poll": "false",
            "source": "manual",
        })

    return store


# ── Phase 2: Promote ────────────────────────────────────────────────

class TestRunPollPromote:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_promote_sends_messages(self, mock_pb_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.launch_phantom.return_value = "c123"
        mock_pb.wait_for_completion.return_value = {"status": "finished"}
        mock_pb.download_results.return_value = [
            {"error": ""} for _ in range(5)
        ]

        result = await run_poll_promote("poll_001")

        assert result["sent"] == 5
        mock_pb.launch_phantom.assert_called_once()

        # Poll status should be updated.
        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "promoted"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    async def test_promote_skips_non_created_poll(self, mock_store_fn, seeded_store):
        seeded_store.upsert_poll({"id": "poll_001", "status": "promoted"})
        mock_store_fn.return_value = seeded_store

        result = await run_poll_promote("poll_001")
        assert result["skipped"] is True

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    async def test_promote_raises_for_missing_poll(self, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store
        with pytest.raises(ValueError, match="poll_999"):
            await run_poll_promote("poll_999")


# ── Phase 3: Connect ────────────────────────────────────────────────

class TestRunPollConnect:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_connect_sends_requests(self, mock_pb_cls, mock_apollo_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.search_people.return_value = [
            {"linkedin_url": "https://linkedin.com/in/new1", "first_name": "New1", "name": "New1 Test", "title": "CMO"},
            {"linkedin_url": "https://linkedin.com/in/new2", "first_name": "New2", "name": "New2 Test", "title": "VP"},
        ]

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.launch_phantom.return_value = "c456"
        mock_pb.wait_for_completion.return_value = {"status": "finished"}
        mock_pb.download_results.return_value = [{"status": "ok"}, {"status": "ok"}]

        result = await run_poll_connect("poll_001")

        assert result["connected"] == 2

        # New contacts should be in contacts.csv.
        contacts = seeded_store.read_csv("contacts.csv")
        urls = {c["linkedin_url"] for c in contacts}
        assert "https://linkedin.com/in/new1" in urls
        assert "https://linkedin.com/in/new2" in urls

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    async def test_connect_skips_existing_contacts(self, mock_apollo_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        # Return contacts that already exist.
        mock_apollo.search_people.return_value = [
            {"linkedin_url": "https://linkedin.com/in/user0", "first_name": "User0", "name": "User0"},
        ]

        result = await run_poll_connect("poll_001")
        assert result["connected"] == 0


# ── Phase 4: Extract ────────────────────────────────────────────────

class TestRunPollExtract:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_extract_voters(self, mock_pb_cls, mock_store_fn, seeded_store):
        # Set poll to promoted (and posted 7 days ago which exceeds 5-day delay).
        seeded_store.upsert_poll({"id": "poll_001", "status": "promoted"})
        mock_store_fn.return_value = seeded_store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.launch_phantom.return_value = "c789"
        mock_pb.wait_for_completion.return_value = {"status": "finished"}
        mock_pb.download_results.return_value = [
            {"linkedin_url": "https://linkedin.com/in/voter1", "name": "Voter One", "vote_option": "Yes"},
            {"linkedin_url": "https://linkedin.com/in/voter2", "name": "Voter Two", "vote_option": "No"},
        ]

        result = await run_poll_extract()

        assert result["polls_processed"] == 1
        assert result["details"][0]["voters"] == 2

        # Check voters CSV was created.
        voters = seeded_store.read_csv("poll_voters/poll_001_voters.csv")
        assert len(voters) == 2

        # Poll status should be updated.
        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "voters_extracted"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    async def test_extract_skips_non_promoted_polls(self, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store  # poll is still "created"
        result = await run_poll_extract()
        assert result["polls_processed"] == 0


# ── Phase 5: Followup ───────────────────────────────────────────────

class TestRunPollFollowup:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_followup_sends_messages(self, mock_pb_cls, mock_store_fn, seeded_store):
        # Prepare a poll with extracted voters.
        extraction_time = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
        seeded_store.upsert_poll({
            "id": "poll_001",
            "status": "voters_extracted",
            "voter_extraction_date": extraction_time,
        })
        from shared.storage.blob_csv import POLL_VOTERS_HEADERS
        seeded_store.write_csv("poll_voters/poll_001_voters.csv", [
            {"contact_id": "c1", "linkedin_url": "https://linkedin.com/in/user0",
             "linkedin_name": "User0", "vote_option": "Yes", "followup_sent": "false", "followup_date": ""},
        ], headers=POLL_VOTERS_HEADERS)

        mock_store_fn.return_value = seeded_store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        mock_pb.launch_phantom.return_value = "c_fu"
        mock_pb.wait_for_completion.return_value = {"status": "finished"}

        result = await run_poll_followup()

        assert result["polls_processed"] == 1
        assert result["details"][0]["sent"] == 1

        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "followup_sent"


# ── Phase 6: Enrich ─────────────────────────────────────────────────

class TestRunPollEnrich:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    async def test_enrich_voters(self, mock_apollo_cls, mock_store_fn, seeded_store):
        seeded_store.upsert_poll({"id": "poll_001", "status": "followup_sent"})
        from shared.storage.blob_csv import POLL_VOTERS_HEADERS
        seeded_store.write_csv("poll_voters/poll_001_voters.csv", [
            {"contact_id": "c1", "linkedin_url": "https://linkedin.com/in/user0",
             "linkedin_name": "User0", "vote_option": "Yes", "followup_sent": "true", "followup_date": ""},
        ], headers=POLL_VOTERS_HEADERS)
        # Bump engagement score so contact qualifies.
        seeded_store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/user0",
            "engagement_score": "15",
        })

        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.get_credit_usage.return_value = {"credits_used": 5, "credits_limit": 100}
        mock_apollo.enrich_person.return_value = {
            "email": "user0@example.com",
            "id": "apollo_001",
            "name": "User0 Test",
        }
        mock_apollo.get_sequences.return_value = [{"id": "seq_1", "name": "Intro"}]
        mock_apollo.add_to_email_sequence.return_value = {"contacts_added": 1}

        result = await run_poll_enrich()

        assert result["polls_processed"] == 1
        assert result["details"][0]["enriched"] == 1

        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "completed"

        # Contact should have email now.
        contacts = seeded_store.read_csv("contacts.csv")
        user0 = next(c for c in contacts if c["linkedin_url"] == "https://linkedin.com/in/user0")
        assert user0["email"] == "user0@example.com"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    async def test_enrich_skips_when_no_credits(self, mock_apollo_cls, mock_store_fn, seeded_store):
        seeded_store.upsert_poll({"id": "poll_001", "status": "followup_sent"})
        from shared.storage.blob_csv import POLL_VOTERS_HEADERS
        seeded_store.write_csv("poll_voters/poll_001_voters.csv", [
            {"contact_id": "c1", "linkedin_url": "https://linkedin.com/in/user0",
             "linkedin_name": "User0", "vote_option": "Yes", "followup_sent": "true", "followup_date": ""},
        ], headers=POLL_VOTERS_HEADERS)

        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
        mock_apollo.get_credit_usage.return_value = {"credits_used": 100, "credits_limit": 100}

        result = await run_poll_enrich()
        assert result["details"][0]["reason"] == "no_credits"
