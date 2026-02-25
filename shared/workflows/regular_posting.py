"""Regular LinkedIn posting workflow.

Publishes the next pending post from ``content_queue/`` via Getlate API.
Triggered by a timer on Tuesday and Thursday at 09:00 UTC.
"""

from __future__ import annotations

import json

from shared.clients.getlate import GetlateClient
from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


async def run_regular_post() -> dict:
    """Find the next pending post in content_queue/ and publish it via Getlate."""
    store = _get_store()
    getlate = GetlateClient()

    # List content queue blobs and find the first pending one.
    blobs = store.list_blobs("content_queue/")
    if not blobs:
        logger.info("Content queue is empty")
        return {"posted": False, "reason": "empty_queue"}

    # Sort by name (post_001, post_002, …) and find first pending.
    pending_post = None
    pending_blob = None
    for blob_name in sorted(blobs):
        post = store.read_json(blob_name)
        if post.get("status") == "pending":
            pending_post = post
            pending_blob = blob_name
            break

    if not pending_post:
        logger.info("No pending posts in content queue")
        return {"posted": False, "reason": "no_pending_posts"}

    # Publish via Getlate.
    try:
        result = getlate.create_linkedin_post(
            text=pending_post.get("text", ""),
            image_url=pending_post.get("image_url"),
            first_comment=pending_post.get("first_comment"),
            schedule_time=pending_post.get("scheduled_for"),
        )
    except Exception as exc:
        logger.error("Failed to publish post %s: %s", pending_post.get("id"), exc)
        store.log_campaign_action(
            campaign_type="regular_post",
            action="post_published",
            status="failed",
            details=str(exc),
        )
        return {"posted": False, "error": str(exc)}

    # Update post JSON.
    pending_post["status"] = "published"
    pending_post["getlate_post_id"] = result.get("post_id", "")
    store.write_json(pending_blob, pending_post)

    store.log_campaign_action(
        campaign_type="regular_post",
        action="post_published",
        status="success",
        details=json.dumps({"post_id": pending_post.get("id"), "getlate_id": result.get("post_id")}),
    )

    logger.info("Published post %s via Getlate", pending_post.get("id"))
    return {"posted": True, "post_id": pending_post.get("id"), "getlate_id": result.get("post_id")}
