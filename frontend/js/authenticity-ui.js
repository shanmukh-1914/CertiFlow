// Shared authenticity status and safe issuer-link helpers.
(function () {
  const VERDICTS = {
    authentic: { label: "Authentic ✓", className: "badge-authenticity-authentic" },
    mismatch: { label: "Details mismatch", className: "badge-authenticity-mismatch" },
    likely_fake: { label: "Likely fake", className: "badge-authenticity-fake" },
    suspicious: { label: "Suspicious", className: "badge-authenticity-suspicious" },
    unverifiable: { label: "Unverifiable", className: "badge-authenticity-unverifiable" },
    error: { label: "Check failed", className: "badge-authenticity-error" },
  };
  const IN_PROGRESS = new Set(["not_checked", "queued", "running"]);
  const ALLOWED_ISSUER_HOSTS = new Set([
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
  ]);

  function createAuthenticityBadge(verdict) {
    const badge = document.createElement("span");
    setAuthenticityBadge(badge, verdict);
    return badge;
  }

  function setAuthenticityBadge(element, verdict) {
    const normalized = String(verdict || "not_checked").toLowerCase();
    element.className = "badge authenticity-badge";
    element.textContent = "";
    element.removeAttribute("aria-label");

    if (IN_PROGRESS.has(normalized)) {
      element.classList.add("badge-authenticity-pending");
      element.setAttribute("aria-label", "Authenticity check in progress");
      const spinner = document.createElement("span");
      spinner.className = "authenticity-spinner";
      spinner.setAttribute("aria-hidden", "true");
      element.appendChild(spinner);
      element.appendChild(document.createTextNode("Checking…"));
      return;
    }

    const state = VERDICTS[normalized] || VERDICTS.error;
    element.classList.add(state.className);
    element.textContent = state.label;
  }

  function isAllowedVerificationUrl(value) {
    if (!value) {
      return false;
    }
    try {
      const parsed = new URL(value);
      return parsed.protocol === "https:" && ALLOWED_ISSUER_HOSTS.has(parsed.hostname.toLowerCase());
    } catch (_error) {
      return false;
    }
  }

  window.CertiFlowAuthenticityUI = {
    createAuthenticityBadge,
    setAuthenticityBadge,
    isAllowedVerificationUrl,
  };
})();
