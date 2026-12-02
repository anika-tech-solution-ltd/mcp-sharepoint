import pytest

from mcp_sharepoint.graph import InvalidInputError
from mcp_sharepoint.services.identifiers import item_segment, list_segment, site_path

pytestmark = pytest.mark.unit

SITE_ID = "contoso.sharepoint.com,22222222-2222-2222-2222-222222222222,bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("root", "sites/root"),
        (" ROOT ", "sites/root"),
        (SITE_ID, f"sites/{SITE_ID}"),
        ("contoso.sharepoint.com", "sites/contoso.sharepoint.com"),
        ("https://contoso.sharepoint.com", "sites/contoso.sharepoint.com"),
        ("https://contoso.sharepoint.com/", "sites/contoso.sharepoint.com"),
        ("https://contoso.sharepoint.com/sites/hr", "sites/contoso.sharepoint.com:/sites/hr"),
        ("https://Contoso.SharePoint.com/Sites/hr/", "sites/contoso.sharepoint.com:/sites/hr"),
        (
            "https://contoso.sharepoint.com/teams/eng/SitePages/Home.aspx",
            "sites/contoso.sharepoint.com:/teams/eng",
        ),
        ("https://contoso.sharepoint.com/SitePages/Home.aspx", "sites/contoso.sharepoint.com"),
    ],
)
def test_site_path_accepts_valid_references(given, expected):
    assert site_path(given) == expected


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "../me",
        "sites/root",
        "contoso.sharepoint.com/../../users",
        "http://contoso.sharepoint.com/sites/hr",  # plain http
        "https://evil.com/sites/hr",
        "https://contoso.sharepoint.com.evil.com/sites/hr",
        "https://user@contoso.sharepoint.com/sites/hr",
        "https://contoso.sharepoint.com:444/sites/hr",
        "https://contoso.sharepoint.com/sites/..",
        "https://contoso.sharepoint.com/sites/hr%2F..%2Fx",
        "root?$select=x",
    ],
)
def test_site_path_rejects_unsafe_references(bad):
    with pytest.raises(InvalidInputError):
        site_path(bad)


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("20000000-0000-0000-0000-000000000001", "20000000-0000-0000-0000-000000000001"),
        ("Policies", "Policies"),
        ("Shared Documents", "Shared%20Documents"),
        ("Q&A", "Q%26A"),
    ],
)
def test_list_segment_encodes_single_segment(given, expected):
    assert list_segment(given) == expected


@pytest.mark.parametrize("bad", ["", "a/b", "..", "a\\b", "x?y", "x#y", "a" * 256])
def test_list_segment_rejects_unsafe(bad):
    with pytest.raises(InvalidInputError):
        list_segment(bad)


@pytest.mark.parametrize("good", ["1", "42", 7])
def test_item_segment_accepts_numbers(good):
    assert item_segment(good) == str(good)


@pytest.mark.parametrize("bad", ["", "abc", "1/2", "-1", "1.5", "12345678901"])
def test_item_segment_rejects_non_numeric(bad):
    with pytest.raises(InvalidInputError):
        item_segment(bad)
