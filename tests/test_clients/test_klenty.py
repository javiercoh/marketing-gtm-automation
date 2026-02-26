"""Tests for shared.clients.klenty."""

import pytest
import responses

from shared.clients.klenty import BASE_URL, KlentyClient, KlentyError


@pytest.fixture
def client():
    return KlentyClient(api_key="test-key", username="user@test.com")


def _user_url(path: str) -> str:
    return f"{BASE_URL}/user/user@test.com{path}"


class TestCreateProspect:
    @responses.activate
    def test_creates_prospect(self, client):
        responses.add(
            responses.POST,
            _user_url("/prospects"),
            json={"_id": "kp_123", "Email": "alice@acme.com"},
            status=200,
        )
        result = client.create_prospect({
            "Email": "alice@acme.com",
            "FirstName": "Alice",
            "LastName": "Smith",
            "Company": "Acme Corp",
        })
        assert result["_id"] == "kp_123"

    @responses.activate
    def test_raises_on_400(self, client):
        responses.add(
            responses.POST,
            _user_url("/prospects"),
            json={"error": "missing email"},
            status=400,
        )
        with pytest.raises(KlentyError):
            client.create_prospect({"FirstName": "NoEmail"})


class TestGetProspect:
    @responses.activate
    def test_returns_prospect(self, client):
        responses.add(
            responses.GET,
            _user_url("/prospects"),
            json={"_id": "kp_123", "Email": "alice@acme.com", "FirstName": "Alice"},
            status=200,
        )
        result = client.get_prospect("alice@acme.com")
        assert result["FirstName"] == "Alice"


class TestGetProspectStatus:
    @responses.activate
    def test_returns_status(self, client):
        responses.add(
            responses.GET,
            _user_url("/prospect-status"),
            json={"cadenceStatus": "active", "prospectStatus": "in_cadence"},
            status=200,
        )
        result = client.get_prospect_status("alice@acme.com")
        assert result["cadenceStatus"] == "active"


class TestCadenceManagement:
    @responses.activate
    def test_start_cadence(self, client):
        responses.add(
            responses.POST,
            _user_url("/startCadence"),
            json={"success": True},
            status=200,
        )
        result = client.start_cadence("alice@acme.com", "cold-intro")
        assert result["success"] is True

        import json
        body = json.loads(responses.calls[0].request.body)
        assert body["Email"] == "alice@acme.com"
        assert body["cadenceName"] == "cold-intro"

    @responses.activate
    def test_stop_cadence_specific(self, client):
        responses.add(
            responses.POST,
            _user_url("/stopCadence"),
            json={"success": True},
            status=200,
        )
        result = client.stop_cadence("alice@acme.com", "cold-intro")
        assert result["success"] is True

    @responses.activate
    def test_stop_all_cadences(self, client):
        responses.add(
            responses.POST,
            _user_url("/stopCadence"),
            json={"success": True},
            status=200,
        )
        client.stop_cadence("alice@acme.com")

        import json
        body = json.loads(responses.calls[0].request.body)
        assert "cadenceName" not in body

    @responses.activate
    def test_get_cadences(self, client):
        responses.add(
            responses.GET,
            _user_url("/team/cadences"),
            json=[{"id": "c1", "name": "cold-intro"}, {"id": "c2", "name": "nurture"}],
            status=200,
        )
        cadences = client.get_cadences()
        assert len(cadences) == 2
        assert cadences[0]["name"] == "cold-intro"

    @responses.activate
    def test_get_cadence_metrics(self, client):
        responses.add(
            responses.POST,
            _user_url("/cadence/metrics"),
            json={
                "prospectsAdded": 50,
                "emailsSent": 45,
                "opened": 20,
                "clicked": 5,
                "replied": 3,
                "bounced": 2,
            },
            status=200,
        )
        metrics = client.get_cadence_metrics("cold-intro", "2026-02-01", "2026-02-28")
        assert metrics["emailsSent"] == 45
        assert metrics["replied"] == 3


class TestBulkImport:
    @responses.activate
    def test_import_prospects_to_list(self, client):
        # Each prospect creates a separate POST call.
        for _ in range(3):
            responses.add(
                responses.POST,
                _user_url("/prospects"),
                json={"_id": "kp_x"},
                status=200,
            )

        contacts = [
            {"Email": "a@b.com", "FirstName": "A"},
            {"Email": "b@b.com", "FirstName": "B"},
            {"Email": "c@b.com", "FirstName": "C"},
        ]
        result = client.import_prospects_to_list(contacts, "cold-outreach")
        assert result["imported"] == 3

        # Each call should have the List field set.
        import json
        for call in responses.calls:
            body = json.loads(call.request.body)
            assert body["List"] == "cold-outreach"


class TestRetry:
    @responses.activate
    def test_retries_on_500(self, client):
        responses.add(responses.GET, _user_url("/prospects"), json={}, status=500)
        responses.add(
            responses.GET,
            _user_url("/prospects"),
            json={"Email": "a@b.com"},
            status=200,
        )
        result = client.get_prospect("a@b.com")
        assert result["Email"] == "a@b.com"
