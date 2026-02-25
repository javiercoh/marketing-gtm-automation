"""Tests for shared.clients.apollo."""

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
                    {"name": "Alice", "linkedin_url": "https://li/alice", "title": "CMO"},
                    {"name": "Bob", "linkedin_url": "https://li/bob", "title": "VP Marketing"},
                ],
                "pagination": {"page": 1, "per_page": 25, "total_entries": 2},
            },
            status=200,
        )

        results = client.search_people(
            filters={"person_titles": ["CMO", "VP Marketing"]},
            page=1,
            per_page=25,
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
        results = client.search_people()
        assert results == []

    @responses.activate
    def test_includes_api_key_in_body(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/mixed_people/search",
            json={"people": []},
            status=200,
        )
        client.search_people()
        body = responses.calls[0].request.body
        assert b"test-key" in body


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
                    "title": "CMO",
                    "organization": {"name": "Acme Corp"},
                }
            },
            status=200,
        )
        person = client.enrich_person(linkedin_url="https://li/alice")
        assert person["email"] == "alice@example.com"
        assert person["name"] == "Alice Smith"

    @responses.activate
    def test_enrichment_with_name_only(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/people/match",
            json={"person": {"name": "Bob"}},
            status=200,
        )
        person = client.enrich_person(first_name="Bob", last_name="Jones", domain="acme.com")
        assert person["name"] == "Bob"


class TestCreateContact:
    @responses.activate
    def test_creates_contact(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/contacts",
            json={"contact": {"id": "abc123"}},
            status=200,
        )
        result = client.create_contact({"first_name": "Alice", "email": "a@b.com"})
        assert "contact" in result


class TestEmailSequence:
    @responses.activate
    def test_add_to_sequence(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/v1/emailer_campaigns/add_contact_ids",
            json={"contacts_added": 2},
            status=200,
        )
        result = client.add_to_email_sequence(["c1", "c2"], "seq_1")
        assert result["contacts_added"] == 2

    @responses.activate
    def test_get_sequences(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/v1/emailer_campaigns",
            json={"emailer_campaigns": [{"id": "s1", "name": "Intro Sequence"}]},
            status=200,
        )
        seqs = client.get_sequences()
        assert len(seqs) == 1
        assert seqs[0]["name"] == "Intro Sequence"


class TestCreditUsage:
    @responses.activate
    def test_returns_health(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/v1/auth/health",
            json={"credits_used": 10, "credits_limit": 100},
            status=200,
        )
        usage = client.get_credit_usage()
        assert usage["credits_used"] == 10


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
