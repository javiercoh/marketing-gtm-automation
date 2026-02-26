"""Retargeting audience sync workflow.

Generates platform-specific audience CSVs from personal emails
for Meta, LinkedIn, and Google ad platforms.
Weekly trigger — Monday 6 AM UTC (before cold email).
"""

from __future__ import annotations

from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)

_PLATFORMS = ("meta", "linkedin", "google")


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


async def run_retargeting_sync() -> dict:
    """Generate retargeting audience CSVs for all ad platforms."""
    store = _get_store()

    contacts = store.read_csv("contacts.csv")
    personal_count = sum(1 for c in contacts if c.get("personal_email"))

    if personal_count == 0:
        logger.info("No personal emails to export for retargeting")
        return {"exported": 0, "reason": "no_personal_emails"}

    exported: dict[str, str] = {}
    for platform in _PLATFORMS:
        blob_path = store.export_retargeting_audience(platform)
        exported[platform] = blob_path
        store.log_campaign_action(
            campaign_type="retarget_sync",
            action="audience_exported",
            status="success",
            details=f"{platform}: {personal_count} contacts → {blob_path}",
        )

    logger.info(
        "Retargeting sync: exported %d contacts to %d platforms",
        personal_count, len(exported),
    )
    return {"exported": personal_count, "platforms": exported}
