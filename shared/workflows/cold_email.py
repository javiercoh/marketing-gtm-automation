"""Cold email nurture workflow (v3 — Klenty).

Adds qualifying contacts to a Klenty cadence.
Triggered weekly on Monday at 10:00 UTC.
"""

from __future__ import annotations

import json
import os

from shared.clients.klenty import KlentyClient
from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


async def run_cold_email() -> dict:
    """Find contacts with corporate_email, not in a cadence, score >= 5, and push to Klenty."""
    store = _get_store()
    klenty = KlentyClient()
    cadence_name = os.environ.get("KLENTY_COLD_CADENCE_NAME", "cold-intro")
    list_name = "cold-outreach"

    contacts = store.read_csv("contacts.csv")

    eligible = [
        c for c in contacts
        if c.get("corporate_email")
        and c.get("in_email_cadence") != "true"
        and int(c.get("engagement_score", "0")) >= 5
    ]

    if not eligible:
        logger.info("No eligible contacts for cold email nurture")
        return {"added": 0, "reason": "no_eligible_contacts"}

    # Build Klenty prospect payloads.
    prospects = []
    for c in eligible:
        prospects.append({
            "Email": c["corporate_email"],
            "FirstName": c.get("first_name", ""),
            "LastName": c.get("last_name", ""),
            "Company": c.get("company", ""),
            "CompanyDomain": c.get("company_domain", ""),
            "Title": c.get("job_title", ""),
        })

    # Bulk import into Klenty list (auto-starts cadence if list is linked).
    try:
        result = klenty.import_prospects_to_list(prospects, list_name)
    except Exception as exc:
        logger.error("Klenty import failed: %s", exc)
        store.log_campaign_action(
            campaign_type="cold_email",
            action="klenty_import",
            status="failed",
            details=str(exc),
        )
        return {"added": 0, "error": str(exc)}

    added = result.get("imported", 0)

    # Update contacts.csv.
    for c in eligible:
        store.upsert_contact({
            "linkedin_url": c["linkedin_url"],
            "in_email_cadence": "true",
            "klenty_cadence_name": cadence_name,
        })

    store.log_campaign_action(
        campaign_type="cold_email",
        action="klenty_import",
        status="success",
        details=json.dumps({"count": added, "cadence": cadence_name}),
    )

    logger.info("Added %d contacts to Klenty cadence '%s'", added, cadence_name)
    return {"added": added, "cadence": cadence_name}
