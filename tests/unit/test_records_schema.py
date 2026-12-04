"""Records schema (field allowlist) for list writes, and the fake backend in schema mode."""

import httpx
import pytest
import respx
from typer.testing import CliRunner

from mcp_sharepoint.cli import app
from mcp_sharepoint.config import Settings
from mcp_sharepoint.graph import GraphClient, InvalidInputError, StaticTokenProvider
from mcp_sharepoint.graph.errors import ConflictError, ForbiddenError, PreconditionFailedError
from mcp_sharepoint.services import FakeSharePointService
from mcp_sharepoint.services.graph_service import GraphSharePointService
from mcp_sharepoint.services.list_write import FakeListStore, ListWriteService
from mcp_sharepoint.services.records_schema import RecordsSchema, resolve_path

pytestmark = pytest.mark.unit

SITE = "https://anikatech.sharepoint.com/sites/AnikaTechAcademy"
BUNDLED = "academy-records-schema.json"


@pytest.fixture(scope="module")
def schema() -> RecordsSchema:
    return RecordsSchema.load(BUNDLED)


# --- loading ------------------------------------------------------------------------------------
def test_bundled_schema_loads(schema):
    assert schema.version == "2026-12-03"
    assert {"contacts", "idempotencyclaims", "seatreservations", "capacitycounters"} <= set(schema.lists)
    contacts = schema.list_spec("contacts")
    assert contacts.title == "Contacts"
    assert {"RecordId", "CreatedUtc", "UpdatedUtc", "PhoneVerified"} <= set(contacts.fields)  # + planned
    assert contacts.unique_fields == ["EmailNormalized", "RecordId"]
    claims = schema.list_spec("IdempotencyClaims")
    assert claims.hidden and "RecordId" not in claims.fields  # standardFields: false
    assert "Title" in schema.list_spec("Courses").fields and "Title" not in contacts.fields


def test_bundled_schema_has_course_batch_cohort_handle(schema):
    # schemaVersion 2026-12-03: orders are matched to cohorts by this indexed Text column.
    batches = schema.list_spec("CourseBatches")
    assert batches.fields["ShopifyCohortHandle"].type == "Text"
    assert "ShopifyCohortHandle" in batches.indexed_fields
    schema.validate("CourseBatches", {"ShopifyCohortHandle": "ai-foundations-2027-01"}, creating=False)
    with pytest.raises(InvalidInputError, match="expected a Text"):
        schema.validate("CourseBatches", {"ShopifyCohortHandle": 5}, creating=False)


def test_schema_path_and_content_errors(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        resolve_path("nope.json")
    bad = tmp_path / "s.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        RecordsSchema.load(str(bad))
    for data, match in [
        ({"lists": [{"title": "A"}]}, "schemaVersion"),
        ({"schemaVersion": "1", "lists": []}, "no lists"),
        (
            {"schemaVersion": "1", "lists": [{"title": "A", "fields": [{"name": "x", "type": "Lookup"}]}]},
            "bad field",
        ),
        (
            {"schemaVersion": "1", "lists": [{"title": "A", "fields": [{"name": "x", "type": "Choice"}]}]},
            "choices",
        ),
        ({"schemaVersion": "1", "lists": [{"fields": []}]}, "title"),
    ]:
        with pytest.raises(ValueError, match=match):
            RecordsSchema.parse(data)


# --- validation ---------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fields",
    [
        {"EmailNormalized": "a@b.com", "DisplayName": "Asha", "Status": "Active"},
        {"PhoneVerified": True, "PhoneVerifiedUtc": "2026-12-02T10:00:00Z", "RecordId": "g"},
        {"PhoneVerifiedUtc": "2026-12-02T10:00:00.1234567Z", "OptionalPhone": None},
    ],
)
def test_valid_contact_fields(schema, fields):
    assert schema.validate("Contacts", fields, creating=True).title == "Contacts"


@pytest.mark.parametrize(
    ("list_ref", "fields", "match"),
    [
        ("Nope", {"X": "y"}, "not in the records schema"),
        ("Contacts", {"Unknown": "x"}, "not a column of 'Contacts'"),
        ("Contacts", {"Title": "x"}, "not a column"),  # Title only where the schema lists it
        ("Contacts", {"Author": "x"}, "not a column"),
        ("Contacts", {"ContentType": "x"}, "not a column"),
        ("Contacts", {"Status@odata.type": "x"}, "system or annotation"),
        ("Contacts", {"_UIVersionString": "x"}, "not a column"),
        ("Contacts", {"fields.Status": "x"}, "system or annotation"),
        ("Contacts", {"DisplayName": 5}, "expected a Text"),
        ("Contacts", {"DisplayName": "x" * 256}, "longer than 255"),
        ("Contacts", {"PhoneVerified": "true"}, "expected a Boolean"),
        ("Contacts", {"Status": "active"}, "must be one of Active, Suppressed, Deleted"),
        ("Contacts", {"PhoneVerifiedUtc": "2026-12-02T10:00:00"}, "ending in Z"),
        ("Contacts", {"PhoneVerifiedUtc": "2026-13-02T10:00:00Z"}, "ending in Z"),
        ("Courses", {"TotalHours": True}, "expected a Number"),
        ("Courses", {"TotalHours": float("nan")}, "expected a Number"),
        ("Courses", {"Prerequisites": "x" * 64_000}, "longer than 63999"),
        ("IdempotencyClaims", {"Value": "x"}, "needs: ClaimKey"),
        ("IdempotencyClaims", {"ClaimKey": None}, "cannot be cleared"),
        ("Contacts", {}, "non-empty"),
        ("Contacts", {f"F{i}": 1 for i in range(61)}, "at most 60"),
    ],
)
def test_invalid_fields_are_refused_without_echoing_values(schema, list_ref, fields, match):
    with pytest.raises(InvalidInputError, match=match) as err:
        schema.validate(list_ref, fields, creating=True)
    assert "xxxxx" not in err.value.message and "active" not in err.value.message.replace("Active", "")


def test_required_columns_only_needed_on_create(schema):
    assert schema.validate("IdempotencyClaims", {"Value": "x"}, creating=False)


# --- service in schema mode, on the fake ---------------------------------------------------------
class RecordingStore(FakeListStore):
    calls = 0

    async def create(self, *a, **kw):
        RecordingStore.calls += 1
        return await super().create(*a, **kw)

    async def update(self, *a, **kw):
        RecordingStore.calls += 1
        return await super().update(*a, **kw)

    async def delete(self, *a, **kw):
        RecordingStore.calls += 1
        return await super().delete(*a, **kw)


@pytest.fixture
def records(schema):
    read = FakeSharePointService()
    store = RecordingStore([SITE], read=read, schema=schema)
    RecordingStore.calls = 0
    service = ListWriteService(
        store, [SITE], schema=schema, deletable_lists=["IdempotencyClaims", "SeatReservations"]
    )
    return service, read


@pytest.mark.parametrize(
    ("call", "error"),
    [
        (
            lambda s: s.create_item(
                "https://anikatech.sharepoint.com/sites/Other", "Contacts", {"Status": "Active"}
            ),
            InvalidInputError,
        ),
        (lambda s: s.create_item(None, "Nope", {"Status": "Active"}), InvalidInputError),
        (lambda s: s.create_item(None, "Contacts", {"Nope": "x"}), InvalidInputError),
        (lambda s: s.create_item(None, "Contacts", {"Author": "x"}), InvalidInputError),
        (lambda s: s.create_item(None, "Contacts", {"PhoneVerified": 1}), InvalidInputError),
        (lambda s: s.create_item(None, "Contacts", {"Status": "Gone"}), InvalidInputError),
        (lambda s: s.update_item(None, "Contacts", "1", {"Status": "Active"}, None), InvalidInputError),
        (lambda s: s.delete_item(None, "Contacts", "1"), ForbiddenError),
        (lambda s: s.delete_item(None, "ConsentRecords", "1"), ForbiddenError),
    ],
)
async def test_refused_before_any_backend_call(records, call, error):
    service, _ = records
    with pytest.raises(error):
        await call(service)
    assert RecordingStore.calls == 0


async def test_claim_flow_matches_the_funnel_smoke_test(records):
    """docs: funnel brief section 7, on IdempotencyClaims."""
    service, _ = records
    claim = await service.create_item(None, "idempotencyclaims", {"ClaimKey": "smoke-1"})
    assert claim.etag
    with pytest.raises(ConflictError):  # first writer wins
        await service.create_item(None, "IdempotencyClaims", {"ClaimKey": "smoke-1"})
    updated = await service.update_item(None, "IdempotencyClaims", claim.id, {"Value": "{}"}, claim.etag)
    with pytest.raises(PreconditionFailedError):
        await service.update_item(None, "IdempotencyClaims", claim.id, {"Value": "x"}, claim.etag)
    gone = await service.delete_item(None, "IdempotencyClaims", claim.id, updated.etag)
    assert gone.deleted and gone.list == "IdempotencyClaims"
    assert (await service.delete_item(None, "IdempotencyClaims", claim.id)).deleted is False
    # a released key can be claimed again
    assert await service.create_item(None, "IdempotencyClaims", {"ClaimKey": "smoke-1"})


async def test_unique_columns_conflict_on_update_too(records):
    service, _ = records
    await service.create_item(None, "Contacts", {"EmailNormalized": "a@b.com"})
    other = await service.create_item(None, "Contacts", {"EmailNormalized": "c@d.com"})
    with pytest.raises(ConflictError):
        await service.update_item(None, "Contacts", other.id, {"EmailNormalized": "a@b.com"}, other.etag)


async def test_fake_reads_see_writes_and_refuse_non_indexed_filters(records):
    service, read = records
    await service.create_item(None, "Contacts", {"EmailNormalized": "o'neil@b.com", "Status": "Active"})
    await service.create_item(None, "Contacts", {"EmailNormalized": "x@b.com", "Status": "Suppressed"})

    async def query(filter):
        return await read.list_items(
            SITE, "Contacts", top=10, filter=filter, order_by=None, fields=None, page_token=None
        )

    page = await query("fields/EmailNormalized eq 'o''neil@b.com' and fields/Status eq 'Active'")
    assert [i.fields["EmailNormalized"] for i in page.items] == ["o'neil@b.com"]
    with pytest.raises(InvalidInputError, match="not indexed"):
        await query("fields/DisplayName eq 'Asha'")
    # hidden lists are reachable by title
    claims = await read.list_items(
        SITE, "CapacityCounters", top=5, filter=None, order_by=None, fields=None, page_token=None
    )
    assert claims.items == []


# --- strict filters against Graph ----------------------------------------------------------------
@respx.mock
async def test_graph_list_items_sends_prefer_header_except_on_records_sites():
    G = "https://graph.microsoft.com/v1.0"
    graph = GraphClient(StaticTokenProvider(), base_url=G, max_retries=0)
    service = GraphSharePointService(graph, strict_filter_sites=[SITE + "/"])
    respx.get(url__regex=r".*/sites/anikatech\.sharepoint\.com:/sites/\w+(\?.*)?$").mock(
        return_value=httpx.Response(200, json={"id": "h,1,2"})
    )
    items = respx.get(f"{G}/sites/h,1,2/lists/Contacts/items").mock(
        return_value=httpx.Response(
            200, json={"value": [{"id": "1", "eTag": '"g,3"', "fields": {"@odata.etag": '"g,3"'}}]}
        )
    )
    kw = {
        "top": 5,
        "filter": "fields/Status eq 'Active'",
        "order_by": None,
        "fields": None,
        "page_token": None,
    }
    page = await service.list_items(SITE, "Contacts", **kw)
    assert "Prefer" not in items.calls.last.request.headers
    assert page.items[0].etag == '"g,3"' and page.items[0].fields == {}
    await service.list_items("https://anikatech.sharepoint.com/sites/Other", "Contacts", **kw)
    assert items.calls.last.request.headers["Prefer"].startswith("HonorNonIndexed")
    await graph.aclose()


# --- config and CLI ------------------------------------------------------------------------------
def _settings(**kw) -> Settings:
    return Settings(
        _env_file=None,
        list_write_enabled=True,
        list_write_sites=SITE,
        list_write_schema_path=BUNDLED,
        **kw,
    )


def test_config_checks_schema_and_deletable_lists():
    s = _settings(list_write_deletable_lists="IdempotencyClaims,SeatReservations")
    summary = s.public_summary()
    assert summary["list_write_schema_version"] == "2026-12-03"
    assert summary["list_write_deletable_lists"] == ["IdempotencyClaims", "SeatReservations"]
    with pytest.raises(ValueError, match="not in the records schema"):
        _settings(list_write_deletable_lists="Contacts2")
    with pytest.raises(ValueError, match="SCHEMA_PATH: records schema not found"):
        Settings(
            _env_file=None, list_write_enabled=True, list_write_sites=SITE, list_write_schema_path="x.json"
        )
    assert Settings(_env_file=None).public_summary()["list_write_schema_version"] is None


def test_check_list_write_cli_runs_the_smoke_test_with_a_schema(monkeypatch):
    monkeypatch.setenv("MCPSP_LIST_WRITE_ENABLED", "true")
    monkeypatch.setenv("MCPSP_LIST_WRITE_SITES", SITE)
    monkeypatch.setenv("MCPSP_LIST_WRITE_SCHEMA_PATH", BUNDLED)
    result = CliRunner().invoke(app, ["check-list-write", "--list", "IdempotencyClaims"])
    assert result.exit_code == 0, result.output
    for line in (
        "Records schema 2026-12-03",
        "every schema list exists",
        "duplicate ClaimKey -> conflict",
        "stale etag -> preconditionFailed",
        "deleted test item 1",
        "delete again -> deleted=false",
    ):
        assert line in result.output, result.output
    result = CliRunner().invoke(app, ["check-list-write", "--list", "Contacts"])
    assert result.exit_code == 0 and "duplicate EmailNormalized -> conflict" in result.output
