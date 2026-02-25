"""Tests for shared.clients.getlate."""

import pytest
import responses

from shared.clients.getlate import BASE_URL, GetlateClient, GetlateError


@pytest.fixture
def client():
    return GetlateClient(api_key="test-key", linkedin_account_id="acc_123")


class TestCreateLinkedInPost:
    @responses.activate
    def test_basic_text_post(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_abc", "status": "scheduled"},
            status=200,
        )
        result = client.create_linkedin_post(
            text="Hello LinkedIn! #marketing",
            schedule_time="2026-03-04T09:00:00Z",
        )
        assert result["post_id"] == "post_abc"
        assert result["status"] == "scheduled"

        # Check request payload
        import json
        body = json.loads(responses.calls[0].request.body)
        assert body["content"] == "Hello LinkedIn! #marketing"
        assert body["scheduledFor"] == "2026-03-04T09:00:00Z"
        assert body["platforms"][0]["accountId"] == "acc_123"

    @responses.activate
    def test_post_with_image(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_img"},
            status=200,
        )
        result = client.create_linkedin_post(
            text="Check out this chart",
            image_url="https://blob.azure.com/images/chart.png",
        )
        import json
        body = json.loads(responses.calls[0].request.body)
        assert body["mediaItems"][0]["url"] == "https://blob.azure.com/images/chart.png"

    @responses.activate
    def test_post_with_first_comment(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_fc"},
            status=200,
        )
        client.create_linkedin_post(
            text="Main post",
            first_comment="Read more: https://blog.example.com/post-1",
        )
        import json
        body = json.loads(responses.calls[0].request.body)
        platform_data = body["platforms"][0]["platformSpecificData"]
        assert platform_data["firstComment"] == "Read more: https://blog.example.com/post-1"

    @responses.activate
    def test_first_comment_truncated_at_1250(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_trunc"},
            status=200,
        )
        long_comment = "x" * 2000
        client.create_linkedin_post(text="Post", first_comment=long_comment)
        import json
        body = json.loads(responses.calls[0].request.body)
        fc = body["platforms"][0]["platformSpecificData"]["firstComment"]
        assert len(fc) == 1250

    @responses.activate
    def test_publish_now(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_now"},
            status=200,
        )
        result = client.create_linkedin_post(text="Right now", publish_now=True)
        assert result["status"] == "published"

        import json
        body = json.loads(responses.calls[0].request.body)
        assert body["publishNow"] is True
        assert "scheduledFor" not in body


class TestGetPostStatus:
    @responses.activate
    def test_returns_post_data(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/posts/post_abc",
            json={"id": "post_abc", "status": "published"},
            status=200,
        )
        status = client.get_post_status("post_abc")
        assert status["status"] == "published"


class TestGetAccounts:
    @responses.activate
    def test_returns_accounts(self, client):
        responses.add(
            responses.GET,
            f"{BASE_URL}/accounts",
            json={"accounts": [{"id": "acc_123", "platform": "linkedin"}]},
            status=200,
        )
        accounts = client.get_accounts()
        assert len(accounts) == 1
        assert accounts[0]["platform"] == "linkedin"


class TestErrorHandling:
    @responses.activate
    def test_raises_on_401(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"error": "unauthorized"},
            status=401,
        )
        with pytest.raises(GetlateError):
            client.create_linkedin_post(text="fail")

    @responses.activate
    def test_retries_on_503(self, client):
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={},
            status=503,
        )
        responses.add(
            responses.POST,
            f"{BASE_URL}/posts",
            json={"id": "post_retry"},
            status=200,
        )
        result = client.create_linkedin_post(text="retry test")
        assert result["post_id"] == "post_retry"
