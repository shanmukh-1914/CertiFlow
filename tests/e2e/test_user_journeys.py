"""Browser-level user journeys. Run with E2E=1 after installing Playwright browsers."""

import os
import re
import time
import uuid
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.skipif(
    os.getenv("E2E") != "1",
    reason="Set E2E=1 to run Playwright browser journeys.",
)

FRONTEND_URL = "http://127.0.0.1:5500"
FULL_NAME = "E2E Test User"
OLD_PASSWORD = "StrongE2EPassword1!"
NEW_PASSWORD = "ChangedE2EPassword2@"
CERTIFICATE_TITLE = "Cyber Security Foundations"
EDITED_CERTIFICATE_TITLE = "Cloud Security Foundations for Professionals"


def _email() -> str:
    return f"e2e-{uuid.uuid4().hex[:12]}@example.com"


def _assert_no_horizontal_scroll(page: Page) -> None:
    assert page.evaluate(
        "() => document.scrollingElement.scrollWidth <= window.innerWidth"
    ), "The page has horizontal scrolling at the current viewport width."


def _assert_mobile_layout(page: Page, viewport: tuple[int, int]) -> None:
    if viewport == (390, 844):
        _assert_no_horizontal_scroll(page)


def _register(page: Page, email: str) -> None:
    page.goto(f"{FRONTEND_URL}/register.html")
    page.get_by_label("Full Name").fill(FULL_NAME)
    page.get_by_label("Email Address").fill(email)
    page.get_by_label("Password", exact=True).fill(OLD_PASSWORD)
    page.get_by_label("Confirm Password").fill(OLD_PASSWORD)
    page.get_by_role("button", name="Create Account").click()
    expect(page).to_have_url(re.compile(r"/login\.html\?registered=1"))
    expect(page.get_by_label("Email Address")).to_have_value(email)
    if page.evaluate("window.innerWidth") == 390:
        _assert_no_horizontal_scroll(page)


def _login(page: Page, email: str, password: str = OLD_PASSWORD) -> None:
    page.get_by_label("Email Address").fill(email)
    page.get_by_label("Password", exact=True).fill(password)
    page.get_by_role("button", name="Sign In").click()
    expect(page).to_have_url(re.compile(r"/index\.html"))
    dashboard_link = page.get_by_role("link", name="Dashboard", exact=True)
    if not dashboard_link.is_visible():
        page.get_by_role("button", name="Toggle navigation menu").click()
    page.get_by_role("link", name="Dashboard", exact=True).click()
    expect(page).to_have_url(re.compile(r"/dashboard\.html"))
    expect(
        page.get_by_role("heading", name=f"Welcome back, {FULL_NAME}")
    ).to_be_visible()
    if page.evaluate("window.innerWidth") == 390:
        _assert_no_horizontal_scroll(page)


def _create_account_and_login(page: Page, email: str) -> None:
    _register(page, email)
    _login(page, email)


def _open_dashboard_section(page: Page, section: str) -> None:
    if page.evaluate("window.innerWidth") <= 600:
        page.get_by_role("button", name=re.compile("Open navigation")).click()
    page.locator(f'[data-section-target="{section}"]').click()
    expect(page.locator(f'[data-section-panel="{section}"]')).to_be_visible()


def _upload_certificate(page: Page, certificate_pdf: Path) -> None:
    _open_dashboard_section(page, "certificates")
    page.locator("#certificate-file-input").set_input_files(str(certificate_pdf))
    page.get_by_role("button", name="Upload Selected Files").click()
    expect(page).to_have_url(re.compile(r"/certificate-review\.html\?id="), timeout=15_000)
    expect(page.locator("#review-workspace-content")).to_be_visible(timeout=15_000)
    expect(page.locator("#rw-person-name")).to_have_value(FULL_NAME, timeout=15_000)
    expect(page.locator("#rw-cert-title")).to_have_value(CERTIFICATE_TITLE, timeout=15_000)


def _approve_certificate(page: Page, title: str = CERTIFICATE_TITLE) -> None:
    page.locator("#rw-cert-title").fill(title)
    page.get_by_role("button", name="Approve certificate").click()
    expect(page).to_have_url(re.compile(r"/certificate-view\.html\?id="), timeout=15_000)
    expect(page.locator("#cert-view-title")).to_contain_text(title, timeout=15_000)


def _open_verified_certificates(page: Page) -> None:
    if page.evaluate("window.innerWidth") <= 600:
        page.get_by_role("button", name=re.compile("Open navigation")).click()
    page.get_by_role("link", name="Verified Certificates", exact=True).click()
    expect(page).to_have_url(re.compile(r"/verified-certificates\.html"))


def _create_verified_certificate(
    page: Page,
    certificate_pdf: Path,
    email: str,
    title: str = CERTIFICATE_TITLE,
) -> None:
    _create_account_and_login(page, email)
    _upload_certificate(page, certificate_pdf)
    _approve_certificate(page, title)


@pytest.mark.parametrize("viewport", [(1280, 900), (390, 844)], ids=["desktop", "mobile"])
def test_register_login_and_dashboard_greeting(page: Page, viewport: tuple[int, int]) -> None:
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    email = _email()
    _register(page, email)
    _assert_mobile_layout(page, viewport)
    _login(page, email)
    _assert_mobile_layout(page, viewport)


@pytest.mark.parametrize("viewport", [(1280, 900), (390, 844)], ids=["desktop", "mobile"])
def test_upload_extract_review_and_verify_certificate(
    page: Page,
    certificate_pdf: Path,
    viewport: tuple[int, int],
) -> None:
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    email = _email()
    _create_account_and_login(page, email)
    _assert_mobile_layout(page, viewport)

    _upload_certificate(page, certificate_pdf)
    _assert_mobile_layout(page, viewport)

    page.goto(f"{FRONTEND_URL}/pending-certificates.html")
    expect(page.get_by_text(CERTIFICATE_TITLE, exact=True)).to_be_visible()
    expect(page.get_by_text("Pending", exact=True).first).to_be_visible()
    _assert_mobile_layout(page, viewport)
    page.get_by_role("link", name="Review", exact=True).click()
    expect(page.locator("#rw-person-name")).to_have_value(FULL_NAME)
    expect(page.locator("#rw-cert-title")).to_have_value(CERTIFICATE_TITLE)
    _assert_mobile_layout(page, viewport)
    page.locator("#rw-cert-title").fill(EDITED_CERTIFICATE_TITLE)
    _approve_certificate(page, EDITED_CERTIFICATE_TITLE)

    _open_verified_certificates(page)
    title = page.locator(".verified-card-title").filter(
        has_text=EDITED_CERTIFICATE_TITLE
    )
    expect(title).to_be_visible()
    box = title.bounding_box()
    assert box is not None and box["width"] > 150
    _assert_mobile_layout(page, viewport)


def test_reject_certificate_and_find_it_in_rejected_list(
    page: Page,
    certificate_pdf: Path,
) -> None:
    _create_account_and_login(page, _email())
    _upload_certificate(page, certificate_pdf)
    page.get_by_role("button", name="Reject certificate").click()
    expect(page).to_have_url(
        re.compile(r"/dashboard\.html\?section=certificates&review_status=rejected")
    )
    page.goto(f"{FRONTEND_URL}/rejected-certificates.html")
    expect(page.get_by_role("heading", name=re.compile("Rejected Certificates"))).to_be_visible()
    expect(page.get_by_text(CERTIFICATE_TITLE, exact=True)).to_be_visible()
    expect(page.get_by_text("Rejected", exact=True).first).to_be_visible()


def test_rename_verified_certificate(page: Page, certificate_pdf: Path) -> None:
    _create_verified_certificate(page, certificate_pdf, _email())
    page.goto(f"{FRONTEND_URL}/verified-certificates.html")
    card = page.locator(".verified-cert-card").first
    expect(card).to_be_visible()
    card.get_by_role("button", name="Rename").click()
    card.locator("input").fill("Renamed Security Credential")
    card.get_by_role("button", name="Save").click()
    expect(page.locator(".verified-card-title").first).to_have_text(
        "Renamed Security Credential"
    )


def test_semantic_search_finds_related_security_term(
    page: Page,
    certificate_pdf: Path,
) -> None:
    _create_verified_certificate(page, certificate_pdf, _email())
    page.goto(f"{FRONTEND_URL}/dashboard.html?section=categories")
    page.locator("#semantic-search-input").fill("secure")
    page.get_by_role("button", name=re.compile("Search")).click()
    result = page.locator("#semantic-search-results .semantic-result-title")
    expect(result).to_contain_text(CERTIFICATE_TITLE, timeout=15_000)


def test_csv_xlsx_and_pdf_exports_download_files(
    page: Page,
    certificate_pdf: Path,
    tmp_path: Path,
) -> None:
    _create_verified_certificate(page, certificate_pdf, _email())
    page.goto(f"{FRONTEND_URL}/dashboard.html")
    _open_dashboard_section(page, "certificates")
    for label in ("Export CSV", "Export Excel", "Export PDF"):
        with page.expect_download(timeout=15_000) as download_info:
            page.get_by_role("button", name=label).click()
        download = download_info.value
        destination = tmp_path / download.suggested_filename
        download.save_as(destination)
        assert destination.is_file() and destination.stat().st_size > 0


def test_authenticity_panel_shows_authentic_and_not_found_evidence(
    page: Page,
    certificate_pdf: Path,
) -> None:
    _create_verified_certificate(page, certificate_pdf, _email())
    badge = page.locator("#authenticity-panel-badge")
    summary = page.locator("#authenticity-summary")

    for credential_id, verdict, summary_text in (
        (
            "E2E-AUTHENTIC-001",
            "Authentic",
            "matches the holder name and certificate title",
        ),
        (
            "E2E-NOT-FOUND-001",
            "Likely fake",
            "returned no credential record",
        ),
    ):
        page.locator("#authenticity-credential-id").fill(credential_id)
        page.locator("#authenticity-verification-url").fill(
            f"https://www.credly.com/badges/{credential_id}"
        )
        page.get_by_role("button", name="Re-verify").click()
        expect(badge).to_contain_text(verdict, timeout=15_000)
        expect(summary).to_contain_text(summary_text, timeout=15_000)
        expect(page.locator("#authenticity-comparison-body")).to_contain_text(
            "Credential Id"
        )


def test_deleted_certificate_is_absent_from_every_certificate_list(
    page: Page,
    certificate_pdf: Path,
) -> None:
    _create_verified_certificate(page, certificate_pdf, _email())
    page.goto(f"{FRONTEND_URL}/dashboard.html?section=certificates")
    row = page.get_by_role("row").filter(has_text=CERTIFICATE_TITLE)
    expect(row).to_be_visible()
    row.get_by_role("button", name="Delete").click()
    row.get_by_role("button", name="Yes, Delete").click()
    expect(row).to_have_count(0, timeout=15_000)

    for page_name in (
        "pending-certificates.html",
        "verified-certificates.html",
        "rejected-certificates.html",
    ):
        page.goto(f"{FRONTEND_URL}/{page_name}")
        expect(page.get_by_text(CERTIFICATE_TITLE, exact=True)).to_have_count(0)


def test_forgot_password_otp_reset_and_new_password_login(
    page: Page,
    e2e_services: Path,
) -> None:
    email = _email()
    _register(page, email)
    page.goto(f"{FRONTEND_URL}/forgot-password.html")
    page.get_by_label("Registered Email Address").fill(email)
    page.get_by_role("button", name="Send Verification Code").click()
    expect(page.locator("#step-otp-form")).to_be_visible()

    otp_file = e2e_services
    deadline = time.monotonic() + 10
    while not otp_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert otp_file.is_file(), "The fake email service did not capture the OTP."
    otp = otp_file.read_text(encoding="utf-8").strip()
    assert re.fullmatch(r"\d{6}", otp)

    page.get_by_label("6-Digit Verification Code").fill(otp)
    page.get_by_role("button", name="Verify Code").click()
    expect(page.locator("#step-password-form")).to_be_visible()
    page.get_by_label("New Password", exact=True).fill(NEW_PASSWORD)
    page.get_by_label("Confirm New Password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Reset Password").click()
    page.get_by_role("link", name="Return to Sign In").click()
    expect(page).to_have_url(re.compile(r"/login\.html"))
    _login(page, email, NEW_PASSWORD)


def test_change_password_revokes_old_login_and_session(
    page: Page,
) -> None:
    email = _email()
    _create_account_and_login(page, email)
    page.locator("#profile-menu-btn").click()
    page.get_by_role("menuitem", name="Change Password").click()
    page.get_by_label("Current Password").fill(OLD_PASSWORD)
    page.get_by_label("New Password", exact=True).fill(NEW_PASSWORD)
    page.get_by_label("Confirm New Password").fill(NEW_PASSWORD)
    page.get_by_role("button", name="Update Password").click()
    expect(page).to_have_url(re.compile(r"/login\.html"), timeout=10_000)

    page.get_by_label("Email Address").fill(email)
    page.get_by_label("Password", exact=True).fill(OLD_PASSWORD)
    page.get_by_role("button", name="Sign In").click()
    expect(page.locator("#form-alert")).to_contain_text("Invalid email or password")
    _login(page, email, NEW_PASSWORD)


def test_logged_out_user_is_redirected_from_dashboard(page: Page) -> None:
    page.goto(f"{FRONTEND_URL}/dashboard.html")
    expect(page).to_have_url(re.compile(r"/login\.html"))


@pytest.mark.parametrize("viewport", [(1280, 900), (390, 844)], ids=["desktop", "mobile"])
def test_public_profile_card_controls_and_logged_out_page(
    page: Page,
    tmp_path: Path,
    viewport: tuple[int, int],
) -> None:
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    _create_account_and_login(page, _email())
    page.goto(f"{FRONTEND_URL}/my-profile.html")
    expect(page.get_by_role("heading", name="My CertiFlow Card")).to_be_visible()
    card_preview = page.locator("#profile-card-preview")
    expect(card_preview).to_be_visible()
    expect(card_preview).to_have_js_property("naturalWidth", 1200, timeout=15_000)

    profile_link = page.locator("#public-profile-link")
    expect(profile_link).to_have_value(re.compile(r"/profile\.html\?u=[A-Za-z0-9_-]{12}"))
    profile_url = profile_link.input_value()

    with page.expect_download(timeout=15_000) as card_download:
        page.get_by_role("button", name="Download card (PNG)").click()
    card_file = tmp_path / card_download.value.suggested_filename
    card_download.value.save_as(card_file)
    assert card_file.is_file() and card_file.stat().st_size > 0

    with page.expect_download(timeout=15_000) as qr_download:
        page.get_by_role("button", name="Download QR only").click()
    qr_file = tmp_path / qr_download.value.suggested_filename
    qr_download.value.save_as(qr_file)
    assert qr_file.is_file() and qr_file.stat().st_size > 0

    page.goto(profile_url)
    expect(page.get_by_role("heading", name=FULL_NAME)).to_be_visible()
    expect(page.get_by_role("heading", name="Verified with issuer")).to_be_visible()
    expect(page.get_by_role("heading", name="Self-declared (not issuer-verified)")).to_be_visible()
    _assert_mobile_layout(page, viewport)

    page.goto(f"{FRONTEND_URL}/my-profile.html")
    page.get_by_role("button", name="Make profile private").click()
    expect(page.locator("#public-profile-alert")).to_contain_text("Your profile is private.")
    page.goto(profile_url)
    expect(page.get_by_role("heading", name="This profile is unavailable")).to_be_visible()

    page.goto(f"{FRONTEND_URL}/my-profile.html")
    page.get_by_role("button", name="Make profile public").click()
    expect(page.locator("#public-profile-alert")).to_contain_text("Your profile is public.")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Regenerate link").click()
    expect(profile_link).not_to_have_value(profile_url)
    new_profile_url = profile_link.input_value()
    page.evaluate("window.CertiFlowAuth.clearAuth()")
    page.goto(new_profile_url)
    expect(page.get_by_role("heading", name=FULL_NAME)).to_be_visible()
    _assert_mobile_layout(page, viewport)


@pytest.mark.parametrize("viewport", [(1280, 900), (390, 844)], ids=["desktop", "mobile"])
def test_public_profile_displays_issuer_verified_certificate(
    page: Page,
    certificate_pdf: Path,
    viewport: tuple[int, int],
) -> None:
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    _create_verified_certificate(page, certificate_pdf, _email())
    expect(page.locator("#authenticity-panel-badge")).to_contain_text(
        "Authentic",
        timeout=15_000,
    )

    page.goto(f"{FRONTEND_URL}/my-profile.html")
    profile_url = page.locator("#public-profile-link")
    expect(profile_url).to_have_value(re.compile(r"/profile\.html\?u="))
    page.goto(profile_url.input_value())
    expect(page.get_by_role("heading", name=FULL_NAME)).to_be_visible()
    expect(page.get_by_role("heading", name="Verified with issuer")).to_be_visible()
    expect(page.get_by_role("heading", name=CERTIFICATE_TITLE)).to_be_visible()
    expect(
        page.get_by_text(
            re.compile("Authentic — confirmed with Credly on")
        )
    ).to_be_visible()
    expect(page.get_by_role("link", name="View official record")).to_have_attribute(
        "href",
        "https://www.credly.com/badges/E2E-AUTHENTIC-001",
    )
    expect(page.locator(".public-certificate-thumbnail")).to_be_visible()
    _assert_mobile_layout(page, viewport)
