"""Tests for shared.clients.phantombuster."""

import json

import pytest
import responses

from shared.clients.phantombuster import (
    BASE_URL,
    PhantomBusterClient,
    PhantomBusterError,
    SlotBusyError,
)


@pytest.fixture
def client():
    return PhantomBusterClient(api_key="test-key")


class TestGetAgentInfo:
    @responses.activate
    def test_returns_agent_data(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"id": "agent_1", "name": "Poll Voter", "running": False},
            status=200,
        )
        info = client.get_agent_info("agent_1")
        assert info["name"] == "Poll Voter"
        assert info["running"] is False

    @responses.activate
    def test_raises_on_404(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"error": "not found"},
            status=404,
        )
        with pytest.raises(PhantomBusterError):
            client.get_agent_info("bad_id")


class TestLaunchPhantom:
    @responses.activate
    def test_launch_returns_container_id(self, client):
        # Agent is not running → slot is free
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"id": "agent_1", "running": False},
            status=200,
        )
        responses.add(
            responses.POST,
            f"{BASE_URL}/agents/launch",
            json={"containerId": "c123"},
            status=200,
        )
        cid = client.launch_phantom("agent_1", arguments={"url": "https://poll"})
        assert cid == "c123"

    @responses.activate
    def test_launch_with_no_arguments(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"id": "a1", "running": False},
            status=200,
        )
        responses.add(
            responses.POST,
            f"{BASE_URL}/agents/launch",
            json={"containerId": "c1"},
            status=200,
        )
        cid = client.launch_phantom("a1")
        assert cid == "c1"


class TestGetRunStatus:
    @responses.activate
    def test_returns_status(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/containers/fetch",
            json={"status": "finished", "exitCode": 0, "resultObject": "https://s3/result.csv"},
            status=200,
        )
        status = client.get_run_status("c123")
        assert status["status"] == "finished"
        assert status["resultObject"] == "https://s3/result.csv"


class TestWaitForCompletion:
    @responses.activate
    def test_returns_immediately_if_finished(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/containers/fetch",
            json={"status": "finished"},
            status=200,
        )
        result = client.wait_for_completion("c1", timeout=5, poll_interval=1)
        assert result["status"] == "finished"

    @responses.activate
    def test_returns_on_error_status(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/containers/fetch",
            json={"status": "error"},
            status=200,
        )
        result = client.wait_for_completion("c1", timeout=5, poll_interval=1)
        assert result["status"] == "error"


class TestDownloadResults:
    @responses.activate
    def test_downloads_and_parses_csv(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/containers/fetch",
            json={"resultObject": "https://s3.example.com/result.csv"},
            status=200,
        )
        responses.add(
            responses.GET,
            "https://s3.example.com/result.csv",
            body="name,linkedin_url,vote_option\nAlice,https://li/alice,Yes\nBob,https://li/bob,No\n",
            status=200,
        )
        rows = client.download_results("c1")
        assert len(rows) == 2
        assert rows[0]["name"] == "Alice"
        assert rows[1]["vote_option"] == "No"

    @responses.activate
    def test_empty_result_object(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/containers/fetch",
            json={"resultObject": ""},
            status=200,
        )
        rows = client.download_results("c1")
        assert rows == []


class TestRetry:
    @responses.activate
    def test_retries_on_429(self, client):
        # First call returns 429, second call succeeds.
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={},
            status=429,
        )
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"id": "a1", "running": False},
            status=200,
        )
        info = client.get_agent_info("a1")
        assert info["id"] == "a1"

    @responses.activate
    def test_no_retry_on_400(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/agents/fetch",
            json={"error": "bad request"},
            status=400,
        )
        with pytest.raises(PhantomBusterError):
            client.get_agent_info("bad")


# ── v3 phantom launchers ────────────────────────────────────────────

def _mock_slot_free_and_launch():
    """Register responses for a free slot check + successful launch."""
    responses.add(
        responses.GET,
        f"{BASE_URL}/agents/fetch",
        json={"id": "agent_x", "running": False},
        status=200,
    )
    responses.add(
        responses.POST,
        f"{BASE_URL}/agents/launch",
        json={"containerId": "c_new"},
        status=200,
    )


class TestLaunchProfileScraper:
    @responses.activate
    def test_launches_with_email_discovery(self, client, monkeypatch):
        monkeypatch.setenv("PB_PROFILE_SCRAPER_AGENT_ID", "scraper_1")
        _mock_slot_free_and_launch()

        cid = client.launch_profile_scraper(
            ["https://li/alice", "https://li/bob"],
            enable_email_discovery=True,
        )
        assert cid == "c_new"

        body = json.loads(responses.calls[1].request.body)
        assert body["arguments"]["emailDiscovery"] is True

    @responses.activate
    def test_launches_without_email_discovery(self, client, monkeypatch):
        monkeypatch.setenv("PB_PROFILE_SCRAPER_AGENT_ID", "scraper_1")
        _mock_slot_free_and_launch()

        cid = client.launch_profile_scraper(
            ["https://li/alice"],
            enable_email_discovery=False,
        )
        assert cid == "c_new"
        body = json.loads(responses.calls[1].request.body)
        assert body["arguments"]["emailDiscovery"] is False


class TestLaunchSalesNavExport:
    @responses.activate
    def test_launches_with_search_url(self, client, monkeypatch):
        monkeypatch.setenv("PB_SALES_NAV_EXPORT_AGENT_ID", "snav_1")
        _mock_slot_free_and_launch()

        cid = client.launch_sales_nav_export(
            "https://linkedin.com/sales/search?query=...", max_results=200
        )
        assert cid == "c_new"
        body = json.loads(responses.calls[1].request.body)
        assert body["arguments"]["searchUrl"] == "https://linkedin.com/sales/search?query=..."
        assert body["arguments"]["numberOfResultsPerLaunch"] == 200


class TestLaunchConnectionsToEmails:
    @responses.activate
    def test_launches_with_limit(self, client, monkeypatch):
        monkeypatch.setenv("PB_CONNECTIONS_EMAILS_AGENT_ID", "conn_1")
        _mock_slot_free_and_launch()

        cid = client.launch_connections_to_emails(max_per_day=75)
        assert cid == "c_new"
        body = json.loads(responses.calls[1].request.body)
        assert body["arguments"]["numberOfProfilesPerLaunch"] == 75


class TestLaunchEmailFinder:
    @responses.activate
    def test_launches_with_contacts(self, client, monkeypatch):
        monkeypatch.setenv("PB_EMAIL_FINDER_AGENT_ID", "efinder_1")
        _mock_slot_free_and_launch()

        contacts = [
            {"firstName": "Alice", "lastName": "Smith", "companyDomain": "acme.com"},
            {"firstName": "Bob", "lastName": "Jones", "companyDomain": "corp.io"},
        ]
        cid = client.launch_email_finder(contacts)
        assert cid == "c_new"


class TestGetRemainingEmailCredits:
    @responses.activate
    def test_returns_credits(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/users/fetch",
            json={"emailCredits": {"remaining": 420, "total": 500}},
            status=200,
        )
        remaining = client.get_remaining_email_credits()
        assert remaining == 420
