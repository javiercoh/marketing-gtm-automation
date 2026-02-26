"""Email Enrichment Waterfall Engine.

Tries multiple sources in sequence to find corporate emails:
    1. PhantomBuster Email Finder  (500 credits/mo, ~50% hit)
    2. Hunter.io Email Finder      (25 lookups/mo free, ~60% hit)
    3. Apollo Enrichment           (100 LIFETIME credits — LAST RESORT)

Personal email extraction is a separate flow using PhantomBuster
"Connections to Emails" phantom (retargeting only — never cold emailed).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from shared.clients.apollo import ApolloClient
from shared.clients.hunter import HunterClient
from shared.clients.phantombuster import PhantomBusterClient
from shared.utils.logger import get_logger

logger = get_logger(__name__)

# Apollo enrichment is last-resort: only for contacts with engagement >= this.
_APOLLO_MIN_ENGAGEMENT = 20


class EnrichmentError(Exception):
    """Error raised by the enrichment engine."""


class EmailEnrichmentEngine:
    """Waterfall enrichment engine for corporate and personal emails."""

    def __init__(
        self,
        pb_client: PhantomBusterClient | None = None,
        hunter_client: HunterClient | None = None,
        apollo_client: ApolloClient | None = None,
    ) -> None:
        self._pb = pb_client or PhantomBusterClient()
        self._hunter = hunter_client or HunterClient()
        self._apollo = apollo_client or ApolloClient()

    # ------------------------------------------------------------------
    # Corporate email — single contact
    # ------------------------------------------------------------------

    def enrich_corporate_email(self, contact: dict) -> dict:
        """Run the waterfall for a single contact.

        Mutates and returns *contact* with ``corporate_email``,
        ``email_enrichment_source``, and ``email_enrichment_date`` set
        when an email is found.

        Waterfall order:
        1. PhantomBuster Email Finder
        2. Hunter.io (needs ``company_domain``)
        3. Apollo enrichment (engagement_score >= 20, LAST RESORT)
        """
        if contact.get("corporate_email"):
            logger.info("Contact already has corporate_email — skipping.")
            return contact

        # Step 1: PhantomBuster Email Finder
        email = self._try_phantombuster(contact)
        if email:
            return self._apply_email(contact, email, "phantombuster")

        # Step 2: Hunter.io
        email = self._try_hunter(contact)
        if email:
            return self._apply_email(contact, email, "hunter")

        # Step 3: Apollo (LAST RESORT — engagement gate)
        score = int(contact.get("engagement_score") or 0)
        if score >= _APOLLO_MIN_ENGAGEMENT:
            email = self._try_apollo(contact)
            if email:
                return self._apply_email(contact, email, "apollo")

        logger.info(
            "Waterfall exhausted for %s — no corporate email found.",
            contact.get("linkedin_url", "unknown"),
        )
        return contact

    # ------------------------------------------------------------------
    # Corporate email — batch
    # ------------------------------------------------------------------

    def enrich_batch(
        self,
        contacts: list[dict],
        max_pb_credits: int = 50,
    ) -> list[dict]:
        """Batch-enrich contacts, prioritised by engagement_score (highest first).

        Stops consuming PhantomBuster credits after *max_pb_credits* are used
        but continues with Hunter/Apollo if applicable.
        """
        # Sort highest engagement first.
        sorted_contacts = sorted(
            contacts,
            key=lambda c: int(c.get("engagement_score") or 0),
            reverse=True,
        )

        pb_credits_used = 0
        results: list[dict] = []

        for contact in sorted_contacts:
            if contact.get("corporate_email"):
                results.append(contact)
                continue

            # Step 1: PB (respect budget)
            email = None
            if pb_credits_used < max_pb_credits:
                email = self._try_phantombuster(contact)
                pb_credits_used += 1  # credit consumed regardless of hit
                if email:
                    self._apply_email(contact, email, "phantombuster")
                    results.append(contact)
                    continue

            # Step 2: Hunter.io (no budget cap here — free 25/mo)
            if not email:
                email = self._try_hunter(contact)
                if email:
                    self._apply_email(contact, email, "hunter")
                    results.append(contact)
                    continue

            # Step 3: Apollo (engagement gate)
            score = int(contact.get("engagement_score") or 0)
            if score >= _APOLLO_MIN_ENGAGEMENT:
                email = self._try_apollo(contact)
                if email:
                    self._apply_email(contact, email, "apollo")

            results.append(contact)

        enriched = sum(1 for c in results if c.get("corporate_email"))
        logger.info(
            "Batch enrichment done: %d/%d enriched, PB credits used: %d",
            enriched, len(results), pb_credits_used,
        )
        return results

    # ------------------------------------------------------------------
    # Personal email extraction (separate flow — retargeting only)
    # ------------------------------------------------------------------

    def extract_personal_emails(self, max_per_day: int = 40) -> str:
        """Launch PhantomBuster Connections-to-Emails phantom.

        Returns the container_id so the caller can wait + download.
        """
        container_id = self._pb.launch_connections_to_emails(
            max_per_day=max_per_day
        )
        logger.info(
            "Launched personal-email extraction → container %s", container_id
        )
        return container_id

    # ------------------------------------------------------------------
    # Credit status
    # ------------------------------------------------------------------

    def get_credit_status(self) -> dict:
        """Return remaining credits per source."""
        pb_credits = self._pb.get_remaining_email_credits()
        hunter_info = self._hunter.get_account_info()
        hunter_searches = (
            hunter_info.get("requests", {}).get("searches", {})
        )
        hunter_remaining = hunter_searches.get("available", 0) - hunter_searches.get("used", 0)

        return {
            "phantombuster": pb_credits,
            "hunter": max(hunter_remaining, 0),
            "apollo": 100,  # lifetime cap — no API to check remaining
        }

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_email(contact: dict, email: str, source: str) -> dict:
        contact["corporate_email"] = email
        contact["email_enrichment_source"] = source
        contact["email_enrichment_date"] = (
            datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        logger.info(
            "Enriched %s via %s → %s",
            contact.get("linkedin_url", "?"), source, email,
        )
        return contact

    def _try_phantombuster(self, contact: dict) -> str | None:
        """Launch PB Email Finder for a single contact and return email or None."""
        first = contact.get("first_name", "")
        last = contact.get("last_name", "")
        domain = contact.get("company_domain", "")
        if not (first and last and domain):
            logger.debug("PB skip — missing name/domain for %s", contact.get("linkedin_url"))
            return None

        try:
            container_id = self._pb.launch_email_finder([
                {"firstName": first, "lastName": last, "companyDomain": domain}
            ])
            status = self._pb.wait_for_completion(container_id, timeout=120)
            if status.get("status") != "finished":
                return None
            rows = self._pb.download_results(container_id)
            if rows and rows[0].get("email"):
                return rows[0]["email"]
        except Exception:
            logger.exception("PhantomBuster email finder error")
        return None

    def _try_hunter(self, contact: dict) -> str | None:
        """Try Hunter.io email finder.  Needs company_domain."""
        first = contact.get("first_name", "")
        last = contact.get("last_name", "")
        domain = contact.get("company_domain", "")
        if not (first and last and domain):
            return None

        try:
            result = self._hunter.find_email(first, last, domain)
            email = result.get("email")
            score = result.get("score", 0)
            if email and score >= 70:
                return email
        except Exception:
            logger.exception("Hunter email finder error")
        return None

    def _try_apollo(self, contact: dict) -> str | None:
        """Try Apollo enrichment.  Uses 1 of 100 LIFETIME credits."""
        linkedin_url = contact.get("linkedin_url", "")
        if not linkedin_url:
            return None

        try:
            person = self._apollo.enrich_person(linkedin_url=linkedin_url)
            return person.get("email") or None
        except Exception:
            logger.exception("Apollo enrichment error")
        return None
