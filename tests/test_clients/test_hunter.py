"""Tests for shared.clients.hunter."""

import pytest
import responses

from shared.clients.hunter import BASE_URL, HunterClient, HunterError


@pytest.fixture
def client():
    return HunterClient(api_key="test-key")


class TestFindEmail:
    @responses.activate
    def test_returns_email(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-finder",
            json={
                "data": {
                    "email": "alice@acme.com",
                    "score": 95,
                    "position": "CMO",
                    "company": "Acme Corp",
                }
            },
            status=200,
        )
        result = client.find_email("Alice", "Smith", "acme.com")
        assert result["email"] == "alice@acme.com"
        assert result["score"] == 95

    @responses.activate
    def test_no_result(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-finder",
            json={"data": {"email": None, "score": 0}},
            status=200,
        )
        result = client.find_email("Unknown", "Person", "nope.com")
        assert result["email"] is None

    @responses.activate
    def test_sends_api_key(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-finder",
            json={"data": {"email": "a@b.com"}},
            status=200,
        )
        client.find_email("A", "B", "b.com")
        assert "api_key=test-key" in responses.calls[0].request.url


class TestVerifyEmail:
    @responses.activate
    def test_deliverable(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-verifier",
            json={"data": {"result": "deliverable", "score": 98}},
            status=200,
        )
        result = client.verify_email("alice@acme.com")
        assert result["result"] == "deliverable"

    @responses.activate
    def test_undeliverable(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-verifier",
            json={"data": {"result": "undeliverable", "score": 10}},
            status=200,
        )
        result = client.verify_email("bad@nowhere.com")
        assert result["result"] == "undeliverable"


class TestGetAccountInfo:
    @responses.activate
    def test_returns_credits(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/account",
            json={
                "data": {
                    "email": "user@test.com",
                    "plan_name": "free",
                    "requests": {"searches": {"used": 5, "available": 25}},
                }
            },
            status=200,
        )
        info = client.get_account_info()
        assert info["plan_name"] == "free"


class TestErrorHandling:
    @responses.activate
    def test_raises_on_401(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-finder",
            json={"errors": [{"details": "invalid key"}]},
            status=401,
        )
        with pytest.raises(HunterError):
            client.find_email("A", "B", "c.com")

    @responses.activate
    def test_retries_on_429(self, client):
        responses.add(responses.GET, f"{BASE_URL}/email-finder", json={}, status=429)
        responses.add(
            responses.GET,
            f"{BASE_URL}/email-finder",
            json={"data": {"email": "a@b.com"}},
            status=200,
        )
        result = client.find_email("A", "B", "b.com")
        assert result["email"] == "a@b.com"
