"""Tests for shared.storage.blob_csv.BlobCSVStore.

Uses FakeBlobCSVStore from conftest so we don't need Azure credentials.
"""

import json
from datetime import datetime, timezone

import pytest

from shared.storage.blob_csv import (
    CAMPAIGN_LOG_HEADERS,
    CONTACTS_HEADERS,
    POLLS_HEADERS,
    POLL_VOTERS_HEADERS,
    BlobCSVStore,
)


# ── CSV round-trip ───────────────────────────────────────────────────

class TestCSVReadWrite:
    def test_write_and_read_csv(self, store):
        rows = [
            {"name": "Alice", "age": "30"},
            {"name": "Bob", "age": "25"},
        ]
        store.write_csv("test.csv", rows, headers=["name", "age"])
        result = store.read_csv("test.csv")

        assert len(result) == 2
        assert result[0]["name"] == "Alice"
        assert result[1]["age"] == "25"

    def test_read_nonexistent_csv_returns_empty(self, store):
        assert store.read_csv("does_not_exist.csv") == []

    def test_read_empty_blob_returns_empty(self, store):
        store._upload_text("empty.csv", "")
        assert store.read_csv("empty.csv") == []

    def test_write_csv_infers_headers_from_rows(self, store):
        rows = [{"x": "1", "y": "2"}]
        store.write_csv("infer.csv", rows)
        result = store.read_csv("infer.csv")
        assert result == [{"x": "1", "y": "2"}]

    def test_write_csv_empty_rows_with_headers(self, store):
        store.write_csv("hdr.csv", [], headers=["a", "b"])
        text = store._download_text("hdr.csv")
        assert "a,b" in text

    def test_write_csv_empty_rows_no_headers(self, store):
        store.write_csv("blank.csv", [])
        assert store._download_text("blank.csv") == ""


# ── Append ───────────────────────────────────────────────────────────

class TestAppendCSV:
    def test_append_to_existing(self, store):
        store.write_csv("log.csv", [{"a": "1"}], headers=["a"])
        store.append_csv("log.csv", [{"a": "2"}, {"a": "3"}])
        result = store.read_csv("log.csv")
        assert len(result) == 3
        assert [r["a"] for r in result] == ["1", "2", "3"]

    def test_append_creates_new_blob(self, store):
        store.append_csv("new.csv", [{"col": "val"}])
        result = store.read_csv("new.csv")
        assert len(result) == 1
        assert result[0]["col"] == "val"

    def test_append_empty_rows_is_noop(self, store):
        store.write_csv("existing.csv", [{"x": "1"}], headers=["x"])
        store.append_csv("existing.csv", [])
        assert len(store.read_csv("existing.csv")) == 1


# ── JSON round-trip ──────────────────────────────────────────────────

class TestJSON:
    def test_write_and_read_json(self, store):
        data = {"key": "value", "nested": {"a": 1}}
        store.write_json("config.json", data)
        result = store.read_json("config.json")
        assert result == data

    def test_read_nonexistent_json_returns_empty_dict(self, store):
        assert store.read_json("missing.json") == {}


# ── list_blobs ───────────────────────────────────────────────────────

class TestListBlobs:
    def test_list_with_prefix(self, store):
        store._upload_text("campaign_log/2026-01-01.csv", "data")
        store._upload_text("campaign_log/2026-01-02.csv", "data")
        store._upload_text("other.csv", "data")

        blobs = store.list_blobs("campaign_log/")
        assert len(blobs) == 2
        assert "other.csv" not in blobs

    def test_list_empty_prefix(self, store):
        assert store.list_blobs("nonexistent/") == []


# ── Contacts ─────────────────────────────────────────────────────────

class TestUpsertContact:
    def test_insert_new_contact(self, store):
        contact = {
            "linkedin_url": "https://linkedin.com/in/alice",
            "linkedin_name": "Alice Smith",
            "first_name": "Alice",
            "last_name": "Smith",
            "source": "apollo",
        }
        result = store.upsert_contact(contact)

        assert result["id"]  # auto-generated UUID
        assert result["created_at"]
        assert result["engagement_score"] == "0"

        rows = store.read_csv("contacts.csv")
        assert len(rows) == 1
        assert rows[0]["linkedin_url"] == "https://linkedin.com/in/alice"

    def test_update_existing_contact(self, store):
        store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/bob",
            "first_name": "Bob",
        })
        store.upsert_contact({
            "linkedin_url": "https://linkedin.com/in/bob",
            "corporate_email": "bob@acme.com",
        })

        rows = store.read_csv("contacts.csv")
        assert len(rows) == 1
        assert rows[0]["corporate_email"] == "bob@acme.com"
        assert rows[0]["first_name"] == "Bob"
        assert rows[0]["updated_at"]  # should be refreshed

    def test_multiple_contacts(self, store):
        store.upsert_contact({"linkedin_url": "https://linkedin.com/in/a", "first_name": "A"})
        store.upsert_contact({"linkedin_url": "https://linkedin.com/in/b", "first_name": "B"})
        store.upsert_contact({"linkedin_url": "https://linkedin.com/in/c", "first_name": "C"})

        rows = store.read_csv("contacts.csv")
        assert len(rows) == 3


# ── Polls ────────────────────────────────────────────────────────────

class TestUpsertPoll:
    def test_insert_new_poll(self, store):
        poll = {
            "id": "poll_001",
            "poll_url": "https://linkedin.com/polls/123",
            "poll_topic": "AI in Marketing",
            "poll_options": "Yes|No|Maybe",
            "blog_url": "https://blog.example.com/ai",
            "posted_date": "2026-02-20",
        }
        result = store.upsert_poll(poll)

        assert result["status"] == "created"
        assert result["created_at"]

        rows = store.read_csv("polls.csv")
        assert len(rows) == 1
        assert rows[0]["poll_topic"] == "AI in Marketing"

    def test_update_poll_status(self, store):
        store.upsert_poll({"id": "poll_001", "poll_topic": "Topic"})
        store.upsert_poll({"id": "poll_001", "status": "promoted"})

        rows = store.read_csv("polls.csv")
        assert len(rows) == 1
        assert rows[0]["status"] == "promoted"
        assert rows[0]["poll_topic"] == "Topic"


# ── Contacts filtering ───────────────────────────────────────────────

class TestGetContactsByFilter:
    def _seed_contacts(self, store):
        contacts = [
            {"linkedin_url": "u1", "first_name": "A", "is_1st_connection": "true",
             "has_voted_poll": "false", "source": "apollo", "engagement_score": "10"},
            {"linkedin_url": "u2", "first_name": "B", "is_1st_connection": "false",
             "has_voted_poll": "true", "source": "linkedin_poll", "engagement_score": "20"},
            {"linkedin_url": "u3", "first_name": "C", "is_1st_connection": "true",
             "has_voted_poll": "true", "source": "apollo", "engagement_score": "15"},
        ]
        for c in contacts:
            store.upsert_contact(c)

    def test_filter_by_bool_true(self, store):
        self._seed_contacts(store)
        results = store.get_contacts_by_filter(is_1st_connection=True)
        assert len(results) == 2

    def test_filter_by_bool_false(self, store):
        self._seed_contacts(store)
        results = store.get_contacts_by_filter(is_1st_connection=False)
        assert len(results) == 1
        assert results[0]["first_name"] == "B"

    def test_filter_by_string(self, store):
        self._seed_contacts(store)
        results = store.get_contacts_by_filter(source="apollo")
        assert len(results) == 2

    def test_filter_combined(self, store):
        self._seed_contacts(store)
        results = store.get_contacts_by_filter(
            is_1st_connection=True, has_voted_poll=True,
        )
        assert len(results) == 1
        assert results[0]["first_name"] == "C"

    def test_filter_no_match(self, store):
        self._seed_contacts(store)
        results = store.get_contacts_by_filter(source="manual")
        assert results == []


# ── Campaign logging ─────────────────────────────────────────────────

class TestCampaignLog:
    def test_log_creates_daily_file(self, store):
        store.log_campaign_action(
            campaign_type="poll_promote",
            action="message_sent",
            status="success",
            poll_id="poll_001",
            contact_id="c1",
            details='{"msg": "ok"}',
        )

        blobs = store.list_blobs("campaign_log/")
        assert len(blobs) == 1

        rows = store.read_csv(blobs[0])
        assert len(rows) == 1
        assert rows[0]["campaign_type"] == "poll_promote"
        assert rows[0]["status"] == "success"

    def test_multiple_log_entries_same_day(self, store):
        for i in range(3):
            store.log_campaign_action(
                campaign_type="test",
                action=f"action_{i}",
                status="success",
            )

        blobs = store.list_blobs("campaign_log/")
        rows = store.read_csv(blobs[0])
        assert len(rows) == 3


# ── next_poll_id ─────────────────────────────────────────────────────

class TestNextPollId:
    def test_first_poll(self, store):
        assert store.next_poll_id() == "poll_001"

    def test_sequential_ids(self, store):
        store.upsert_poll({"id": "poll_001", "poll_topic": "A"})
        store.upsert_poll({"id": "poll_002", "poll_topic": "B"})
        assert store.next_poll_id() == "poll_003"

    def test_gap_in_ids(self, store):
        store.upsert_poll({"id": "poll_001", "poll_topic": "A"})
        store.upsert_poll({"id": "poll_005", "poll_topic": "B"})
        assert store.next_poll_id() == "poll_006"


# ── v3 schema fields ────────────────────────────────────────────────

class TestV3ContactFields:
    def test_corporate_and_personal_email(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/alice",
            "first_name": "Alice",
            "corporate_email": "alice@acme.com",
            "personal_email": "alice@gmail.com",
            "company_domain": "acme.com",
        })
        rows = store.read_csv("contacts.csv")
        assert rows[0]["corporate_email"] == "alice@acme.com"
        assert rows[0]["personal_email"] == "alice@gmail.com"
        assert rows[0]["company_domain"] == "acme.com"

    def test_klenty_fields(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/bob",
            "klenty_prospect_id": "kp_123",
            "klenty_cadence_name": "cold-intro",
            "in_email_cadence": "true",
        })
        rows = store.read_csv("contacts.csv")
        assert rows[0]["klenty_prospect_id"] == "kp_123"
        assert rows[0]["klenty_cadence_name"] == "cold-intro"
        assert rows[0]["in_email_cadence"] == "true"

    def test_enrichment_source_fields(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/c",
            "email_enrichment_source": "phantombuster",
            "email_enrichment_date": "2026-02-25T10:00:00+00:00",
        })
        rows = store.read_csv("contacts.csv")
        assert rows[0]["email_enrichment_source"] == "phantombuster"

    def test_sales_navigator_source(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/d",
            "source": "sales_navigator",
        })
        rows = store.read_csv("contacts.csv")
        assert rows[0]["source"] == "sales_navigator"


# ── Retargeting audience export ──────────────────────────────────────

class TestExportRetargetingAudience:
    def _seed_contacts_with_personal_email(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/a",
            "first_name": "Alice",
            "last_name": "Smith",
            "personal_email": "alice@gmail.com",
        })
        store.upsert_contact({
            "linkedin_url": "https://li/b",
            "first_name": "Bob",
            "last_name": "Jones",
            "personal_email": "bob@yahoo.com",
        })
        store.upsert_contact({
            "linkedin_url": "https://li/c",
            "first_name": "Charlie",
            # No personal email — should be excluded.
        })

    def test_meta_audience_format(self, store):
        self._seed_contacts_with_personal_email(store)
        path = store.export_retargeting_audience("meta")
        assert path == "retargeting/meta_audience_latest.csv"

        rows = store.read_csv(path)
        assert len(rows) == 2
        assert rows[0]["email"] == "alice@gmail.com"
        assert rows[0]["fn"] == "Alice"
        assert rows[0]["ln"] == "Smith"

    def test_linkedin_audience_format(self, store):
        self._seed_contacts_with_personal_email(store)
        path = store.export_retargeting_audience("linkedin")

        rows = store.read_csv(path)
        assert len(rows) == 2
        assert list(rows[0].keys()) == ["email"]
        assert rows[0]["email"] == "alice@gmail.com"

    def test_google_audience_format(self, store):
        self._seed_contacts_with_personal_email(store)
        path = store.export_retargeting_audience("google")

        rows = store.read_csv(path)
        assert len(rows) == 2
        assert rows[0]["Email"] == "alice@gmail.com"
        assert rows[0]["First Name"] == "Alice"

    def test_unknown_platform_raises(self, store):
        with pytest.raises(ValueError, match="Unknown platform"):
            store.export_retargeting_audience("tiktok")

    def test_no_personal_emails_produces_empty(self, store):
        store.upsert_contact({
            "linkedin_url": "https://li/x",
            "first_name": "X",
        })
        path = store.export_retargeting_audience("meta")
        rows = store.read_csv(path)
        assert len(rows) == 0
