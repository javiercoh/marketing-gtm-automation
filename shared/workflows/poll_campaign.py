"""Poll campaign workflow — Phases 2-6.

Phase 1 (register poll) is handled by the Flask UI.

v3 changes:
  - Phase 3 supports Sales Navigator search URL
  - Phase 6 uses waterfall enrichment + Klenty (replaces Apollo sequences)
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

from shared.clients.apollo import ApolloClient
from shared.clients.klenty import KlentyClient
from shared.clients.phantombuster import PhantomBusterClient
from shared.enrichment.waterfall import EmailEnrichmentEngine
from shared.storage.blob_csv import BlobCSVStore, POLL_VOTERS_HEADERS
from shared.utils.csv_handler import rows_to_csv_text
from shared.utils.logger import get_logger
from shared.utils.rate_limiter import LinkedInRateLimiter
from shared.utils.template_engine import MessageTemplateEngine

logger = get_logger(__name__)


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


def _get_config(store: BlobCSVStore) -> dict:
    config = store.read_json("config.json")
    # Merge env vars into config (env vars take precedence).
    config.setdefault("daily_connection_limit", 20)
    config.setdefault("daily_message_limit", 50)
    config.setdefault("poll_voter_extraction_delay_days", 5)
    config.setdefault("blog_followup_delay_hours", 24)
    return config


# ======================================================================
# PHASE 2 — Promote poll to 1st connections
# ======================================================================

async def run_poll_promote(poll_id: str) -> dict:
    """Send poll-promote messages to 1st-degree connections."""
    store = _get_store()
    config = _get_config(store)
    limiter = LinkedInRateLimiter(store)
    tmpl = MessageTemplateEngine()

    polls = store.read_csv("polls.csv")
    poll = next((p for p in polls if p["id"] == poll_id), None)
    if not poll:
        raise ValueError(f"Poll {poll_id} not found")
    if poll["status"] != "created":
        logger.info("Poll %s status is '%s', skipping promote", poll_id, poll["status"])
        return {"skipped": True, "reason": f"status={poll['status']}"}

    # Get 1st connections that haven't been messaged recently.
    contacts = store.get_contacts_by_filter(is_1st_connection=True)

    # Exclude contacts promoted in last 14 days (check campaign log).
    now = datetime.now(timezone.utc)
    recently_promoted: set[str] = set()
    for i in range(14):
        day = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        log_rows = store.read_csv(f"campaign_log/{day}.csv")
        for r in log_rows:
            if r.get("campaign_type") == "poll_promote" and r.get("status") == "success":
                recently_promoted.add(r.get("contact_id", ""))

    eligible = [c for c in contacts if c.get("id") not in recently_promoted]

    # Respect rate limit.
    remaining = limiter.get_remaining_today("message_sent")
    batch = eligible[:remaining]

    if not batch:
        logger.info("No eligible contacts for poll promotion")
        return {"sent": 0}

    # Render messages and build PB CSV.
    pb_rows = []
    for c in batch:
        msg = tmpl.render("poll_promote.txt", {
            "first_name": c.get("first_name", ""),
            "poll_topic": poll.get("poll_topic", ""),
            "poll_url": poll.get("poll_url", ""),
        })
        pb_rows.append({"profileUrl": c.get("linkedin_url", ""), "message": msg})

    # Launch PhantomBuster Message Sender.
    pb = PhantomBusterClient()
    agent_id = os.environ.get("PB_MESSAGE_SENDER_AGENT_ID", config.get("pb_message_sender_agent_id", ""))
    container_id = pb.launch_phantom(agent_id, arguments={"spreadsheetUrl": rows_to_csv_text(pb_rows)})

    result = pb.wait_for_completion(container_id)
    sent_rows = pb.download_results(container_id)

    # Log results.
    for idx, sr in enumerate(sent_rows):
        contact_id = batch[idx]["id"] if idx < len(batch) else ""
        status = "success" if sr.get("error", "") == "" else "failed"
        store.log_campaign_action(
            campaign_type="poll_promote",
            action="message_sent",
            status=status,
            poll_id=poll_id,
            contact_id=contact_id,
            details=json.dumps({"phantom_result": sr.get("error", "")}),
        )
        # Bump engagement score.
        if status == "success" and idx < len(batch):
            c = batch[idx]
            new_score = int(c.get("engagement_score", "0")) + 5
            store.upsert_contact({"linkedin_url": c["linkedin_url"], "engagement_score": str(new_score)})

    # Update poll status.
    store.upsert_poll({"id": poll_id, "status": "promoted"})

    logger.info("Poll %s promoted to %d contacts", poll_id, len(sent_rows))
    return {"sent": len(sent_rows), "container_id": container_id}


# ======================================================================
# PHASE 3 — Connect with new prospects
# ======================================================================

async def run_poll_connect(poll_id: str, sales_nav_url: str | None = None) -> dict:
    """Send connection requests to new ICP prospects about the poll.

    If *sales_nav_url* is provided, prospects are sourced from LinkedIn
    Sales Navigator via PhantomBuster.  Otherwise, Apollo free search is used.
    """
    store = _get_store()
    config = _get_config(store)
    limiter = LinkedInRateLimiter(store)
    tmpl = MessageTemplateEngine()
    pb = PhantomBusterClient()

    polls = store.read_csv("polls.csv")
    poll = next((p for p in polls if p["id"] == poll_id), None)
    if not poll:
        raise ValueError(f"Poll {poll_id} not found")

    # ------------------------------------------------------------------
    # Source prospects: Sales Nav (preferred) or Apollo free search
    # ------------------------------------------------------------------
    if sales_nav_url:
        container_id = pb.launch_sales_nav_export(sales_nav_url, max_results=100)
        pb.wait_for_completion(container_id)
        prospects = pb.download_results(container_id)
        prospect_source = "sales_navigator"
    else:
        apollo = ApolloClient()
        filters = {}
        if config.get("icp_job_titles"):
            filters["person_titles"] = config["icp_job_titles"]
        if config.get("icp_industries"):
            filters["q_keywords"] = " ".join(config["icp_industries"])
        prospects = apollo.search_people(filters=filters, per_page=50)
        prospect_source = "apollo"

    # Filter out already-known contacts.
    existing_urls = {c.get("linkedin_url") for c in store.read_csv("contacts.csv")}
    new_prospects = [
        p for p in prospects
        if p.get("linkedin_url") and p["linkedin_url"] not in existing_urls
    ]

    # Add new prospects to contacts.csv.
    for p in new_prospects:
        store.upsert_contact({
            "linkedin_url": p.get("linkedin_url", ""),
            "linkedin_name": p.get("name", ""),
            "first_name": p.get("first_name", ""),
            "last_name": p.get("last_name", ""),
            "company": p.get("organization", {}).get("name", "") if isinstance(p.get("organization"), dict) else p.get("company", ""),
            "company_domain": p.get("company_domain", ""),
            "job_title": p.get("title", ""),
            "source": prospect_source,
            "is_1st_connection": "false",
        })

    # Respect daily limit: max 20 connection requests.
    remaining = limiter.get_remaining_today("connection_request")
    limit = min(remaining, int(config.get("daily_connection_limit", 20)))
    batch = new_prospects[:limit]

    if not batch:
        logger.info("No new prospects to connect with")
        return {"connected": 0}

    # Render connection messages (MAX 300 chars).
    pb_rows = []
    for p in batch:
        msg = tmpl.render("poll_connect.txt", {
            "first_name": p.get("first_name", ""),
            "poll_topic": poll.get("poll_topic", ""),
            "industry": p.get("industry", ""),
        })
        msg = tmpl.truncate_safe(msg, 300)
        pb_rows.append({"profileUrl": p.get("linkedin_url", ""), "message": msg})

    # Launch PhantomBuster Auto Connect WITH email discovery enabled.
    agent_id = os.environ.get("PB_AUTO_CONNECT_AGENT_ID", config.get("pb_auto_connect_agent_id", ""))
    container_id = pb.launch_phantom(agent_id, arguments={"spreadsheetUrl": rows_to_csv_text(pb_rows)})

    result = pb.wait_for_completion(container_id)
    sent_rows = pb.download_results(container_id)

    # Log and update contacts (including corporate email if discovered).
    now_iso = datetime.now(timezone.utc).isoformat()
    for idx, sr in enumerate(sent_rows):
        if idx < len(batch):
            li_url = batch[idx].get("linkedin_url", "")
            update = {
                "linkedin_url": li_url,
                "connection_request_sent": "true",
                "connection_request_date": now_iso,
            }
            # PhantomBuster may return an email when email discovery is enabled.
            if sr.get("email"):
                update["corporate_email"] = sr["email"]
                update["email_enrichment_source"] = "phantombuster"
                update["email_enrichment_date"] = now_iso

            store.upsert_contact(update)
            store.log_campaign_action(
                campaign_type="poll_connect",
                action="connection_request",
                status="success",
                poll_id=poll_id,
                contact_id=li_url,
            )

    logger.info("Sent %d connection requests for poll %s", len(sent_rows), poll_id)
    return {"connected": len(sent_rows), "container_id": container_id}


# ======================================================================
# PHASE 4 — Extract poll voters (timer-triggered)
# ======================================================================

async def run_poll_extract() -> dict:
    """Find polls ready for voter extraction and extract voters."""
    store = _get_store()
    config = _get_config(store)

    polls = store.read_csv("polls.csv")
    delay_days = int(config.get("poll_voter_extraction_delay_days", 5))
    now = datetime.now(timezone.utc)
    results = []

    for poll in polls:
        if poll.get("status") != "promoted":
            continue

        posted = poll.get("posted_date", "")
        if not posted:
            continue

        try:
            posted_dt = datetime.fromisoformat(posted.replace("Z", "+00:00"))
        except ValueError:
            # Try date-only format.
            posted_dt = datetime.strptime(posted, "%Y-%m-%d").replace(tzinfo=timezone.utc)

        # Ensure timezone-aware for comparison.
        if posted_dt.tzinfo is None:
            posted_dt = posted_dt.replace(tzinfo=timezone.utc)

        if now - posted_dt < timedelta(days=delay_days):
            continue

        logger.info("Extracting voters for poll %s", poll["id"])
        result = await _extract_voters_for_poll(store, poll)
        results.append(result)

    return {"polls_processed": len(results), "details": results}


async def _extract_voters_for_poll(store: BlobCSVStore, poll: dict) -> dict:
    """Extract voters for a single poll via PhantomBuster."""
    poll_id = poll["id"]

    pb = PhantomBusterClient()
    agent_id = os.environ.get("PB_POLL_VOTER_AGENT_ID", "")
    container_id = pb.launch_phantom(agent_id, arguments={"url": poll["poll_url"]})

    result = pb.wait_for_completion(container_id)
    voters = pb.download_results(container_id)

    voter_rows = []
    for v in voters:
        linkedin_url = v.get("linkedin_url", v.get("profileUrl", ""))
        name = v.get("name", v.get("linkedin_name", ""))

        # Upsert into contacts.
        contact = store.upsert_contact({
            "linkedin_url": linkedin_url,
            "linkedin_name": name,
            "first_name": name.split(" ")[0] if name else "",
            "has_voted_poll": "true",
            "last_poll_voted": poll_id,
            "source": "linkedin_poll",
        })

        # Bump engagement score.
        new_score = int(contact.get("engagement_score", "0")) + 10
        store.upsert_contact({"linkedin_url": linkedin_url, "engagement_score": str(new_score)})

        voter_rows.append({
            "contact_id": contact.get("id", ""),
            "linkedin_url": linkedin_url,
            "linkedin_name": name,
            "vote_option": v.get("vote_option", v.get("answer", "")),
            "followup_sent": "false",
            "followup_date": "",
        })

        store.log_campaign_action(
            campaign_type="poll_extract",
            action="voter_extracted",
            status="success",
            poll_id=poll_id,
            contact_id=contact.get("id", ""),
        )

    # Write voters CSV.
    blob_path = f"poll_voters/{poll_id}_voters.csv"
    store.write_csv(blob_path, voter_rows, headers=POLL_VOTERS_HEADERS)

    # Update poll status.
    store.upsert_poll({
        "id": poll_id,
        "status": "voters_extracted",
        "voter_extraction_date": datetime.now(timezone.utc).isoformat(),
    })

    logger.info("Extracted %d voters for poll %s", len(voter_rows), poll_id)
    return {"poll_id": poll_id, "voters": len(voter_rows)}


# ======================================================================
# PHASE 5 — Follow up voters with blog links (timer-triggered)
# ======================================================================

async def run_poll_followup() -> dict:
    """Find polls ready for voter follow-up and send blog links."""
    store = _get_store()
    config = _get_config(store)

    polls = store.read_csv("polls.csv")
    delay_hours = int(config.get("blog_followup_delay_hours", 24))
    now = datetime.now(timezone.utc)
    results = []

    for poll in polls:
        if poll.get("status") != "voters_extracted":
            continue

        extracted = poll.get("voter_extraction_date", "")
        if not extracted:
            continue

        try:
            extracted_dt = datetime.fromisoformat(extracted.replace("Z", "+00:00"))
        except ValueError:
            continue

        if now - extracted_dt < timedelta(hours=delay_hours):
            continue

        logger.info("Following up voters for poll %s", poll["id"])
        result = await _followup_voters_for_poll(store, config, poll)
        results.append(result)

    return {"polls_processed": len(results), "details": results}


async def _followup_voters_for_poll(store: BlobCSVStore, config: dict, poll: dict) -> dict:
    """Send blog-link follow-up messages to poll voters."""
    poll_id = poll["id"]
    tmpl = MessageTemplateEngine()
    limiter = LinkedInRateLimiter(store)

    voters = store.read_csv(f"poll_voters/{poll_id}_voters.csv")
    pending = [v for v in voters if v.get("followup_sent") != "true"]

    if not pending:
        logger.info("All voters already followed up for %s", poll_id)
        return {"poll_id": poll_id, "sent": 0}

    # Join with contacts to determine 1st-connection status.
    contacts_map: dict[str, dict] = {}
    for c in store.read_csv("contacts.csv"):
        contacts_map[c.get("linkedin_url", "")] = c

    msg_batch = []  # 1st connections → message
    connect_batch = []  # Non-connections → connection request with blog link

    remaining_msgs = limiter.get_remaining_today("message_sent")
    remaining_conns = limiter.get_remaining_today("connection_request")

    for v in pending:
        url = v.get("linkedin_url", "")
        contact = contacts_map.get(url, {})
        msg = tmpl.render("poll_followup.txt", {
            "first_name": contact.get("first_name", v.get("linkedin_name", "").split(" ")[0]),
            "poll_topic": poll.get("poll_topic", ""),
            "blog_url": poll.get("blog_url", ""),
        })

        if contact.get("is_1st_connection") == "true":
            if len(msg_batch) < remaining_msgs:
                msg_batch.append({"profileUrl": url, "message": msg, "_voter": v})
        else:
            if len(connect_batch) < remaining_conns:
                short_msg = tmpl.truncate_safe(msg, 300)
                connect_batch.append({"profileUrl": url, "message": short_msg, "_voter": v})

    pb = PhantomBusterClient()
    sent_count = 0

    # Send messages to 1st connections.
    if msg_batch:
        pb_rows = [{"profileUrl": r["profileUrl"], "message": r["message"]} for r in msg_batch]
        agent_id = os.environ.get("PB_MESSAGE_SENDER_AGENT_ID", config.get("pb_message_sender_agent_id", ""))
        cid = pb.launch_phantom(agent_id, arguments={"spreadsheetUrl": rows_to_csv_text(pb_rows)})
        pb.wait_for_completion(cid)
        sent_count += len(msg_batch)

    # Send connection requests to non-connections.
    if connect_batch:
        pb_rows = [{"profileUrl": r["profileUrl"], "message": r["message"]} for r in connect_batch]
        agent_id = os.environ.get("PB_AUTO_CONNECT_AGENT_ID", config.get("pb_auto_connect_agent_id", ""))
        cid = pb.launch_phantom(agent_id, arguments={"spreadsheetUrl": rows_to_csv_text(pb_rows)})
        pb.wait_for_completion(cid)
        sent_count += len(connect_batch)

    # Update voter records.
    now_iso = datetime.now(timezone.utc).isoformat()
    all_sent = msg_batch + connect_batch
    for item in all_sent:
        v = item["_voter"]
        v["followup_sent"] = "true"
        v["followup_date"] = now_iso

        store.upsert_contact({
            "linkedin_url": v["linkedin_url"],
            "blog_link_sent": "true",
            "blog_link_sent_date": now_iso,
        })
        store.log_campaign_action(
            campaign_type="poll_followup",
            action="message_sent",
            status="success",
            poll_id=poll_id,
            contact_id=v.get("contact_id", ""),
        )

    # Rewrite voters CSV.
    store.write_csv(f"poll_voters/{poll_id}_voters.csv", voters, headers=POLL_VOTERS_HEADERS)

    # Update poll status.
    store.upsert_poll({
        "id": poll_id,
        "status": "followup_sent",
        "voter_followup_date": now_iso,
    })

    logger.info("Followed up %d voters for poll %s", sent_count, poll_id)
    return {"poll_id": poll_id, "sent": sent_count}


# ======================================================================
# PHASE 6 — Enrich voters & add to email nurture (timer-triggered)
# ======================================================================

async def run_poll_enrich() -> dict:
    """Enrich poll voters via waterfall and add to Klenty cadences."""
    store = _get_store()

    polls = store.read_csv("polls.csv")
    results = []

    for poll in polls:
        if poll.get("status") != "followup_sent":
            continue

        logger.info("Enriching voters for poll %s", poll["id"])
        result = await _enrich_voters_for_poll(store, poll)
        results.append(result)

    return {"polls_processed": len(results), "details": results}


async def _enrich_voters_for_poll(store: BlobCSVStore, poll: dict) -> dict:
    """Enrich poll voters via waterfall, then push to Klenty."""
    poll_id = poll["id"]
    engine = EmailEnrichmentEngine()
    klenty = KlentyClient()
    cadence_name = os.environ.get("KLENTY_NURTURE_CADENCE_NAME", "poll-voter-nurture")
    daily_budget = int(os.environ.get("DAILY_PB_EMAIL_CREDIT_BUDGET", "30"))

    voters = store.read_csv(f"poll_voters/{poll_id}_voters.csv")
    contacts_map: dict[str, dict] = {}
    for c in store.read_csv("contacts.csv"):
        contacts_map[c.get("linkedin_url", "")] = c

    # Filter: no corporate email yet, engagement >= 10.
    to_enrich = []
    for v in voters:
        contact = contacts_map.get(v.get("linkedin_url", ""), {})
        if not contact.get("corporate_email") and int(contact.get("engagement_score", "0")) >= 10:
            to_enrich.append(contact)

    # Batch waterfall enrichment (respects PB credit budget).
    enriched = engine.enrich_batch(to_enrich, max_pb_credits=daily_budget)
    enriched_count = sum(1 for c in enriched if c.get("corporate_email"))

    # Persist enrichment results.
    for c in enriched:
        if c.get("corporate_email"):
            store.upsert_contact({
                "linkedin_url": c["linkedin_url"],
                "corporate_email": c["corporate_email"],
                "email_enrichment_source": c.get("email_enrichment_source", ""),
                "email_enrichment_date": c.get("email_enrichment_date", ""),
            })
            store.log_campaign_action(
                campaign_type="poll_enrich",
                action="enriched_corporate",
                status="success",
                poll_id=poll_id,
                contact_id=c.get("id", ""),
                details=c.get("email_enrichment_source", ""),
            )

    # Push contacts with corporate_email to Klenty cadence.
    klenty_added = 0
    for c in enriched:
        email = c.get("corporate_email", "")
        if not email or c.get("in_email_cadence") == "true":
            continue
        try:
            result = klenty.create_prospect({
                "Email": email,
                "FirstName": c.get("first_name", ""),
                "LastName": c.get("last_name", ""),
                "Company": c.get("company", ""),
                "Title": c.get("job_title", ""),
                "CustomFields": {
                    "source": "linkedin_poll",
                    "poll_topic": poll.get("poll_topic", ""),
                    "engagement_score": c.get("engagement_score", "0"),
                },
            })
            prospect_id = result.get("_id", "")
            klenty.start_cadence(email, cadence_name)

            store.upsert_contact({
                "linkedin_url": c["linkedin_url"],
                "in_email_cadence": "true",
                "klenty_prospect_id": prospect_id,
                "klenty_cadence_name": cadence_name,
            })
            klenty_added += 1
            store.log_campaign_action(
                campaign_type="poll_enrich",
                action="klenty_cadence_started",
                status="success",
                poll_id=poll_id,
                contact_id=c.get("id", ""),
                details=cadence_name,
            )
        except Exception as exc:
            logger.error("Klenty add failed for %s: %s", email, exc)

    # Update poll status.
    store.upsert_poll({"id": poll_id, "status": "completed"})

    logger.info(
        "Poll %s: enriched %d voters, added %d to Klenty",
        poll_id, enriched_count, klenty_added,
    )
    return {"poll_id": poll_id, "enriched": enriched_count, "klenty_added": klenty_added}
