"""Azure Blob Storage CSV/JSON read-write layer.

Provides BlobCSVStore — the central data-access object used by every
workflow and the Flask dashboard.  All CSV "tables" live as blobs inside
a single Azure Blob container (default: ``marketing-automation``).

Concurrency safety
------------------
Write operations acquire an Azure Blob **lease** (30 s) so that concurrent
Azure Function executions do not clobber each other.  Read-only operations
do not acquire a lease (eventual consistency is acceptable for the MVP).
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Generator

from azure.storage.blob import BlobLeaseClient, BlobServiceClient, ContainerClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# CSV column definitions (authoritative source of truth)
# ---------------------------------------------------------------------------

CONTACTS_HEADERS = [
    "id", "linkedin_url", "linkedin_name", "first_name", "last_name",
    "corporate_email", "personal_email", "company", "company_domain",
    "job_title", "industry", "apollo_id", "klenty_prospect_id",
    "is_1st_connection", "connection_request_sent", "connection_request_date",
    "has_voted_poll", "last_poll_voted", "blog_link_sent",
    "blog_link_sent_date", "in_email_cadence", "klenty_cadence_name",
    "email_enrichment_source", "email_enrichment_date",
    "engagement_score", "source", "created_at", "updated_at",
]

POLLS_HEADERS = [
    "id", "poll_url", "poll_topic", "poll_options", "blog_url",
    "posted_date", "voter_extraction_date", "voter_followup_date",
    "status", "created_at",
]

POLL_VOTERS_HEADERS = [
    "contact_id", "linkedin_url", "linkedin_name", "vote_option",
    "followup_sent", "followup_date",
]

CAMPAIGN_LOG_HEADERS = [
    "timestamp", "campaign_type", "poll_id", "action", "contact_id",
    "status", "details",
]

PHANTOM_RUNS_HEADERS = [
    "id", "phantom_name", "phantom_agent_id", "container_id", "status",
    "result_url", "records_processed", "launched_at", "finished_at",
]


class BlobCSVStore:
    """Read / write CSV and JSON blobs in Azure Blob Storage."""

    def __init__(
        self,
        connection_string: str | None = None,
        container_name: str | None = None,
    ) -> None:
        self._connection_string = connection_string or os.environ.get(
            "AZURE_STORAGE_CONNECTION_STRING", ""
        )
        self._container_name = container_name or os.environ.get(
            "BLOB_CONTAINER_NAME", "marketing-automation"
        )

        self._blob_service: BlobServiceClient = BlobServiceClient.from_connection_string(
            self._connection_string
        )
        self._container: ContainerClient = self._blob_service.get_container_client(
            self._container_name
        )
        self._ensure_container()

    # ------------------------------------------------------------------
    # Container bootstrap
    # ------------------------------------------------------------------

    def _ensure_container(self) -> None:
        """Create the blob container if it does not exist."""
        try:
            self._container.create_container()
            logger.info("Created blob container '%s'", self._container_name)
        except Exception:
            # Container already exists — expected in normal operation.
            pass

    # ------------------------------------------------------------------
    # Low-level blob helpers
    # ------------------------------------------------------------------

    def _download_text(self, blob_path: str) -> str:
        blob = self._container.get_blob_client(blob_path)
        return blob.download_blob().readall().decode("utf-8")

    def _upload_text(self, blob_path: str, text: str) -> None:
        blob = self._container.get_blob_client(blob_path)
        blob.upload_blob(text.encode("utf-8"), overwrite=True)

    # ------------------------------------------------------------------
    # Lease-based write locking
    # ------------------------------------------------------------------

    @contextmanager
    def write_lock(
        self, blob_path: str, timeout: int = 30
    ) -> Generator[None, None, None]:
        """Context manager that acquires an Azure Blob lease before writing.

        Parameters
        ----------
        blob_path:
            Blob to lock (must already exist).
        timeout:
            Lease duration in seconds (max 60 for Azure).  The lease is
            released automatically if the calling code crashes.
        """
        blob = self._container.get_blob_client(blob_path)
        # Ensure the blob exists (create empty if not).
        try:
            blob.get_blob_properties()
        except Exception:
            blob.upload_blob(b"", overwrite=True)

        lease = BlobLeaseClient(blob)
        max_retries = 5
        for attempt in range(max_retries):
            try:
                lease.acquire(lease_duration=timeout)
                break
            except Exception:
                if attempt == max_retries - 1:
                    raise
                wait = 2 ** attempt
                logger.warning(
                    "Lease acquisition failed for '%s', retrying in %ds…",
                    blob_path, wait,
                )
                time.sleep(wait)

        try:
            yield
        finally:
            try:
                lease.release()
            except Exception:
                logger.warning("Could not release lease on '%s'", blob_path)

    # ------------------------------------------------------------------
    # CSV operations
    # ------------------------------------------------------------------

    def read_csv(self, blob_path: str) -> list[dict]:
        """Download a CSV blob and return rows as a list of dicts."""
        try:
            text = self._download_text(blob_path)
        except Exception:
            logger.info("Blob '%s' not found — returning empty list", blob_path)
            return []

        if not text.strip():
            return []

        reader = csv.DictReader(io.StringIO(text))
        return list(reader)

    def write_csv(
        self, blob_path: str, rows: list[dict], headers: list[str] | None = None
    ) -> None:
        """Serialize *rows* to CSV and upload, overwriting the blob."""
        if not rows and not headers:
            self._upload_text(blob_path, "")
            return

        if headers is None:
            headers = list(rows[0].keys()) if rows else []

        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        self._upload_text(blob_path, buf.getvalue())

    def append_csv(self, blob_path: str, rows: list[dict]) -> None:
        """Append *rows* to an existing CSV blob (or create it)."""
        existing = self.read_csv(blob_path)
        if existing:
            headers = list(existing[0].keys())
        elif rows:
            headers = list(rows[0].keys())
        else:
            return

        all_rows = existing + rows
        self.write_csv(blob_path, all_rows, headers=headers)

    # ------------------------------------------------------------------
    # JSON operations
    # ------------------------------------------------------------------

    def read_json(self, blob_path: str) -> dict:
        """Download a JSON blob and deserialize."""
        try:
            text = self._download_text(blob_path)
            return json.loads(text)
        except Exception:
            logger.info("JSON blob '%s' not found — returning empty dict", blob_path)
            return {}

    def write_json(self, blob_path: str, data: dict) -> None:
        """Serialize *data* as JSON and upload."""
        self._upload_text(blob_path, json.dumps(data, indent=2))

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------

    def list_blobs(self, prefix: str) -> list[str]:
        """Return blob names that start with *prefix*."""
        return [b.name for b in self._container.list_blobs(name_starts_with=prefix)]

    # ------------------------------------------------------------------
    # Domain helpers — contacts
    # ------------------------------------------------------------------

    def upsert_contact(self, contact: dict) -> dict:
        """Insert or update a contact in ``contacts.csv`` (keyed on *linkedin_url*)."""
        with self.write_lock("contacts.csv"):
            contacts = self.read_csv("contacts.csv")

            now = datetime.now(timezone.utc).isoformat()
            match_idx = None
            for idx, c in enumerate(contacts):
                if c.get("linkedin_url") == contact.get("linkedin_url"):
                    match_idx = idx
                    break

            if match_idx is not None:
                contacts[match_idx].update(contact)
                contacts[match_idx]["updated_at"] = now
            else:
                contact.setdefault("id", str(uuid.uuid4()))
                contact.setdefault("created_at", now)
                contact.setdefault("updated_at", now)
                contact.setdefault("engagement_score", "0")
                contacts.append(contact)

            self.write_csv("contacts.csv", contacts, headers=CONTACTS_HEADERS)

        return contact

    def upsert_poll(self, poll: dict) -> dict:
        """Insert or update a poll in ``polls.csv`` (keyed on *id*)."""
        with self.write_lock("polls.csv"):
            polls = self.read_csv("polls.csv")

            now = datetime.now(timezone.utc).isoformat()
            match_idx = None
            for idx, p in enumerate(polls):
                if p.get("id") == poll.get("id"):
                    match_idx = idx
                    break

            if match_idx is not None:
                polls[match_idx].update(poll)
            else:
                poll.setdefault("created_at", now)
                poll.setdefault("status", "created")
                polls.append(poll)

            self.write_csv("polls.csv", polls, headers=POLLS_HEADERS)

        return poll

    def get_contacts_by_filter(self, **filters: Any) -> list[dict]:
        """Return contacts matching *all* supplied filter key=value pairs.

        Boolean-ish CSV fields (``"true"``/``"false"``) are compared
        case-insensitively.  Everything else is a straight string match.
        """
        contacts = self.read_csv("contacts.csv")
        results: list[dict] = []
        for c in contacts:
            match = True
            for key, value in filters.items():
                cell = c.get(key, "")
                if isinstance(value, bool):
                    if cell.lower() != str(value).lower():
                        match = False
                        break
                else:
                    if cell != str(value):
                        match = False
                        break
            if match:
                results.append(c)
        return results

    # ------------------------------------------------------------------
    # Domain helpers — campaign log
    # ------------------------------------------------------------------

    def log_campaign_action(
        self,
        campaign_type: str,
        action: str,
        status: str,
        poll_id: str = "",
        contact_id: str = "",
        details: str = "",
    ) -> None:
        """Append a single row to today's campaign log CSV."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        blob_path = f"campaign_log/{today}.csv"

        row = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "campaign_type": campaign_type,
            "poll_id": poll_id,
            "action": action,
            "contact_id": contact_id,
            "status": status,
            "details": details,
        }
        self.append_csv(blob_path, [row])

    # ------------------------------------------------------------------
    # Domain helpers — next poll ID
    # ------------------------------------------------------------------

    def next_poll_id(self) -> str:
        """Return the next sequential poll id (``poll_001``, etc.)."""
        polls = self.read_csv("polls.csv")
        if not polls:
            return "poll_001"
        max_num = 0
        for p in polls:
            pid = p.get("id", "")
            if pid.startswith("poll_"):
                try:
                    num = int(pid.split("_")[1])
                    max_num = max(max_num, num)
                except (IndexError, ValueError):
                    pass
        return f"poll_{max_num + 1:03d}"

    # ------------------------------------------------------------------
    # Domain helpers — retargeting audience export
    # ------------------------------------------------------------------

    def export_retargeting_audience(self, platform: str) -> str:
        """Generate a retargeting audience CSV for *platform* and upload it.

        Parameters
        ----------
        platform:
            One of ``"meta"``, ``"linkedin"``, or ``"google"``.

        Returns
        -------
        The blob path of the generated file.
        """
        contacts = self.read_csv("contacts.csv")
        with_personal = [c for c in contacts if c.get("personal_email")]

        blob_path = f"retargeting/{platform}_audience_latest.csv"
        buf = io.StringIO()

        if platform == "meta":
            writer = csv.DictWriter(buf, fieldnames=["email", "fn", "ln", "ct", "st", "country"])
            writer.writeheader()
            for c in with_personal:
                writer.writerow({
                    "email": c["personal_email"],
                    "fn": c.get("first_name", ""),
                    "ln": c.get("last_name", ""),
                    "ct": "",
                    "st": "",
                    "country": "",
                })
        elif platform == "linkedin":
            writer = csv.DictWriter(buf, fieldnames=["email"])
            writer.writeheader()
            for c in with_personal:
                writer.writerow({"email": c["personal_email"]})
        elif platform == "google":
            writer = csv.DictWriter(buf, fieldnames=["Email", "First Name", "Last Name", "Country"])
            writer.writeheader()
            for c in with_personal:
                writer.writerow({
                    "Email": c["personal_email"],
                    "First Name": c.get("first_name", ""),
                    "Last Name": c.get("last_name", ""),
                    "Country": "",
                })
        else:
            raise ValueError(f"Unknown platform: {platform}")

        self._upload_text(blob_path, buf.getvalue())
        logger.info("Exported %d contacts for %s retargeting", len(with_personal), platform)
        return blob_path
