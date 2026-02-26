"""Tests for shared.workflows.poll_campaign (v3)."""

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


# ── Phase 3: Connect (v3 — Sales Nav support) ─────────────────────

class TestRunPollConnect:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_connect_via_apollo(self, mock_pb_cls, mock_apollo_cls, mock_store_fn, seeded_store):
        """Default path: Apollo search → PB Auto Connect."""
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
        mock_apollo.search_people.assert_called_once()

        # New contacts should be in contacts.csv with source=apollo.
        contacts = seeded_store.read_csv("contacts.csv")
        urls = {c["linkedin_url"] for c in contacts}
        assert "https://linkedin.com/in/new1" in urls

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_connect_via_sales_nav(self, mock_pb_cls, mock_store_fn, seeded_store):
        """Sales Navigator path: PB Sales Nav Export → PB Auto Connect."""
        mock_store_fn.return_value = seeded_store

        mock_pb = MagicMock()
        mock_pb_cls.return_value = mock_pb
        # First call = sales nav export, second call = auto connect
        mock_pb.launch_sales_nav_export.return_value = "c_nav"
        mock_pb.wait_for_completion.return_value = {"status": "finished"}
        mock_pb.download_results.side_effect = [
            # Sales Nav Export results
            [{"linkedin_url": "https://linkedin.com/in/nav1", "first_name": "Nav1", "name": "Nav1 Test", "title": "CMO"}],
            # Auto Connect results
            [{"status": "ok", "email": "nav1@corp.com"}],
        ]
        mock_pb.launch_phantom.return_value = "c_conn"

        result = await run_poll_connect(
            "poll_001", sales_nav_url="https://www.linkedin.com/sales/search/people?query=..."
        )

        assert result["connected"] == 1
        mock_pb.launch_sales_nav_export.assert_called_once()

        # Contact should have source=sales_navigator and corporate_email from discovery.
        contacts = seeded_store.read_csv("contacts.csv")
        nav1 = next(c for c in contacts if c["linkedin_url"] == "https://linkedin.com/in/nav1")
        assert nav1["source"] == "sales_navigator"
        assert nav1["corporate_email"] == "nav1@corp.com"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.ApolloClient")
    async def test_connect_skips_existing_contacts(self, mock_apollo_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_apollo = MagicMock()
        mock_apollo_cls.return_value = mock_apollo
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

        voters = seeded_store.read_csv("poll_voters/poll_001_voters.csv")
        assert len(voters) == 2

        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "voters_extracted"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    async def test_extract_skips_non_promoted_polls(self, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store
        result = await run_poll_extract()
        assert result["polls_processed"] == 0


# ── Phase 5: Followup ───────────────────────────────────────────────

class TestRunPollFollowup:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.PhantomBusterClient")
    async def test_followup_sends_messages(self, mock_pb_cls, mock_store_fn, seeded_store):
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


# ── Phase 6: Enrich + Klenty (v3) ─────────────────────────────────

class TestRunPollEnrich:
    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.EmailEnrichmentEngine")
    @patch("shared.workflows.poll_campaign.KlentyClient")
    async def test_enrich_and_add_to_klenty(
        self, mock_klenty_cls, mock_engine_cls, mock_store_fn, seeded_store
    ):
        seeded_store.upsert_poll({"id": "poll_001", "status": "followup_sent"})
        from shared.storage.blob_csv import POLL_VOTERS_HEADERS
        seeded_store.write_csv("poll_voters/poll_001_voters.csv", [
            {"contact_id": "c1", "linkedin_url": "https://linkedin.com/in/user0",
             "linkedin_name": "User0", "vote_option": "Yes",
             "followup_sent": "true", "followup_date": ""},
        ], headers=POLL_VOTERS_HEADERS)
        seeded_store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/user0",
            "engagement_score": "15",
            "company_domain": "acme.com",
        })

        mock_store_fn.return_value = seeded_store

        # Mock engine to simulate successful enrichment.
        mock_engine = MagicMock()
        mock_engine_cls.return_value = mock_engine

        def fake_enrich_batch(contacts, max_pb_credits=50):
            for c in contacts:
                c["corporate_email"] = f"{c.get('first_name', 'x').lower()}@acme.com"
                c["email_enrichment_source"] = "phantombuster"
                c["email_enrichment_date"] = "2026-02-25T10:00:00Z"
            return contacts

        mock_engine.enrich_batch.side_effect = fake_enrich_batch

        mock_klenty = MagicMock()
        mock_klenty_cls.return_value = mock_klenty
        mock_klenty.create_prospect.return_value = {"_id": "kp_001"}
        mock_klenty.start_cadence.return_value = {"success": True}

        result = await run_poll_enrich()

        assert result["polls_processed"] == 1
        detail = result["details"][0]
        assert detail["enriched"] >= 1
        assert detail["klenty_added"] >= 1

        # Contact should be updated in store.
        contacts = seeded_store.read_csv("contacts.csv")
        user0 = next(c for c in contacts if c["linkedin_url"] == "https://linkedin.com/in/user0")
        assert user0["corporate_email"] == "user0@acme.com"
        assert user0["in_email_cadence"] == "true"
        assert user0["klenty_prospect_id"] == "kp_001"

        # Poll should be completed.
        polls = seeded_store.read_csv("polls.csv")
        assert polls[0]["status"] == "completed"

    @pytest.mark.asyncio
    @patch("shared.workflows.poll_campaign._get_store")
    @patch("shared.workflows.poll_campaign.EmailEnrichmentEngine")
    @patch("shared.workflows.poll_campaign.KlentyClient")
    async def test_enrich_skips_low_engagement(
        self, mock_klenty_cls, mock_engine_cls, mock_store_fn, seeded_store
    ):
        """Contacts with engagement < 10 should not be enriched."""
        seeded_store.upsert_poll({"id": "poll_001", "status": "followup_sent"})
        from shared.storage.blob_csv import POLL_VOTERS_HEADERS
        seeded_store.write_csv("poll_voters/poll_001_voters.csv", [
            {"contact_id": "c1", "linkedin_url": "https://linkedin.com/in/user0",
             "linkedin_name": "User0", "vote_option": "Yes",
             "followup_sent": "true", "followup_date": ""},
        ], headers=POLL_VOTERS_HEADERS)
        # Engagement score is default 0 (below 10 threshold).

        mock_store_fn.return_value = seeded_store

        mock_engine = MagicMock()
        mock_engine_cls.return_value = mock_engine
        mock_engine.enrich_batch.return_value = []

        mock_klenty_cls.return_value = MagicMock()

        result = await run_poll_enrich()

        # Engine should be called with empty list.
        mock_engine.enrich_batch.assert_called_once()
        args = mock_engine.enrich_batch.call_args[0][0]
        assert len(args) == 0
