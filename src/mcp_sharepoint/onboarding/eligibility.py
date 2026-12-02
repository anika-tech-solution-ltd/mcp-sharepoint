"""The onboarding rule: which Shopify customers get an Entra guest account.

Pure functions, no I/O, so the rule is easy to test and to change. A customer qualifies when:

1. they have an email address that Shopify marks as verified,
2. they have a mobile number and it is flagged as verified (tag or metafield, see config),
3. their email is not one of our own (staff) domains, and
4. they are not already onboarded or marked as failed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import OnboardingSettings
from .models import ShopifyCustomer

# Deliberately simple: Entra validates properly. This only rejects values that cannot be an
# address, and characters that would break OData filters or SharePoint login names.
_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_TRUE = {"true", "1", "yes"}


@dataclass(frozen=True)
class Decision:
    eligible: bool
    reason: str  # machine-readable, used in logs and the run summary


def normalise_email(email: str | None) -> str | None:
    if not email:
        return None
    email = email.strip().lower()
    return email if _EMAIL.match(email) else None


def phone_verified(customer: ShopifyCustomer, settings: OnboardingSettings) -> bool:
    if settings.phone_verified_metafield:
        return (customer.phone_flag or "").strip().lower() in _TRUE
    return customer.has_tag(settings.phone_verified_tag)


def evaluate(customer: ShopifyCustomer, settings: OnboardingSettings) -> Decision:
    if customer.has_tag(settings.onboarded_tag):
        return Decision(False, "already_onboarded")
    if customer.has_tag(settings.failed_tag):
        return Decision(False, "previously_failed")
    if not customer.email:
        return Decision(False, "no_email")
    email = normalise_email(customer.email)
    if email is None:
        return Decision(False, "invalid_email")
    if not customer.email_verified:
        return Decision(False, "email_not_verified")
    if not customer.phone:
        return Decision(False, "no_phone")
    if not phone_verified(customer, settings):
        return Decision(False, "phone_not_verified")
    domain = email.rsplit("@", 1)[1]
    if any(domain == d or domain.endswith("." + d) for d in settings.internal_email_domains):
        return Decision(False, "internal_domain")
    return Decision(True, "eligible")


def search_query(settings: OnboardingSettings) -> str:
    """Shopify customer search that pre-filters candidates server-side.

    Only filters Shopify can apply; :func:`evaluate` is still the source of truth.
    """
    terms = [f"tag_not:'{settings.onboarded_tag}'", f"tag_not:'{settings.failed_tag}'", "phone:*"]
    if not settings.phone_verified_metafield:
        terms.append(f"tag:'{settings.phone_verified_tag}'")
    return " AND ".join(terms)
