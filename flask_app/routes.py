"""Flask routes for the marketing automation dashboard (v3)."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from datetime import datetime, timezone

from flask import (
    Flask,
    Response,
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

        total_contacts = len(contacts)
        contacts_with_corporate_email = sum(1 for c in contacts if c.get("corporate_email"))
        contacts_with_personal_email = sum(1 for c in contacts if c.get("personal_email"))
        contacts_in_cadence = sum(1 for c in contacts if c.get("in_email_cadence") == "true")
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
            contacts_with_corporate_email=contacts_with_corporate_email,
            contacts_with_personal_email=contacts_with_personal_email,
            contacts_in_cadence=contacts_in_cadence,
            first_connections=first_connections,
            next_post=next_post,
            recent_logs=recent_logs,
        )

    # ── Polls ────────────────────────────────────────────────────

    @app.route("/polls")
    def list_polls():
        store = _get_store()
        polls = store.read_csv("polls.csv")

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

        sales_nav_url = request.form.get("sales_nav_url", "").strip() or None

        actions = {
            "promote": lambda: run_poll_promote(poll_id),
            "connect": lambda: run_poll_connect(poll_id, sales_nav_url=sales_nav_url),
            "extract": lambda: run_poll_extract(),
            "followup": lambda: run_poll_followup(),
            "enrich": lambda: run_poll_enrich(),
        }

        fn = actions.get(action)
        if not fn:
            flash(f"Unknown action: {action}", "error")
            return redirect(url_for("list_polls"))

        try:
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

        # Filters.
        source = request.args.get("source")
        if source:
            contacts = [c for c in contacts if c.get("source") == source]

        is_1st = request.args.get("is_1st_connection")
        if is_1st == "true":
            contacts = [c for c in contacts if c.get("is_1st_connection") == "true"]

        has_email = request.args.get("has_email")
        if has_email == "true":
            contacts = [c for c in contacts if c.get("corporate_email")]

        in_cadence = request.args.get("in_cadence")
        if in_cadence == "true":
            contacts = [c for c in contacts if c.get("in_email_cadence") == "true"]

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
        for b in sorted(blobs, reverse=True)[:14]:
            rows = store.read_csv(b)
            all_rows.extend(rows)

        if campaign_type:
            all_rows = [r for r in all_rows if r.get("campaign_type") == campaign_type]
        if status_filter:
            all_rows = [r for r in all_rows if r.get("status") == status_filter]

        all_rows.sort(key=lambda r: r.get("timestamp", ""), reverse=True)

        return render_template("campaigns.html", logs=all_rows)

    # ── Enrichment Dashboard ─────────────────────────────────────

    @app.route("/enrichment")
    def enrichment_dashboard():
        store = _get_store()
        contacts = store.read_csv("contacts.csv")

        without_corporate = sum(1 for c in contacts if not c.get("corporate_email"))
        without_personal = sum(1 for c in contacts if not c.get("personal_email"))

        # Get credit status (best-effort, may fail if APIs unreachable).
        credits = {"phantombuster": "?", "hunter": "?", "apollo": 100}
        try:
            from shared.enrichment.waterfall import EmailEnrichmentEngine
            engine = EmailEnrichmentEngine()
            credits = engine.get_credit_status()
        except Exception:
            pass

        # Enrichment logs from campaign_log.
        log_blobs = store.list_blobs("campaign_log/")
        enrichment_logs: list[dict] = []
        for b in sorted(log_blobs, reverse=True)[:30]:
            rows = store.read_csv(b)
            for r in rows:
                if r.get("campaign_type") == "email_enrichment":
                    enrichment_logs.append(r)
        enrichment_logs.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        enrichment_logs = enrichment_logs[:50]

        return render_template(
            "enrichment.html",
            credits=credits,
            without_corporate=without_corporate,
            without_personal=without_personal,
            enrichment_logs=enrichment_logs,
        )

    # ── Klenty Dashboard ─────────────────────────────────────────

    @app.route("/klenty")
    def klenty_dashboard():
        store = _get_store()
        contacts = store.read_csv("contacts.csv")
        contacts_in_cadence = sum(1 for c in contacts if c.get("in_email_cadence") == "true")

        # Fetch cadences from Klenty API (best-effort).
        cadences = []
        try:
            from shared.clients.klenty import KlentyClient
            klenty = KlentyClient()
            cadences = klenty.get_cadences()
        except Exception:
            pass

        # Klenty engagement logs.
        log_blobs = store.list_blobs("campaign_log/")
        engagement_logs: list[dict] = []
        for b in sorted(log_blobs, reverse=True)[:14]:
            rows = store.read_csv(b)
            for r in rows:
                if r.get("campaign_type") in ("cold_email", "klenty_webhook", "poll_enrich"):
                    engagement_logs.append(r)
        engagement_logs.sort(key=lambda r: r.get("timestamp", ""), reverse=True)
        engagement_logs = engagement_logs[:30]

        return render_template(
            "klenty.html",
            cadences=cadences,
            engagement_logs=engagement_logs,
            contacts_in_cadence=contacts_in_cadence,
        )

    # ── Retargeting Audiences ────────────────────────────────────

    @app.route("/retargeting")
    def retargeting_audiences():
        store = _get_store()
        contacts = store.read_csv("contacts.csv")
        personal_email_count = sum(1 for c in contacts if c.get("personal_email"))

        # Check last export date.
        last_export_date = None
        log_blobs = store.list_blobs("campaign_log/")
        for b in sorted(log_blobs, reverse=True)[:30]:
            rows = store.read_csv(b)
            for r in rows:
                if r.get("action") == "audience_exported":
                    last_export_date = r.get("timestamp", "")[:10]
                    break
            if last_export_date:
                break

        return render_template(
            "retargeting.html",
            personal_email_count=personal_email_count,
            last_export_date=last_export_date,
        )

    @app.route("/retargeting/download/<platform>")
    def download_audience(platform: str):
        if platform not in ("meta", "linkedin", "google"):
            flash(f"Unknown platform: {platform}", "error")
            return redirect(url_for("retargeting_audiences"))

        store = _get_store()
        blob_path = f"retargeting/{platform}_audience_latest.csv"
        try:
            text = store._download_text(blob_path)
        except Exception:
            flash(f"No audience file found for {platform}. Generate one first.", "error")
            return redirect(url_for("retargeting_audiences"))

        return Response(
            text,
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment; filename={platform}_audience.csv"},
        )

    # ── Manual Triggers ──────────────────────────────────────────

    @app.route("/trigger/<workflow>", methods=["POST"])
    def manual_trigger(workflow: str):
        from shared.workflows.regular_posting import run_regular_post
        from shared.workflows.cold_email import run_cold_email
        from shared.workflows.enrichment import run_daily_enrichment
        from shared.workflows.retargeting import run_retargeting_sync

        workflows = {
            "regular_post": run_regular_post,
            "cold_email": run_cold_email,
            "enrichment": run_daily_enrichment,
            "retargeting": run_retargeting_sync,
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

        blobs = store.list_blobs("campaign_log/")
        errors: list[dict] = []
        for b in sorted(blobs, reverse=True)[:7]:
            rows = store.read_csv(b)
            for r in rows:
                if r.get("status") == "failed":
                    errors.append(r)
        errors = sorted(errors, key=lambda r: r.get("timestamp", ""), reverse=True)[:5]

        return render_template("status.html", errors=errors)
