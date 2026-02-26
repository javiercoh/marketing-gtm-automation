"""Daily enrichment workflow.

Runs the corporate email waterfall for contacts missing corporate_email.
Also handles personal email extraction from 1st connections.
"""

from __future__ import annotations

import os

from shared.clients.phantombuster import PhantomBusterClient
from shared.enrichment.waterfall import EmailEnrichmentEngine
from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


async def run_daily_enrichment() -> dict:
    """Enrich contacts without corporate_email using the waterfall engine."""
    store = _get_store()
    engine = EmailEnrichmentEngine()
    daily_budget = int(os.environ.get("DAILY_PB_EMAIL_CREDIT_BUDGET", "30"))

    contacts = store.read_csv("contacts.csv")

    # Filter: no corporate email, engagement >= 5.
    to_enrich = [
        c for c in contacts
        if not c.get("corporate_email")
        and int(c.get("engagement_score", "0")) >= 5
    ]

    if not to_enrich:
        logger.info("No contacts needing corporate email enrichment")
        return {"enriched": 0, "reason": "no_eligible"}

    results = engine.enrich_batch(to_enrich, max_pb_credits=daily_budget)
    enriched_count = 0

    for c in results:
        if c.get("corporate_email"):
            store.upsert_contact({
                "linkedin_url": c["linkedin_url"],
                "corporate_email": c["corporate_email"],
                "email_enrichment_source": c.get("email_enrichment_source", ""),
                "email_enrichment_date": c.get("email_enrichment_date", ""),
            })
            store.log_campaign_action(
                campaign_type="email_enrichment",
                action="enriched_corporate",
                status="success",
                contact_id=c.get("id", ""),
                details=c.get("email_enrichment_source", ""),
            )
            enriched_count += 1

    logger.info("Daily enrichment: %d/%d contacts enriched", enriched_count, len(to_enrich))
    return {"enriched": enriched_count, "total_eligible": len(to_enrich)}


async def run_personal_email_extraction() -> dict:
    """Weekly: extract personal emails from 1st connections via PhantomBuster."""
    store = _get_store()
    pb = PhantomBusterClient()
    engine = EmailEnrichmentEngine(pb_client=pb)
    max_per_day = int(os.environ.get("DAILY_PERSONAL_EMAIL_LIMIT", "40"))

    container_id = engine.extract_personal_emails(max_per_day=max_per_day)
    status = pb.wait_for_completion(container_id)

    if status.get("status") != "finished":
        logger.warning("Personal email extraction did not finish: %s", status.get("status"))
        return {"extracted": 0, "reason": "not_finished"}

    rows = pb.download_results(container_id)
    updated = 0

    for row in rows:
        linkedin_url = row.get("linkedin_url", row.get("profileUrl", ""))
        email = row.get("email", row.get("personal_email", ""))
        if not linkedin_url or not email:
            continue

        store.upsert_contact({
            "linkedin_url": linkedin_url,
            "personal_email": email,
        })
        store.log_campaign_action(
            campaign_type="email_enrichment",
            action="enriched_personal",
            status="success",
            contact_id=linkedin_url,
        )
        updated += 1

    logger.info("Extracted %d personal emails from connections", updated)
    return {"extracted": updated}
