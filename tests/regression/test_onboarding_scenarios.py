"""Data-driven onboarding scenarios (tests/regression/scenarios/onboarding/*.json).

Each scenario seeds Shopify customers and the directory, then performs scheduled runs and checks
every customer's outcome. Add a JSON file to cover a new journey; no Python needed.

Outcome expectations are "<outcome>" or "<outcome>:<reason>".
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mcp_sharepoint.onboarding import OnboardingSettings, OnboardingWorker
from mcp_sharepoint.onboarding.fakes import FakeCustomerSource, FakeDirectory, FakeSiteAccess
from mcp_sharepoint.onboarding.models import ShopifyCustomer
from mcp_sharepoint.registration.models import DirectoryUser

SCENARIOS = sorted((Path(__file__).parent / "scenarios" / "onboarding").glob("*.json"))
LOADED = [(p.stem, json.loads(p.read_text(encoding="utf-8"))) for p in SCENARIOS]
SITE = "https://anikatech.sharepoint.com/sites/CourseCatalog"


def gid(n: str | int) -> str:
    return f"gid://shopify/Customer/{n}"


def customer(spec: dict) -> ShopifyCustomer:
    n = spec["n"]
    return ShopifyCustomer(
        id=gid(n),
        email=spec.get("email", f"user{n}@example.com"),
        email_verified=spec.get("email_verified", True),
        phone=spec.get("phone", "+447700900000"),
        first_name=spec.get("first_name", "User"),
        last_name=spec.get("last_name", str(n)),
        tags=tuple(spec.get("tags", ["phone_verified"])),
        phone_flag=spec.get("phone_flag"),
    )


@pytest.mark.parametrize(("name", "scenario"), LOADED, ids=[n for n, _ in LOADED])
async def test_onboarding_scenario(name, scenario):
    settings = OnboardingSettings(_env_file=None, catalog_site_url=SITE, **scenario.get("settings", {}))
    source = FakeCustomerSource([customer(c) for c in scenario["customers"]])
    directory = FakeDirectory(
        {
            email: DirectoryUser(f"m-{email}", upn, "Member")
            for email, upn in scenario.get("directory_members", {}).items()
        }
    )
    directory.reject_emails.update(scenario.get("reject_emails", []))
    site = FakeSiteAccess()
    worker = OnboardingWorker(settings, source, directory, site)

    for i, run in enumerate(scenario["runs"], 1):
        where = f"{name} run {i}"
        for n, changes in run.get("update", {}).items():
            current = source.customers_by_id[gid(n)]
            if "tags" in changes:  # keep tags the worker added
                changes = {**changes, "tags": tuple(dict.fromkeys([*changes["tags"], *current.tags]))}
            source.customers_by_id[gid(n)] = ShopifyCustomer(**{**current.__dict__, **changes})
        site.fail_next = run.get("sharepoint_fail_next", 0)

        summary = await worker.run(dry_run=run.get("dry_run", False))

        got = {r.customer_id.rsplit("/", 1)[1]: r for r in summary.results}
        for n, expected in run["expect"].items():
            outcome, _, reason = expected.partition(":")
            assert got[n].outcome.value == outcome, f"{where}: customer {n} -> {got[n]}"
            if reason:
                assert got[n].reason == reason, f"{where}: customer {n} -> {got[n]}"
        if "expect_ok" in run:
            assert summary.ok is run["expect_ok"], where
        if "expect_invited" in run:
            assert directory.invitations == run["expect_invited"], where
        if "expect_visitors" in run:
            assert site.visitors.get(SITE, set()) == set(run["expect_visitors"]), where
        for n, tags in run.get("expect_tags", {}).items():
            assert all(source.customers_by_id[gid(n)].has_tag(t) for t in tags), where
