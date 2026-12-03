"""One onboarding pass: Shopify registrations -> Entra guests -> catalog site Visitors.

Runs as a Cloud Run job on a schedule. It keeps no state of its own: Shopify tags record the
outcome (``entra-onboarded`` / ``entra-onboarding-failed``) and every step is idempotent, so a
run that dies halfway is simply finished by the next one:

* an existing guest is reused (looked up by email) instead of being invited again,
* adding someone already in the Visitors group changes nothing,
* the customer is tagged as onboarded only after site access is granted.
"""

from __future__ import annotations

import logging
import time

from ..graph import GraphError
from ..registration.directory import Directory, SiteAccess
from .config import OnboardingSettings
from .eligibility import evaluate, normalise_email, search_query
from .models import CustomerResult, Outcome, RunSummary, ShopifyCustomer
from .shopify import CustomerSource, ShopifyError

logger = logging.getLogger("mcp_sharepoint.onboarding")


class PermanentFailure(Exception):
    """Retrying will not help; the customer is tagged as failed for a human to review."""


def _is_permanent(exc: GraphError) -> bool:
    # 400: Entra rejected the address (e.g. invalid or blocked domain). 409: ambiguous match.
    return exc.status in {400, 409}


class OnboardingWorker:
    def __init__(
        self,
        settings: OnboardingSettings,
        source: CustomerSource,
        directory: Directory,
        site_access: SiteAccess,
    ) -> None:
        self.settings = settings
        self.source = source
        self.directory = directory
        self.site_access = site_access

    async def run(self, *, dry_run: bool | None = None) -> RunSummary:
        dry = self.settings.dry_run if dry_run is None else dry_run
        summary = RunSummary(dry_run=dry)
        actions = 0
        started = time.perf_counter()
        query = search_query(self.settings)
        async for customer in self.source.customers(query, limit=self.settings.max_customers_scanned):
            summary.scanned += 1
            decision = evaluate(customer, self.settings)
            if not decision.eligible:
                result = CustomerResult(customer.id, Outcome.SKIPPED, decision.reason)
            elif actions >= self.settings.max_invites_per_run:
                result = CustomerResult(customer.id, Outcome.DEFERRED, "run_limit_reached")
            else:
                actions += 1
                result = await self._onboard(customer, dry)
            summary.results.append(result)
            self._log(result)
        logger.info(
            "Onboarding run finished",
            extra={
                "event": "onboarding_run",
                "dry_run": dry,
                "scanned": summary.scanned,
                "counts": summary.as_dict()["counts"],
                "duration_ms": round((time.perf_counter() - started) * 1000),
            },
        )
        return summary

    async def _onboard(self, customer: ShopifyCustomer, dry: bool) -> CustomerResult:
        email = normalise_email(customer.email)
        assert email is not None  # guaranteed by evaluate()
        site = self.settings.catalog_site_url
        try:
            user = await self.directory.find_user_by_email(email)
            if user is not None and not user.is_guest:
                raise PermanentFailure("matches_internal_user")
            if dry:
                reason = "existing_guest" if user else "new_guest"
                return CustomerResult(customer.id, Outcome.WOULD_ONBOARD, reason, guest_id=user and user.id)
            invited = False
            if user is None:
                redirect = self.settings.redirect_url
                user = await self.directory.invite_guest(email, customer.display_name, redirect)
                invited = True
            await self.site_access.add_visitor(site, user)
            await self.source.add_tags(customer.id, [self.settings.onboarded_tag])
            return CustomerResult(customer.id, Outcome.ONBOARDED, "granted_catalog_read", user.id, invited)
        except PermanentFailure as exc:
            return await self._fail_permanently(customer, str(exc), dry)
        except GraphError as exc:
            if _is_permanent(exc):
                return await self._fail_permanently(customer, f"{exc.code}: {exc.message}", dry)
            return CustomerResult(customer.id, Outcome.FAILED_RETRY, f"{exc.code}: {exc.message}")
        except ShopifyError as exc:
            return CustomerResult(customer.id, Outcome.FAILED_RETRY, f"shopify: {exc}")

    async def _fail_permanently(self, customer: ShopifyCustomer, reason: str, dry: bool) -> CustomerResult:
        if not dry:
            try:
                await self.source.add_tags(customer.id, [self.settings.failed_tag])
            except ShopifyError as exc:
                return CustomerResult(customer.id, Outcome.FAILED_RETRY, f"{reason}; tagging failed: {exc}")
        return CustomerResult(customer.id, Outcome.FAILED_PERMANENT, reason)

    @staticmethod
    def _log(result: CustomerResult) -> None:
        # Shopify customer ids only: no emails or phone numbers in logs.
        level = (
            logging.WARNING
            if result.outcome in {Outcome.FAILED_RETRY, Outcome.FAILED_PERMANENT}
            else (logging.INFO if result.outcome is not Outcome.SKIPPED else logging.DEBUG)
        )
        logger.log(
            level,
            "customer %s: %s (%s)",
            result.customer_id,
            result.outcome.value,
            result.reason,
            extra={
                "event": "onboarding_customer",
                "customer_id": result.customer_id,
                "outcome": result.outcome.value,
                "reason": result.reason,
                "guest_id": result.guest_id,
                "invited": result.invited,
            },
        )
