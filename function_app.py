"""Azure Functions v2 Python entry point.

Defines all timer triggers for scheduled workflows and a catch-all
HTTP trigger that forwards requests to the Flask dashboard via
WsgiMiddleware.
"""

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


# ── Timer: Poll Enrich Check ────────────────────────────────────

@app.function_name("poll_enrich_check")
@app.timer_trigger(
    schedule="0 0 11 * * *",  # Daily 11 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def poll_enrich_check(timer: func.TimerRequest) -> None:
    """Daily: enrich poll voters via Apollo and add to email sequences."""
    logging.info("Checking for voters to enrich...")
    await run_poll_enrich()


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


# ── Timer: Cold Email Nurture ───────────────────────────────────

@app.function_name("cold_email_nurture")
@app.timer_trigger(
    schedule="0 0 10 * * 1",  # Monday 10 AM UTC
    arg_name="timer",
    run_on_startup=False,
)
async def cold_email_nurture(timer: func.TimerRequest) -> None:
    """Monday: add qualifying contacts to Apollo email sequences."""
    logging.info("Running cold email nurture...")
    await run_cold_email()
