"""Azure Functions v2 Python entry point (v3).

Defines all timer triggers for scheduled workflows, the Klenty
webhook HTTP trigger, and a catch-all HTTP trigger that forwards
requests to the Flask dashboard via WsgiMiddleware.
"""

import json
import logging

import azure.functions as func
from azure.functions import WsgiMiddleware

from flask_app import create_app
from shared.workflows.poll_campaign import (
    run_poll_extract,
    run_poll_followup,
    run_poll_enrich,
)
from shared.workflows.regular_posting import run_regular_post
from shared.workflows.cold_email import run_cold_email
from shared.workflows.enrichment import run_daily_enrichment, run_personal_email_extraction
from shared.workflows.retargeting import run_retargeting_sync

app = func.FunctionApp()

# ── Flask Dashboard (catch-all HTTP trigger) ─────────────────────

flask = create_app()
wsgi_middleware = WsgiMiddleware(flask)


@app.function_name("flask_dashboard")
@app.route(
    route="{*route}",
    methods=["GET", "POST"],
    auth_level=func.AuthLevel.ANONYMOUS,
)
def flask_dashboard(req: func.HttpRequest) -> func.HttpResponse:
    """Forward all HTTP requests to the Flask WSGI app."""
    return wsgi_middleware.handle(req)


# ── Timer: Poll Voter Extraction Check ───────────────────────────

@app.function_name("poll_extract_check")
@app.timer_trigger(
    schedule="0 0 9 * * *",  # Daily 9 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def poll_extract_check(timer: func.TimerRequest) -> None:
    """Daily: extract voters from polls that are ready."""
    logging.info("Checking for polls ready for voter extraction...")
    await run_poll_extract()


# ── Timer: Poll Follow-up Check ─────────────────────────────────

@app.function_name("poll_followup_check")
@app.timer_trigger(
    schedule="0 0 10 * * *",  # Daily 10 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def poll_followup_check(timer: func.TimerRequest) -> None:
    """Daily: send blog-link follow-ups to extracted voters."""
    logging.info("Checking for polls ready for follow-up...")
    await run_poll_followup()


# ── Timer: Daily Enrichment ──────────────────────────────────────

@app.function_name("enrichment_daily")
@app.timer_trigger(
    schedule="0 0 11 * * *",  # Daily 11 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def enrichment_daily(timer: func.TimerRequest) -> None:
    """Daily: enrich poll voters via waterfall + push to Klenty, then
    run general enrichment for contacts missing corporate email."""
    logging.info("Running daily enrichment...")
    await run_poll_enrich()
    await run_daily_enrichment()


# ── Timer: Regular LinkedIn Post ────────────────────────────────

@app.function_name("regular_post")
@app.timer_trigger(
    schedule="0 0 9 * * 2,4",  # Tuesday + Thursday 9 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def regular_post(timer: func.TimerRequest) -> None:
    """Tue+Thu: publish the next pending post from content_queue via Getlate."""
    logging.info("Running regular LinkedIn post...")
    await run_regular_post()


# ── Timer: Cold Email via Klenty ─────────────────────────────────

@app.function_name("cold_email_klenty")
@app.timer_trigger(
    schedule="0 0 10 * * 1",  # Monday 10 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def cold_email_klenty(timer: func.TimerRequest) -> None:
    """Monday: push qualifying contacts to Klenty cadences."""
    logging.info("Running cold email (Klenty)...")
    await run_cold_email()


# ── Timer: Personal Email Extraction ─────────────────────────────

@app.function_name("personal_email_extraction")
@app.timer_trigger(
    schedule="0 0 2 * * 0",  # Sunday 2 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def personal_email_extraction(timer: func.TimerRequest) -> None:
    """Weekly: extract personal emails from 1st connections."""
    logging.info("Running personal email extraction...")
    await run_personal_email_extraction()


# ── Timer: Retargeting Audience Sync ─────────────────────────────

@app.function_name("retarget_audience_sync")
@app.timer_trigger(
    schedule="0 0 6 * * 1",  # Monday 6 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def retarget_audience_sync(timer: func.TimerRequest) -> None:
    """Weekly: generate retargeting audience CSVs."""
    logging.info("Running retargeting audience sync...")
    await run_retargeting_sync()


# ── HTTP: Klenty Webhook ────────────────────────────────────────

@app.function_name("klenty_webhook")
@app.route(
    route="webhooks/klenty",
    methods=["POST"],
    auth_level=func.AuthLevel.FUNCTION,
)
async def klenty_webhook(req: func.HttpRequest) -> func.HttpResponse:
    """Handle Klenty webhook events (reply, open, click, bounce, etc.).

    Updates engagement scores and contact status in contacts.csv.
    """
    from shared.storage.blob_csv import BlobCSVStore

    try:
        body = req.get_json()
    except ValueError:
        return func.HttpResponse("Invalid JSON", status_code=400)

    event = body.get("event", "")
    email = body.get("email", body.get("Email", ""))
    if not event or not email:
        return func.HttpResponse("Missing event or email", status_code=400)

    store = BlobCSVStore()
    contacts = store.read_csv("contacts.csv")
    contact = next((c for c in contacts if c.get("corporate_email") == email), None)

    if not contact:
        logging.warning("Klenty webhook: unknown email %s", email)
        return func.HttpResponse("Contact not found", status_code=404)

    score = int(contact.get("engagement_score", "0"))
    update: dict = {"linkedin_url": contact["linkedin_url"]}

    if event == "reply":
        update["engagement_score"] = str(score + 20)
    elif event == "cadenceFirstReply":
        update["engagement_score"] = str(score + 30)
    elif event == "open":
        update["engagement_score"] = str(min(score + 2, score + 10))  # cap at 5 opens
    elif event == "click":
        update["engagement_score"] = str(score + 5)
    elif event == "onMailBounce":
        update["corporate_email"] = ""
        update["in_email_cadence"] = "false"
        update["klenty_cadence_name"] = ""
    elif event == "unsubscribe":
        update["in_email_cadence"] = "false"
        update["klenty_cadence_name"] = ""
    elif event == "completeCadence":
        update["klenty_cadence_name"] = "completed"

    store.upsert_contact(update)
    store.log_campaign_action(
        campaign_type="klenty_webhook",
        action=event,
        status="success",
        contact_id=contact.get("id", ""),
        details=json.dumps({"email": email}),
    )

    logging.info("Klenty webhook processed: %s for %s", event, email)
    return func.HttpResponse("OK", status_code=200)
