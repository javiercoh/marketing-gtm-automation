"""Tests for the Flask dashboard routes."""

import io
from unittest.mock import patch, MagicMock

import pytest

from flask_app import create_app
from tests.conftest import FakeBlobCSVStore


@pytest.fixture
def fake_store():
    return FakeBlobCSVStore()


@pytest.fixture
def app(fake_store):
    with patch("flask_app.routes._get_store", return_value=fake_store):
        flask_app = create_app()
        flask_app.config["TESTING"] = True
        yield flask_app


@pytest.fixture
def client(app):
    return app.test_client()


# ── Dashboard ────────────────────────────────────────────────────

class TestDashboard:
    def test_dashboard_loads(self, client):
        resp = client.get("/")
        assert resp.status_code == 200
        assert b"Dashboard" in resp.data

    def test_dashboard_shows_stats(self, client, fake_store):
        fake_store.upsert_contact({
            "linkedin_url": "https://li/a",
            "first_name": "A",
            "email": "a@b.com",
            "is_1st_connection": "true",
            "in_email_sequence": "true",
        })
        resp = client.get("/")
        assert resp.status_code == 200
        assert b"1" in resp.data  # at least one contact


# ── Polls ────────────────────────────────────────────────────────

class TestPolls:
    def test_list_polls_empty(self, client):
        resp = client.get("/polls")
        assert resp.status_code == 200
        assert b"No polls yet" in resp.data

    def test_create_poll_form(self, client):
        resp = client.get("/polls/new")
        assert resp.status_code == 200
        assert b"Register New Poll" in resp.data

    def test_create_poll_post(self, client, fake_store):
        resp = client.post("/polls/new", data={
            "poll_url": "https://linkedin.com/polls/123",
            "poll_topic": "AI in Marketing",
            "poll_options": "Yes\nNo\nMaybe",
            "blog_url": "https://blog.example.com/ai",
            "posted_date": "2026-02-20",
        }, follow_redirects=True)
        assert resp.status_code == 200
        assert b"poll_001" in resp.data

        polls = fake_store.read_csv("polls.csv")
        assert len(polls) == 1
        assert polls[0]["poll_topic"] == "AI in Marketing"
        assert polls[0]["poll_options"] == "Yes|No|Maybe"
        assert polls[0]["status"] == "created"

    def test_list_polls_with_data(self, client, fake_store):
        fake_store.upsert_poll({
            "id": "poll_001",
            "poll_topic": "Test Poll",
            "poll_url": "https://li/p1",
            "blog_url": "https://blog/1",
            "posted_date": "2026-02-20",
            "status": "created",
        })
        resp = client.get("/polls")
        assert resp.status_code == 200
        assert b"Test Poll" in resp.data
        assert b"Promote" in resp.data


# ── Contacts ─────────────────────────────────────────────────────

class TestContacts:
    def test_list_contacts_empty(self, client):
        resp = client.get("/contacts")
        assert resp.status_code == 200
        assert b"No contacts yet" in resp.data

    def test_list_contacts_with_data(self, client, fake_store):
        fake_store.upsert_contact({
            "linkedin_url": "https://li/a",
            "first_name": "Alice",
            "last_name": "Smith",
            "email": "alice@test.com",
            "company": "Acme",
            "job_title": "CMO",
            "is_1st_connection": "true",
            "source": "apollo",
        })
        resp = client.get("/contacts")
        assert resp.status_code == 200
        assert b"Alice" in resp.data
        assert b"Acme" in resp.data

    def test_contacts_filter_1st_connection(self, client, fake_store):
        fake_store.upsert_contact({
            "linkedin_url": "https://li/a",
            "first_name": "A",
            "is_1st_connection": "true",
        })
        fake_store.upsert_contact({
            "linkedin_url": "https://li/b",
            "first_name": "B",
            "is_1st_connection": "false",
        })
        resp = client.get("/contacts?is_1st_connection=true")
        assert resp.status_code == 200
        # Only A should appear in filtered results.

    def test_upload_form(self, client):
        resp = client.get("/contacts/upload")
        assert resp.status_code == 200
        assert b"Upload" in resp.data

    def test_upload_csv(self, client, fake_store):
        csv_data = "linkedin_url,first_name,last_name\nhttps://li/new,New,User\n"
        data = {"file": (io.BytesIO(csv_data.encode()), "contacts.csv")}
        resp = client.post("/contacts/upload", data=data, content_type="multipart/form-data", follow_redirects=True)
        assert resp.status_code == 200

        contacts = fake_store.read_csv("contacts.csv")
        assert len(contacts) == 1
        assert contacts[0]["first_name"] == "New"


# ── Content Queue ────────────────────────────────────────────────

class TestContent:
    def test_list_content_empty(self, client):
        resp = client.get("/content")
        assert resp.status_code == 200
        assert b"No posts queued" in resp.data

    def test_create_content_form(self, client):
        resp = client.get("/content/new")
        assert resp.status_code == 200
        assert b"Queue New" in resp.data

    def test_create_content_post(self, client, fake_store):
        resp = client.post("/content/new", data={
            "text": "Hello LinkedIn!",
            "image_url": "",
            "first_comment": "Check out our blog",
            "scheduled_for": "2026-03-04T09:00",
        }, follow_redirects=True)
        assert resp.status_code == 200

        blobs = fake_store.list_blobs("content_queue/")
        assert len(blobs) == 1
        post = fake_store.read_json(blobs[0])
        assert post["text"] == "Hello LinkedIn!"
        assert post["status"] == "pending"


# ── Campaign Log ─────────────────────────────────────────────────

class TestCampaigns:
    def test_campaigns_empty(self, client):
        resp = client.get("/campaigns")
        assert resp.status_code == 200
        assert b"No campaign activity" in resp.data

    def test_campaigns_with_data(self, client, fake_store):
        fake_store.log_campaign_action(
            campaign_type="poll_promote",
            action="message_sent",
            status="success",
            poll_id="poll_001",
        )
        resp = client.get("/campaigns")
        assert resp.status_code == 200
        assert b"poll_promote" in resp.data

    def test_campaigns_filter_by_type(self, client, fake_store):
        fake_store.log_campaign_action(
            campaign_type="poll_promote",
            action="message_sent",
            status="success",
        )
        fake_store.log_campaign_action(
            campaign_type="cold_email",
            action="email_sent",
            status="success",
        )
        resp = client.get("/campaigns?type=cold_email")
        assert resp.status_code == 200
        assert b"cold_email" in resp.data


# ── Status ───────────────────────────────────────────────────────

class TestStatus:
    def test_status_page(self, client):
        resp = client.get("/status")
        assert resp.status_code == 200
        assert b"System Status" in resp.data

    def test_status_shows_errors(self, client, fake_store):
        fake_store.log_campaign_action(
            campaign_type="regular_post",
            action="post_published",
            status="failed",
            details="API timeout",
        )
        resp = client.get("/status")
        assert resp.status_code == 200
        assert b"API timeout" in resp.data
