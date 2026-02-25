"""Flask routes for the marketing automation dashboard."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import datetime, timezone

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)

from shared.storage.blob_csv import BlobCSVStore, CONTACTS_HEADERS


def _get_store() -> BlobCSVStore:
    return BlobCSVStore()


def register_routes(app: Flask) -> None:
    """Register all dashboard routes on *app*."""

    # ── Dashboard ────────────────────────────────────────────────

    @app.route("/")
    def dashboard():
        store = _get_store()
        polls = store.read_csv("polls.csv")
        contacts = store.read_csv("contacts.csv")

        # Quick stats.
        total_contacts = len(contacts)
        contacts_with_email = sum(1 for c in contacts if c.get("email"))
        contacts_in_sequence = sum(1 for c in contacts if c.get("in_email_sequence") == "true")
        first_connections = sum(1 for c in contacts if c.get("is_1st_connection") == "true")

        # Next pending post.
        blobs = store.list_blobs("content_queue/")
        next_post = None
        for b in sorted(blobs):
            post = store.read_json(b)
            if post.get("status") == "pending":
                next_post = post
                break

        # Recent log entries.
        log_blobs = store.list_blobs("campaign_log/")
        recent_logs: list[dict] = []
        for lb in sorted(log_blobs, reverse=True)[:3]:
            rows = store.read_csv(lb)
            recent_logs.extend(rows)
        recent_logs = sorted(recent_logs, key=lambda r: r.get("timestamp", ""), reverse=True)[:10]

        return render_template(
            "dashboard.html",
            polls=polls,
            total_contacts=total_contacts,
            contacts_with_email=contacts_with_email,
            contacts_in_sequence=contacts_in_sequence,
            first_connections=first_connections,
            next_post=next_post,
            recent_logs=recent_logs,
        )

    # ── Polls ────────────────────────────────────────────────────

    @app.route("/polls")
    def list_polls():
        store = _get_store()
        polls = store.read_csv("polls.csv")

        # Attach voter count per poll.
        for p in polls:
            voters = store.read_csv(f"poll_voters/{p['id']}_voters.csv")
            p["voters_count"] = len(voters)

        return render_template("polls.html", polls=polls)

    @app.route("/polls/new", methods=["GET", "POST"])
    def create_poll():
        if request.method == "GET":
            return render_template("poll_new.html")

        store = _get_store()
        poll_id = store.next_poll_id()

        options_raw = request.form.get("poll_options", "")
        options = "|".join(line.strip() for line in options_raw.splitlines() if line.strip())

        poll = {
            "id": poll_id,
            "poll_url": request.form.get("poll_url", "").strip(),
            "poll_topic": request.form.get("poll_topic", "").strip(),
            "poll_options": options,
            "blog_url": request.form.get("blog_url", "").strip(),
            "posted_date": request.form.get("posted_date", "").strip(),
            "status": "created",
        }
        store.upsert_poll(poll)

        flash(f"Poll {poll_id} created successfully.", "success")
        return redirect(url_for("list_polls"))

    @app.route("/polls/<poll_id>/action/<action>", methods=["POST"])
    def poll_action(poll_id: str, action: str):
        from shared.workflows.poll_campaign import (
            run_poll_promote,
            run_poll_connect,
            run_poll_extract,
            run_poll_followup,
            run_poll_enrich,
        )

        actions = {
            "promote": lambda: run_poll_promote(poll_id),
            "connect": lambda: run_poll_connect(poll_id),
            "extract": lambda: run_poll_extract(),
            "followup": lambda: run_poll_followup(),
            "enrich": lambda: run_poll_enrich(),
        }

        fn = actions.get(action)
        if not fn:
            flash(f"Unknown action: {action}", "error")
            return redirect(url_for("list_polls"))

        try:
            # Run the async workflow synchronously.
            loop = asyncio.new_event_loop()
            result = loop.run_until_complete(fn())
            loop.close()
            flash(f"Action '{action}' completed: {json.dumps(result)}", "success")
        except Exception as exc:
            flash(f"Action '{action}' failed: {exc}", "error")

        return redirect(url_for("list_polls"))

    # ── Contacts ─────────────────────────────────────────────────

    @app.route("/contacts")
    def list_contacts():
        store = _get_store()
        contacts = store.read_csv("contacts.csv")

        # Simple filters.
        source = request.args.get("source")
        if source:
            contacts = [c for c in contacts if c.get("source") == source]

        is_1st = request.args.get("is_1st_connection")
        if is_1st == "true":
            contacts = [c for c in contacts if c.get("is_1st_connection") == "true"]

        has_email = request.args.get("has_email")
        if has_email == "true":
            contacts = [c for c in contacts if c.get("email")]

        # Pagination.
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 50))
        total = len(contacts)
        start = (page - 1) * per_page
        end = start + per_page
        page_contacts = contacts[start:end]

        return render_template(
            "contacts.html",
            contacts=page_contacts,
            page=page,
            per_page=per_page,
            total=total,
            total_pages=(total + per_page - 1) // per_page,
        )

    @app.route("/contacts/upload", methods=["GET", "POST"])
    def upload_contacts():
        if request.method == "GET":
            return render_template("contacts_upload.html")

        store = _get_store()
        file = request.files.get("file")
        if not file:
            flash("No file uploaded.", "error")
            return redirect(url_for("upload_contacts"))

        text = file.read().decode("utf-8")
        reader = csv.DictReader(io.StringIO(text))
        rows = list(reader)

        new_count = 0
        updated_count = 0
        existing = {c.get("linkedin_url"): c for c in store.read_csv("contacts.csv")}

        for row in rows:
            url = row.get("linkedin_url", "").strip()
            if not url:
                continue
            if url in existing:
                updated_count += 1
            else:
                new_count += 1
            store.upsert_contact(row)

        flash(f"Imported {new_count} new, {updated_count} updated contacts.", "success")
        return redirect(url_for("list_contacts"))

    # ── Content Queue ────────────────────────────────────────────

    @app.route("/content")
    def list_content():
        store = _get_store()
        blobs = store.list_blobs("content_queue/")
        posts = []
        for b in sorted(blobs):
            post = store.read_json(b)
            posts.append(post)
        return render_template("content.html", posts=posts)

    @app.route("/content/new", methods=["GET", "POST"])
    def create_content():
        if request.method == "GET":
            return render_template("content_new.html")

        store = _get_store()

        # Determine next post ID.
        blobs = store.list_blobs("content_queue/")
        next_num = len(blobs) + 1
        post_id = f"post_{next_num:03d}"

        image_url = request.form.get("image_url", "").strip() or None

        post = {
            "id": post_id,
            "text": request.form.get("text", "").strip(),
            "image_url": image_url,
            "first_comment": request.form.get("first_comment", "").strip() or None,
            "scheduled_for": request.form.get("scheduled_for", "").strip(),
            "status": "pending",
            "getlate_post_id": None,
        }

        store.write_json(f"content_queue/{post_id}.json", post)
        flash(f"Post {post_id} queued.", "success")
        return redirect(url_for("list_content"))

    # ── Campaign Log ─────────────────────────────────────────────

    @app.route("/campaigns")
    def campaign_log():
        store = _get_store()
        blobs = store.list_blobs("campaign_log/")

        campaign_type = request.args.get("type")
        status_filter = request.args.get("status")

        all_rows: list[dict] = []
        for b in sorted(blobs, reverse=True)[:14]:  # Last 14 days.
            rows = store.read_csv(b)
            all_rows.extend(rows)

        if campaign_type:
            all_rows = [r for r in all_rows if r.get("campaign_type") == campaign_type]
        if status_filter:
            all_rows = [r for r in all_rows if r.get("status") == status_filter]

        all_rows.sort(key=lambda r: r.get("timestamp", ""), reverse=True)

        return render_template("campaigns.html", logs=all_rows)

    # ── Manual Trigger ───────────────────────────────────────────

    @app.route("/trigger/<workflow>", methods=["POST"])
    def manual_trigger(workflow: str):
        from shared.workflows.regular_posting import run_regular_post
        from shared.workflows.cold_email import run_cold_email
        from shared.workflows.poll_campaign import run_poll_enrich

        workflows = {
            "regular_post": run_regular_post,
            "cold_email": run_cold_email,
            "enrich": run_poll_enrich,
        }

        fn = workflows.get(workflow)
        if not fn:
            flash(f"Unknown workflow: {workflow}", "error")
            return redirect(url_for("dashboard"))

        try:
            loop = asyncio.new_event_loop()
            result = loop.run_until_complete(fn())
            loop.close()
            flash(f"Workflow '{workflow}' completed: {json.dumps(result)}", "success")
        except Exception as exc:
            flash(f"Workflow '{workflow}' failed: {exc}", "error")

        return redirect(url_for("dashboard"))

    # ── Status / Health ──────────────────────────────────────────

    @app.route("/status")
    def system_status():
        store = _get_store()

        # Last 5 errors from campaign logs.
        blobs = store.list_blobs("campaign_log/")
        errors: list[dict] = []
        for b in sorted(blobs, reverse=True)[:7]:
            rows = store.read_csv(b)
            for r in rows:
                if r.get("status") == "failed":
                    errors.append(r)
        errors = sorted(errors, key=lambda r: r.get("timestamp", ""), reverse=True)[:5]

        return render_template("status.html", errors=errors)
