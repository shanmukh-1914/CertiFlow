"""Conservative parsers for known certificate issuer verification pages."""

import json
import re
from collections.abc import Iterable
from typing import ClassVar
from urllib.parse import quote, urlsplit

from bs4 import BeautifulSoup

from backend.services.authenticity.issuers.base import (
    FetchFunction,
    IssuerAdapter,
    IssuerRecord,
    IssuerUnavailableError,
)

_NOT_FOUND = re.compile(
    r"\b(?:not found|does not exist|doesn't exist|"
    r"(?:invalid|not valid)\s+(?:credential|certificate|badge)|"
    r"(?:credential|certificate|badge)\s+(?:is\s+)?(?:invalid|not valid)|"
    r"no\s+(?:such\s+)?(?:credential|certificate|badge)|"
    r"sorry you dont have a certificate)\b",
    re.IGNORECASE,
)
_CAPTCHA = re.compile(
    r"\b(?:captcha|verify you are human|unusual traffic|security challenge)\b|cf-chl-",
    re.IGNORECASE,
)
_GENERIC_TITLES = {
    "certificate of completion",
    "credential verification",
    "verify a credential",
    "credly",
}


def _text(value: object) -> str | None:
    if isinstance(value, str):
        result = value.strip()
        return result or None
    if isinstance(value, dict):
        for key in ("name", "value", "@value", "label"):
            result = _text(value.get(key))
            if result:
                return result
    if isinstance(value, list):
        for entry in value:
            result = _text(entry)
            if result:
                return result
    return None


def _first(mapping: dict[str, object], *keys: str) -> str | None:
    for key in keys:
        result = _text(mapping.get(key))
        if result:
            return result
    return None


def _value_by_label(text: str, labels: Iterable[str]) -> str | None:
    for label in labels:
        match = re.search(
            rf"(?:^|\s){re.escape(label)}\s*[:\-]\s*([^\n|]+)",
            text,
            flags=re.IGNORECASE,
        )
        if match:
            return match.group(1).strip(" .")
    return None


def _jsonld_documents(soup: BeautifulSoup) -> list[object]:
    documents: list[object] = []
    for tag in soup.select('script[type="application/ld+json"]'):
        content = tag.string or tag.get_text()
        if not content:
            continue
        try:
            documents.append(json.loads(content))
        except (json.JSONDecodeError, TypeError):
            continue
    return documents


def _types(value: object) -> set[str]:
    raw_types = value.get("@type", value.get("type")) if isinstance(value, dict) else None
    if isinstance(raw_types, str):
        return {raw_types.rsplit("/", maxsplit=1)[-1].rsplit("#", maxsplit=1)[-1]}
    if isinstance(raw_types, list):
        return {
            entry.rsplit("/", maxsplit=1)[-1].rsplit("#", maxsplit=1)[-1]
            for entry in raw_types
            if isinstance(entry, str)
        }
    return set()


def parse_open_badge(value: object, source_url: str | None) -> IssuerRecord | None:
    """Map Open Badges 2.x assertions and 3.x credentials to common fields."""
    if isinstance(value, list):
        for item in value:
            record = parse_open_badge(item, source_url)
            if record:
                return record
        return None
    if not isinstance(value, dict):
        return None

    credential_types = _types(value)
    badge = value.get("badge")
    subject = value.get("credentialSubject")
    if not credential_types.intersection(
        {"Assertion", "AssertionCredential", "OpenBadgeCredential", "AchievementCredential"}
    ):
        return None

    if isinstance(badge, dict):
        achievement = badge
        issuer = badge.get("issuer", value.get("issuer"))
    else:
        subject_dict = subject if isinstance(subject, dict) else {}
        achievement_value = subject_dict.get("achievement")
        achievement = achievement_value if isinstance(achievement_value, dict) else {}
        issuer = value.get("issuer")

    issuer_dict = issuer if isinstance(issuer, dict) else {}
    subject_dict = subject if isinstance(subject, dict) else {}
    recipient = value.get("recipient")
    recipient_dict = recipient if isinstance(recipient, dict) else {}
    issuer_name = _first(issuer_dict, "name", "legalName")
    title = _first(achievement, "name", "title")
    credential_id = _first(value, "id", "@id")
    if not credential_id:
        return None

    return IssuerRecord(
        found=True,
        holder_name=_first(subject_dict, "name") or _first(recipient_dict, "name"),
        title=title,
        issuer_org=issuer_name,
        issue_date=_first(value, "issuedOn", "issuanceDate", "validFrom"),
        expiry_date=_first(value, "expires", "expirationDate", "validUntil"),
        credential_id=credential_id,
        extra={
            "open_badge_types": sorted(credential_types),
            "proof_present": bool(value.get("proof") or value.get("verification")),
            "status_present": bool(value.get("credentialStatus")),
        },
        source_url=source_url,
        raw_excerpt=json.dumps(value, ensure_ascii=False, default=str)[:2000],
    )


class HtmlIssuerAdapter(IssuerAdapter):
    """Shared safe response handling and structured HTML parsing."""

    follow_official_iframe: ClassVar[bool] = False

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        urls = getattr(evidence, "urls", ())
        if any(self.matches_url(url) for url in urls if isinstance(url, str)):
            return True
        return self.display_name.casefold() in ocr_text.casefold()

    def _url(self, url_or_id: str) -> str | None:
        try:
            is_url = urlsplit(url_or_id).scheme.lower() in {"http", "https"}
        except ValueError:
            return None
        if is_url:
            return url_or_id if self.matches_url(url_or_id) else None
        return self.build_verification_url(url_or_id.strip())

    @staticmethod
    def _not_found_record(url: str, excerpt: str, credential_id: str | None) -> IssuerRecord:
        return IssuerRecord(
            found=False,
            credential_id=credential_id,
            extra={"method": "issuer_page"},
            source_url=url,
            raw_excerpt=excerpt,
        )

    def _fetch(
        self,
        url: str,
        fetch: FetchFunction,
        credential_id: str | None,
    ):
        from backend.services.authenticity.safe_fetch import FetchHTTPError, SafeFetchError

        try:
            response = fetch(url)
        except FetchHTTPError as exc:
            if exc.status == 404:
                return self._not_found_record(
                    exc.final_url or url,
                    "Issuer returned HTTP 404.",
                    credential_id,
                )
            raise IssuerUnavailableError("network_error", str(exc)) from exc
        except SafeFetchError as exc:
            raise IssuerUnavailableError("network_error", str(exc)) from exc

        if response.status == 404:
            return self._not_found_record(
                response.final_url,
                response.text or "Issuer returned HTTP 404.",
                credential_id,
            )
        if response.status >= 400:
            raise IssuerUnavailableError("http_error", f"Issuer returned HTTP {response.status}.")
        if not response.text:
            raise IssuerUnavailableError("empty_response")
        return response

    def _parse_html(self, html: str, source_url: str, credential_id: str | None) -> IssuerRecord:
        soup = BeautifulSoup(html, "html.parser")
        page_text = soup.get_text(" ", strip=True)
        excerpt = page_text or html

        if _CAPTCHA.search(page_text) or _CAPTCHA.search(html):
            raise IssuerUnavailableError("captcha")
        if _NOT_FOUND.search(page_text):
            return self._not_found_record(source_url, excerpt, credential_id)

        for document in _jsonld_documents(soup):
            record = parse_open_badge(document, source_url)
            if record:
                return record

        metadata: dict[str, str] = {}
        for tag in soup.find_all("meta"):
            key = tag.get("property") or tag.get("name") or tag.get("itemprop")
            content = tag.get("content")
            if isinstance(key, str) and isinstance(content, str):
                metadata[key.casefold()] = content.strip()

        og_title = metadata.get("og:title") or metadata.get("twitter:title")
        og_description = metadata.get("og:description") or metadata.get("description")
        labeled_title = _value_by_label(
            page_text,
            ("Course", "Credential", "Certificate", "Achievement"),
        )
        title = labeled_title
        holder_name = _value_by_label(page_text, ("Issued to", "Awarded to", "Earner", "Recipient", "Holder"))
        issuer_org = _value_by_label(page_text, ("Issued by", "Issuer", "Issuing organization"))
        credly_match = None

        if og_title:
            credly_match = re.fullmatch(
                r"(.+?)\s+was issued by\s+(.+?)\s+to\s+(.+?)\.?",
                og_title,
                flags=re.IGNORECASE,
            )
            if credly_match:
                title, issuer_org, holder_name = (part.strip() for part in credly_match.groups())
            elif og_title.casefold() not in _GENERIC_TITLES:
                title = title or og_title

        if self.key == "udemy" and not title:
            match = re.search(
                r"(?:certificate of completion|completed)\s*(?:for|:)\s*(.+?)(?:\||$)",
                page_text,
                flags=re.IGNORECASE,
            )
            if match:
                title = match.group(1).strip()

        record_id = credential_id or self._credential_id(source_url)
        if not any((labeled_title, holder_name, issuer_org, credly_match)):
            if self._is_js_shell(soup):
                raise IssuerUnavailableError("js_rendered")
            raise IssuerUnavailableError("unrecognized_response")

        return IssuerRecord(
            found=True,
            holder_name=holder_name,
            title=title,
            issuer_org=issuer_org or self.display_name,
            issue_date=_value_by_label(page_text, ("Issued", "Issue date", "Issued on", "Date issued")),
            expiry_date=_value_by_label(page_text, ("Expires", "Expiry date", "Valid until")),
            credential_id=record_id,
            extra={"metadata": metadata, "method": "issuer_page"},
            source_url=source_url,
            raw_excerpt=og_description or excerpt,
        )

    @staticmethod
    def _is_js_shell(soup: BeautifulSoup) -> bool:
        scripts = soup.find_all("script", src=True)
        empty_app = any(
            (soup.find(id=element_id) is not None)
            and not soup.find(id=element_id).get_text(strip=True)
            for element_id in ("app", "root", "app-root")
        )
        no_script_data = not _jsonld_documents(soup)
        return bool(scripts and empty_app and no_script_data)

    @staticmethod
    def _credential_id(url: str) -> str | None:
        path = urlsplit(url).path.rstrip("/")
        return path.rsplit("/", maxsplit=1)[-1] if path else None

    def lookup(self, url_or_id: str, fetch: FetchFunction) -> IssuerRecord | None:
        url = self._url(url_or_id)
        if not url:
            return None
        credential_id = None if url_or_id.startswith(("http://", "https://")) else url_or_id
        response = self._fetch(url, fetch, credential_id)
        if isinstance(response, IssuerRecord):
            return response

        if self.follow_official_iframe:
            soup = BeautifulSoup(response.text or "", "html.parser")
            frame = soup.find("iframe", src=True)
            frame_url = frame.get("src") if frame else None
            if isinstance(frame_url, str) and self.matches_url(frame_url):
                embedded = self._fetch(frame_url, fetch, credential_id)
                if isinstance(embedded, IssuerRecord):
                    return embedded
                response = embedded

        body = response.text or ""
        content_type = (response.content_type or "").casefold()
        if "json" in content_type or body.lstrip().startswith(("{", "[")):
            try:
                payload = json.loads(body)
            except json.JSONDecodeError as exc:
                raise IssuerUnavailableError("invalid_json") from exc
            record = parse_open_badge(payload, response.final_url)
            if record:
                record.extra["method"] = "issuer_api"
                return record
            raise IssuerUnavailableError("unrecognized_response")
        return self._parse_html(body, response.final_url, credential_id)


class CourseraAdapter(HtmlIssuerAdapter):
    key = "coursera"
    display_name = "Coursera"
    allowed_hosts = {"coursera.org", "www.coursera.org"}

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return super().matches_evidence(evidence, ocr_text) or bool(
            re.search(r"\b(?:coursera|verify code)\b", ocr_text, re.IGNORECASE)
        )

    def build_verification_url(self, credential_id: str) -> str | None:
        if not credential_id:
            return None
        # TODO verify against live page: current public share URLs redirect to a new route.
        return f"https://www.coursera.org/verify/{quote(credential_id, safe='')}"


class CredlyAdapter(HtmlIssuerAdapter):
    key = "credly"
    display_name = "Credly"
    allowed_hosts = {"credly.com", "www.credly.com"}

    def build_verification_url(self, credential_id: str) -> str | None:
        if not credential_id:
            return None
        return f"https://www.credly.com/badges/{quote(credential_id, safe='')}/public_url"

    @staticmethod
    def _credential_id(url: str) -> str | None:
        match = re.search(r"/badges/([^/]+)", urlsplit(url).path, flags=re.IGNORECASE)
        return match.group(1) if match else None


class UdemyAdapter(HtmlIssuerAdapter):
    key = "udemy"
    display_name = "Udemy"
    allowed_hosts = {"udemy.com", "www.udemy.com"}

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return super().matches_evidence(evidence, ocr_text) or bool(
            re.search(r"\bUC-[A-Z0-9-]{4,}\b", ocr_text, re.IGNORECASE)
        )

    def build_verification_url(self, credential_id: str) -> str | None:
        if not credential_id:
            return None
        # TODO verify against live page: public certificate requests were blocked during inspection.
        return f"https://www.udemy.com/certificate/{quote(credential_id, safe='')}/"


class NptelAdapter(HtmlIssuerAdapter):
    key = "nptel"
    display_name = "NPTEL"
    allowed_hosts = {"nptel.ac.in", "www.nptel.ac.in", "archive.nptel.ac.in"}
    follow_official_iframe = True

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return super().matches_evidence(evidence, ocr_text) or "nptel" in ocr_text.casefold()

    def build_verification_url(self, credential_id: str) -> str | None:
        # TODO verify against live page: public verification is an iframe/form with no documented ID route.
        return None


class MicrosoftLearnAdapter(HtmlIssuerAdapter):
    key = "microsoft_learn"
    display_name = "Microsoft Learn"
    allowed_hosts = {"credentials.microsoft.com", "learn.microsoft.com"}

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return super().matches_evidence(evidence, ocr_text) or bool(
            re.search(r"\b(?:microsoft learn|microsoft certified|azure certification)\b", ocr_text, re.I)
        )

    def build_verification_url(self, credential_id: str) -> str | None:
        # TODO verify against live page: the official verification client is JavaScript-rendered.
        return None


class GoogleAdapter(HtmlIssuerAdapter):
    key = "google"
    display_name = "Google"
    allowed_hosts = {
        "skillshop.accredible.com",
        "google.accredible.com",
        "skillshop.withgoogle.com",
        "credly.com",
        "www.credly.com",
        "accredible.com",
        "www.accredible.com",
    }

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        if re.search(r"\bgoogle\s*(?:cloud|skillshop|certificate|certification)\b", ocr_text, re.I):
            return True
        google_hosts = {"skillshop.accredible.com", "google.accredible.com", "skillshop.withgoogle.com"}
        for url in getattr(evidence, "urls", ()):
            if not isinstance(url, str):
                continue
            try:
                hostname = (urlsplit(url).hostname or "").lower().rstrip(".")
            except ValueError:
                continue
            if hostname in google_hosts:
                return True
        return False

    def build_verification_url(self, credential_id: str) -> str | None:
        # TODO verify against live page: Google credentials are hosted by Credly or Accredible.
        return None


class AccredibleAdapter(HtmlIssuerAdapter):
    key = "accredible"
    display_name = "Accredible"
    allowed_hosts = {"accredible.com", "www.accredible.com", "verify.accredible.com"}

    def build_verification_url(self, credential_id: str) -> str | None:
        # TODO verify against live page: the public verification client is JavaScript-rendered.
        return None


class LinkedInLearningAdapter(HtmlIssuerAdapter):
    key = "linkedin_learning"
    display_name = "LinkedIn Learning"
    allowed_hosts = {"linkedin.com", "www.linkedin.com"}

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return super().matches_evidence(evidence, ocr_text) or "linkedin learning" in ocr_text.casefold()

    def build_verification_url(self, credential_id: str) -> str | None:
        # TODO verify against live page: only share URLs are documented, not an ID lookup endpoint.
        return None


class GenericOpenBadgesAdapter(HtmlIssuerAdapter):
    key = "open_badges"
    display_name = "Open Badges"
    allowed_hosts = {
        "coursera.org",
        "www.coursera.org",
        "credly.com",
        "www.credly.com",
        "udemy.com",
        "www.udemy.com",
        "nptel.ac.in",
        "www.nptel.ac.in",
        "archive.nptel.ac.in",
        "credentials.microsoft.com",
        "learn.microsoft.com",
        "skillshop.accredible.com",
        "google.accredible.com",
        "skillshop.withgoogle.com",
        "accredible.com",
        "www.accredible.com",
        "verify.accredible.com",
        "linkedin.com",
        "www.linkedin.com",
    }

    def matches_url(self, url: str) -> bool:
        if not super().matches_url(url):
            return False
        return urlsplit(url).path.casefold().endswith((".json", ".jsonld"))

    def matches_evidence(self, evidence: object, ocr_text: str) -> bool:
        return bool(re.search(r"\bopen badges?\b|\bverifiable credential\b", ocr_text, re.I))

    def build_verification_url(self, credential_id: str) -> str | None:
        return None


ISSUER_ADAPTERS: tuple[IssuerAdapter, ...] = (
    GoogleAdapter(),
    CourseraAdapter(),
    CredlyAdapter(),
    UdemyAdapter(),
    NptelAdapter(),
    MicrosoftLearnAdapter(),
    AccredibleAdapter(),
    LinkedInLearningAdapter(),
    GenericOpenBadgesAdapter(),
)
