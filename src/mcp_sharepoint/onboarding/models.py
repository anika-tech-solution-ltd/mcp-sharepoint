"""Data shapes shared by the onboarding worker's components."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


@dataclass(frozen=True)
class ShopifyCustomer:
    id: str  # gid://shopify/Customer/123
    email: str | None
    email_verified: bool
    phone: str | None
    first_name: str = ""
    last_name: str = ""
    tags: tuple[str, ...] = ()
    phone_flag: str | None = None  # value of the phone-verified metafield, when one is configured
    updated_at: str = ""

    @property
    def display_name(self) -> str:
        name = f"{self.first_name} {self.last_name}".strip()
        return name or (self.email or "").split("@")[0]

    def has_tag(self, tag: str) -> bool:
        return tag.lower() in {t.lower() for t in self.tags}


@dataclass(frozen=True)
class DirectoryUser:
    id: str
    user_principal_name: str
    user_type: str  # "Guest" or "Member"
    mail: str | None = None

    @property
    def is_guest(self) -> bool:
        return self.user_type.lower() == "guest"


class Outcome(StrEnum):
    ONBOARDED = "onboarded"  # guest invited (or found) and added to the catalog site
    SKIPPED = "skipped"  # not eligible yet; re-checked on the next run
    WOULD_ONBOARD = "would_onboard"  # dry run
    FAILED_RETRY = "failed_retry"  # transient failure; retried on the next run
    FAILED_PERMANENT = "failed_permanent"  # tagged as failed in Shopify; needs a human
    DEFERRED = "deferred"  # eligible, but this run hit its invite limit


@dataclass
class CustomerResult:
    customer_id: str
    outcome: Outcome
    reason: str = ""
    guest_id: str | None = None
    invited: bool = False


@dataclass
class RunSummary:
    dry_run: bool
    scanned: int = 0
    results: list[CustomerResult] = field(default_factory=list)

    def count(self, outcome: Outcome) -> int:
        return sum(1 for r in self.results if r.outcome is outcome)

    @property
    def ok(self) -> bool:
        return not any(r.outcome is Outcome.FAILED_RETRY for r in self.results)

    def as_dict(self) -> dict[str, object]:
        return {
            "dry_run": self.dry_run,
            "scanned": self.scanned,
            "counts": {o.value: self.count(o) for o in Outcome if self.count(o)},
            "results": [
                {
                    "customer_id": r.customer_id,
                    "outcome": r.outcome.value,
                    "reason": r.reason,
                    "guest_id": r.guest_id,
                    "invited": r.invited,
                }
                for r in self.results
            ],
        }
