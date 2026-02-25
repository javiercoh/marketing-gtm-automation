"""Cold email nurture workflow.

Adds qualifying contacts to an Apollo email sequence.
Triggered weekly on Monday at 10:00 UTC.
"""

from __future__ import annotations

import json

from shared.clients.apollo import ApolloClient
from shared.storage.blob_csv import BlobCSVStore
from shared.utils.logger import get_logger

logger = get_logger(__name__)


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


async def run_cold_email() -> dict:
    """Find contacts with email, not yet in a sequence, score >= 5, and add them."""
    store = _get_store()
    apollo = ApolloClient()

    contacts = store.read_csv("contacts.csv")

    eligible = [
        c for c in contacts
        if c.get("email")
        and c.get("in_email_sequence") != "true"
        and int(c.get("engagement_score", "0")) >= 5
    ]

    if not eligible:
        logger.info("No eligible contacts for cold email nurture")
        return {"added": 0, "reason": "no_eligible_contacts"}

    # Get available sequences.
    try:
        sequences = apollo.get_sequences()
    except Exception as exc:
        logger.error("Failed to fetch Apollo sequences: %s", exc)
        store.log_campaign_action(
            campaign_type="cold_email",
            action="email_sent",
            status="failed",
            details=f"Sequence fetch failed: {exc}",
        )
        return {"added": 0, "error": str(exc)}

    if not sequences:
        logger.warning("No email sequences configured in Apollo")
        return {"added": 0, "reason": "no_sequences"}

    seq_id = sequences[0]["id"]

    # Collect Apollo contact IDs.  If a contact doesn't have an apollo_id,
    # create them in Apollo first.
    apollo_ids = []
    for c in eligible:
        if c.get("apollo_id"):
            apollo_ids.append(c["apollo_id"])
        else:
            try:
                result = apollo.create_contact({
                    "first_name": c.get("first_name", ""),
                    "last_name": c.get("last_name", ""),
                    "email": c.get("email", ""),
                    "organization_name": c.get("company", ""),
                    "title": c.get("job_title", ""),
                })
                new_id = result.get("contact", {}).get("id", "")
                if new_id:
                    store.upsert_contact({
                        "linkedin_url": c["linkedin_url"],
                        "apollo_id": new_id,
                    })
                    apollo_ids.append(new_id)
            except Exception as exc:
                logger.error("Failed to create Apollo contact for %s: %s", c.get("linkedin_url"), exc)

    if not apollo_ids:
        logger.info("No Apollo contact IDs to add to sequence")
        return {"added": 0}

    # Add to sequence.
    try:
        apollo.add_to_email_sequence(apollo_ids, seq_id)
    except Exception as exc:
        logger.error("Failed to add contacts to sequence: %s", exc)
        store.log_campaign_action(
            campaign_type="cold_email",
            action="email_sent",
            status="failed",
            details=str(exc),
        )
        return {"added": 0, "error": str(exc)}

    # Update contacts.
    for c in eligible:
        if c.get("apollo_id") in apollo_ids or any(
            aid for aid in apollo_ids
        ):
            store.upsert_contact({
                "linkedin_url": c["linkedin_url"],
                "in_email_sequence": "true",
                "email_sequence_id": seq_id,
            })

    store.log_campaign_action(
        campaign_type="cold_email",
        action="email_sent",
        status="success",
        details=json.dumps({"count": len(apollo_ids), "sequence_id": seq_id}),
    )

    logger.info("Added %d contacts to email sequence %s", len(apollo_ids), seq_id)
    return {"added": len(apollo_ids), "sequence_id": seq_id}
