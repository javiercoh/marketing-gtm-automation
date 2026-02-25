"""Tests for shared.workflows.regular_posting."""

import json
from unittest.mock import MagicMock, patch

import pytest

from shared.workflows.regular_posting import run_regular_post


@pytest.fixture
def seeded_store(store):
    """Store with some posts in the content queue."""
    store.write_json("content_queue/post_001.json", {
        "id": "post_001",
        "text": "Check out our latest blog post! #marketing",
        "image_url": "https://blob.azure.com/images/chart_001.png",
        "first_comment": "Read more: https://blog.example.com/post-1",
        "scheduled_for": "2026-03-04T09:00:00Z",
        "status": "pending",
        "getlate_post_id": None,
    })
    store.write_json("content_queue/post_002.json", {
        "id": "post_002",
        "text": "Another great post",
        "image_url": None,
        "first_comment": None,
        "scheduled_for": "2026-03-06T09:00:00Z",
        "status": "pending",
        "getlate_post_id": None,
    })
    return store


class TestRunRegularPost:
    @pytest.mark.asyncio
    @patch("shared.workflows.regular_posting._get_store")
    @patch("shared.workflows.regular_posting.GetlateClient")
    async def test_publishes_first_pending_post(self, mock_getlate_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_getlate = MagicMock()
        mock_getlate_cls.return_value = mock_getlate
        mock_getlate.create_linkedin_post.return_value = {
            "post_id": "getlate_abc",
            "status": "scheduled",
        }

        result = await run_regular_post()

        assert result["posted"] is True
        assert result["post_id"] == "post_001"
        assert result["getlate_id"] == "getlate_abc"

        # Verify Getlate was called with correct params.
        mock_getlate.create_linkedin_post.assert_called_once_with(
            text="Check out our latest blog post! #marketing",
            image_url="https://blob.azure.com/images/chart_001.png",
            first_comment="Read more: https://blog.example.com/post-1",
            schedule_time="2026-03-04T09:00:00Z",
        )

        # Post JSON should be updated.
        post = seeded_store.read_json("content_queue/post_001.json")
        assert post["status"] == "published"
        assert post["getlate_post_id"] == "getlate_abc"

        # Second post should still be pending.
        post2 = seeded_store.read_json("content_queue/post_002.json")
        assert post2["status"] == "pending"

    @pytest.mark.asyncio
    @patch("shared.workflows.regular_posting._get_store")
    async def test_empty_queue(self, mock_store_fn, store):
        mock_store_fn.return_value = store
        result = await run_regular_post()
        assert result["posted"] is False
        assert result["reason"] == "empty_queue"

    @pytest.mark.asyncio
    @patch("shared.workflows.regular_posting._get_store")
    async def test_no_pending_posts(self, mock_store_fn, store):
        store.write_json("content_queue/post_001.json", {
            "id": "post_001",
            "text": "Already posted",
            "status": "published",
        })
        mock_store_fn.return_value = store
        result = await run_regular_post()
        assert result["posted"] is False
        assert result["reason"] == "no_pending_posts"

    @pytest.mark.asyncio
    @patch("shared.workflows.regular_posting._get_store")
    @patch("shared.workflows.regular_posting.GetlateClient")
    async def test_handles_getlate_error(self, mock_getlate_cls, mock_store_fn, seeded_store):
        mock_store_fn.return_value = seeded_store

        mock_getlate = MagicMock()
        mock_getlate_cls.return_value = mock_getlate
        mock_getlate.create_linkedin_post.side_effect = Exception("API down")

        result = await run_regular_post()
        assert result["posted"] is False
        assert "API down" in result["error"]
