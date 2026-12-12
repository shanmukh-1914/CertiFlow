import json
from pathlib import Path

import pytest

from backend.services.authenticity.issuers.adapters import (
    AccredibleAdapter,
    CredlyAdapter,
    GenericOpenBadgesAdapter,
    GoogleAdapter,
    MicrosoftLearnAdapter,
    NptelAdapter,
    parse_open_badge,
)
from backend.services.authenticity.issuers.base import IssuerUnavailableError
from backend.services.authenticity.issuers.registry import (
    find_adapter,
    get_allowlisted_hosts,
    unmatched_issuer_signal,
)
from backend.services.authenticity.safe_fetch import FetchHTTPError, FetchResult

FIXTURES = Path(__file__).parent / "fixtures" / "issuers"


def _result(url: str, text: str, content_type: str = "text/html") -> FetchResult:
    return FetchResult(
        final_url=url,
        status=200,
        content_type=content_type,
        text=text,
        bytes=text.encode("utf-8"),
    )


def test_credly_parses_captured_public_badge_metadata() -> None:
    """Credly's public Open Graph metadata carries the issued-to and issuer fields."""
    url = "https://www.credly.com/badges/64a171e7-02d5-4a18-a28a-91ab24983a7b/public_url"
    html = (FIXTURES / "credly" / "valid.html").read_text(encoding="utf-8")

    record = CredlyAdapter().lookup(url, lambda requested_url: _result(requested_url, html))

    assert record is not None
    assert record.found is True
    assert record.title == "Professional Certified Coach (PCC)"
    assert record.issuer_org == "International Coaching Federation"
    assert record.holder_name == "Ellen Ostrow"
    assert record.credential_id == "64a171e7-02d5-4a18-a28a-91ab24983a7b"
    assert len(record.raw_excerpt) <= 2000


def test_nptel_explicit_no_certificate_response_is_not_found() -> None:
    """NPTEL's explicit no-certificate response is distinct from an unavailable page."""
    url = "https://archive.nptel.ac.in/noc/Ecertificate/?q=verify"
    html = (FIXTURES / "nptel" / "not_found.html").read_text(encoding="utf-8")

    record = NptelAdapter().lookup(url, lambda requested_url: _result(requested_url, html))

    assert record is not None
    assert record.found is False
    assert "dont have a Certificate" in record.raw_excerpt


def test_nptel_fetches_only_its_reviewed_verification_iframe() -> None:
    """The official NPTEL wrapper iframe is fetched, then its explicit no-record page is parsed."""
    wrapper_url = "https://nptel.ac.in/noc/E_Certificate/verify"
    iframe_url = "https://archive.nptel.ac.in/noc/E_Certificate/verify"
    wrapper = (FIXTURES / "nptel" / "verify_wrapper.html").read_text(encoding="utf-8")
    not_found = (FIXTURES / "nptel" / "not_found.html").read_text(encoding="utf-8")
    requests: list[str] = []

    def fetch(requested_url: str) -> FetchResult:
        requests.append(requested_url)
        if requested_url == wrapper_url:
            return _result(requested_url, wrapper)
        return _result(requested_url, not_found)

    record = NptelAdapter().lookup(wrapper_url, fetch)

    assert record is not None
    assert record.found is False
    assert requests == [wrapper_url, iframe_url]


def test_open_badges_v2_assertion_is_normalized_from_fixture() -> None:
    """The official Open Badges v2 example maps into the common issuer record."""
    source = (FIXTURES / "open_badges" / "valid_v2.json").read_text(encoding="utf-8")

    record = parse_open_badge(
        json.loads(source),
        "https://example.org/assertions/123",
    )

    assert record is not None
    assert record.found is True
    assert record.title == "3-D Printmaster"
    assert record.issuer_org == "Example Maker Society"
    assert record.credential_id == "https://example.org/assertions/123"
    assert record.extra["proof_present"] is True


def test_open_badges_v3_credential_is_normalized_from_fixture() -> None:
    """The official Open Badges v3 example is recognized as an issuer assertion."""
    source = (FIXTURES / "open_badges" / "valid_v3.json").read_text(encoding="utf-8")

    record = parse_open_badge(
        json.loads(source),
        "https://example.edu/credentials/3732",
    )

    assert record is not None
    assert record.found is True
    assert record.issuer_org == "Example University"
    assert record.issue_date == "2010-01-01T00:00:00Z"
    assert record.credential_id == "http://example.edu/credentials/3732"


@pytest.mark.parametrize(
    ("adapter", "url", "fixture"),
    [
        (
            MicrosoftLearnAdapter(),
            "https://credentials.microsoft.com/verify",
            "microsoft_learn/js_only.html",
        ),
        (
            GoogleAdapter(),
            "https://skillshop.accredible.com/",
            "google/js_only.html",
        ),
        (
            AccredibleAdapter(),
            "https://verify.accredible.com/",
            "accredible/js_only.html",
        ),
    ],
)
def test_javascript_only_verification_pages_are_unavailable(
    adapter, url: str, fixture: str
) -> None:
    """An empty JS application shell is never treated as a valid or invalid record."""
    html = (FIXTURES / fixture).read_text(encoding="utf-8")

    with pytest.raises(IssuerUnavailableError) as error:
        adapter.lookup(url, lambda requested_url: _result(requested_url, html))

    assert error.value.reason == "js_rendered"


def test_generic_verification_form_is_not_treated_as_a_credential_record() -> None:
    html = (
        "<html><body><h1>Verify a credential</h1>"
        "<form><label>Credential ID<input name='credential_id'></label></form>"
        "</body></html>"
    )

    with pytest.raises(IssuerUnavailableError) as error:
        CredlyAdapter().lookup(
            "https://www.credly.com/verify",
            lambda requested_url: _result(requested_url, html),
        )

    assert error.value.reason == "generic_verification_page"


@pytest.mark.parametrize(
    "message",
    ["Please sign in to continue", "Please log in to view this credential"],
)
def test_login_wall_is_unverifiable(message: str) -> None:
    html = f"<html><body><h1>{message}</h1></body></html>"

    with pytest.raises(IssuerUnavailableError) as error:
        CredlyAdapter().lookup(
            "https://www.credly.com/badges/credential-123",
            lambda requested_url: _result(requested_url, html),
        )

    assert error.value.reason == "login_required"


def test_embedded_structured_record_takes_precedence_over_visible_text() -> None:
    html = """
    <html><body>
      <script type="application/json">
        {"@type":"EducationalOccupationalCredential","id":"badge-123",
         "name":"Structured Course","credentialSubject":{"name":"Ada Lovelace"},
         "issuer":{"name":"Example Institute"}}
      </script>
      <p>Issued to: Other Person</p><p>Course: Visible Course</p>
    </body></html>
    """

    record = CredlyAdapter().lookup(
        "https://www.credly.com/badges/badge-123",
        lambda requested_url: _result(requested_url, html),
    )

    assert record is not None
    assert record.holder_name == "Ada Lovelace"
    assert record.title == "Structured Course"
    assert record.issuer_org == "Example Institute"


def test_http_404_is_explicit_not_found() -> None:
    """A missing official credential URL is a negative lookup, not a network failure."""
    url = "https://www.credly.com/badges/00000000-0000-0000-0000-000000000000"
    response = FetchResult(url, 404, "text/html", "Not Found", b"Not Found")

    record = CredlyAdapter().lookup(url, lambda _requested_url: response)

    assert record is not None
    assert record.found is False


def test_http_404_fetch_error_is_explicit_not_found() -> None:
    """The safe fetcher's typed HTTP 404 maps to not found, not unavailable."""
    url = "https://www.credly.com/badges/00000000-0000-0000-0000-000000000000"

    def missing(_requested_url: str) -> FetchResult:
        raise FetchHTTPError("Issuer returned HTTP 404.", status=404)

    record = CredlyAdapter().lookup(url, missing)

    assert record is not None
    assert record.found is False


def test_http_404_records_the_safe_https_final_url() -> None:
    """An HTTP URL upgraded by safe fetching remains attributable to the issuer."""
    requested_url = "http://www.credly.com/badges/00000000-0000-0000-0000-000000000000"
    final_url = requested_url.replace("http://", "https://", 1)

    def missing(_requested_url: str) -> FetchResult:
        raise FetchHTTPError(
            "Issuer returned HTTP 404.",
            status=404,
            final_url=final_url,
        )

    record = CredlyAdapter().lookup(requested_url, missing)

    assert record is not None
    assert record.found is False
    assert record.source_url == final_url


def test_allowlist_is_exact_and_unknown_urls_are_never_resolved() -> None:
    """Only registered exact hosts match, and unknown printed URLs get a critical signal."""
    assert "www.credly.com" in get_allowlisted_hosts()
    google_adapter = find_adapter(
        "https://www.credly.com/badges/123/public_url",
        ocr_text="Google Cloud certification",
    )
    assert isinstance(google_adapter, GoogleAdapter)
    assert google_adapter.credential_id_from_url(
        "https://www.credly.com/badges/123/public_url"
    ) == "123"
    assert isinstance(find_adapter("https://www.credly.com/badges/123"), CredlyAdapter)
    assert isinstance(
        find_adapter("https://www.credly.com/assertions/123.json"),
        GenericOpenBadgesAdapter,
    )
    assert find_adapter("https://credly.com.evil.example/badges/1") is None

    signal = unmatched_issuer_signal("https://credly.com.evil.example/badges/1")

    assert signal["code"] == "verification_url_not_official"
    assert signal["severity"] == "critical"


def test_unsupported_issuer_is_informational_and_never_fetched() -> None:
    """Unsupported issuers are reported as unverifiable, not as suspicious."""
    assert find_adapter(None, ocr_text="Unknown training provider") is None
    signal = unmatched_issuer_signal(None)
    assert signal["code"] == "issuer_not_supported"
    assert signal["severity"] == "info"


def test_official_aws_form_is_unsupported_not_a_lookalike() -> None:
    """AWS's generic form is not fetched or classified as an impersonation."""
    url = "https://aws.amazon.com/verification"

    assert find_adapter(url) is None
    signal = unmatched_issuer_signal(url)
    assert signal["code"] == "issuer_not_supported"
    assert signal["severity"] == "info"
