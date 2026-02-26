"""Tests for shared.clients.apollo (v3 — search + emergency enrich only)."""

import pytest
import responses

from shared.clients.apollo import BASE_URL, ApolloClient, ApolloError


@pytest.fixture
def client():
    return ApolloClient(api_key="test-key")


class TestSearchPeople:
    @responses.activate
    def test_returns_people(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={
                "people": [
                    {"name": "Alice", "title": "CMO"},
                    {"name": "Bob", "title": "VP Marketing"},
                ],
            },
            status=200,
        )
        results = client.search_people(
            filters={"person_titles": ["CMO", "VP Marketing"]},
        )
        assert len(results) == 2
        assert results[0]["name"] == "Alice"

    @responses.activate
    def test_empty_results(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={"people": []},
            status=200,
        )
        assert client.search_people() == []

    @responses.activate
    def test_includes_api_key_in_body(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={"people": []},
            status=200,
        )
        client.search_people()
        assert b"test-key" in responses.calls[0].request.body


class TestEnrichPerson:
    @responses.activate
    def test_returns_enriched_data(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/people/match",
            json={
                "person": {
                    "name": "Alice Smith",
                    "email": "alice@example.com",
                    "linkedin_url": "https://li/alice",
                }
            },
            status=200,
        )
        person = client.enrich_person(linkedin_url="https://li/alice")
        assert person["email"] == "alice@example.com"

    @responses.activate
    def test_enrichment_with_name_and_domain(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/people/match",
            json={"person": {"name": "Bob", "email": "bob@corp.io"}},
            status=200,
        )
        person = client.enrich_person(
            first_name="Bob", last_name="Jones", domain="corp.io"
        )
        assert person["email"] == "bob@corp.io"


class TestErrorHandling:
    @responses.activate
    def test_raises_on_401(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={"error": "unauthorized"},
            status=401,
        )
        with pytest.raises(ApolloError):
            client.search_people()

    @responses.activate
    def test_retries_on_500(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={},
            status=500,
        )
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={"people": [{"name": "Alice"}]},
            status=200,
        )
        results = client.search_people()
        assert len(results) == 1
