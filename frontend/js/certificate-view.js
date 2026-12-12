// Dedicated certificate-view.html controller.
document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth.requireAuth();
  if (!token) {
    return;
  }

  const sidebar = document.getElementById("dashboard-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const drawerToggle = document.getElementById("drawer-toggle");
  const profileMenu = document.getElementById("profile-menu");
  const profileMenuBtn = document.getElementById("profile-menu-btn");
  const profileDropdown = document.getElementById("profile-menu-dropdown");

  const certViewTitle = document.getElementById("cert-view-title");
  const certViewStatusBadge = document.getElementById("cert-view-status-badge");
  const certViewAuthenticityBadge = document.getElementById("cert-view-authenticity-badge");
  const certViewDownloadDetailsBtn = document.getElementById("cert-view-download-details-btn");
  const certViewAlert = document.getElementById("cert-view-alert");
  const certViewBackBtn = document.getElementById("cert-view-back-btn");
  const authenticityPanelBadge = document.getElementById("authenticity-panel-badge");
  const authenticityPanelAlert = document.getElementById("authenticity-panel-alert");
  const authenticitySummary = document.getElementById("authenticity-summary");
  const authenticityConfidence = document.getElementById("authenticity-confidence");
  const authenticityMethod = document.getElementById("authenticity-method");
  const authenticityIssuer = document.getElementById("authenticity-issuer");
  const authenticityCheckedAt = document.getElementById("authenticity-checked-at");
  const authenticityVerificationLink = document.getElementById("authenticity-verification-link");
  const authenticityComparisonBody = document.getElementById("authenticity-comparison-body");
  const authenticitySignals = document.getElementById("authenticity-signals");
  const authenticityDebugContent = document.getElementById("authenticity-debug-content");
  const authenticityVerifyForm = document.getElementById("authenticity-verify-form");
  const authenticityCredentialInput = document.getElementById("authenticity-credential-id");
  const authenticityUrlInput = document.getElementById("authenticity-verification-url");
  const authenticityVerifyButton = document.getElementById("authenticity-verify-btn");
  const authenticityHistory = document.getElementById("authenticity-history");
  const authenticityHistoryContent = document.getElementById("authenticity-history-content");

  const ALLOWED_SOURCES = {
    pending: { url: "pending-certificates.html", label: "Back to Pending Certificates" },
    rejected: { url: "rejected-certificates.html", label: "Back to Rejected Certificates" },
    verified: { url: "verified-certificates.html", label: "Back to Verified Certificates" },
    certificates: { url: "dashboard.html?section=certificates", label: "Back to Certificates" },
  };
  const fromParam = (new URLSearchParams(window.location.search).get("from") || "certificates").trim().toLowerCase();
  const sourceRoute = ALLOWED_SOURCES[fromParam] || ALLOWED_SOURCES.certificates;
  if (certViewBackBtn) {
    certViewBackBtn.href = sourceRoute.url;
    certViewBackBtn.textContent = sourceRoute.label;
  }
  const certViewLoading = document.getElementById("cert-view-loading");
  const certViewContent = document.getElementById("cert-view-content");
  const commonList = document.getElementById("cert-view-common-list");
  const additionalList = document.getElementById("cert-view-additional-list");

  const docAlert = document.getElementById("cert-view-doc-alert");
  const docLoading = document.getElementById("cert-view-doc-loading");
  const docBody = document.getElementById("cert-view-doc-body");
  const zoomBtn = document.getElementById("cert-view-zoom-btn");

  let activeCert = null;
  let activeDocUrl = null;
  let isDownloading = false;
  let authenticityHistoryLoaded = false;

  function setAlert(el, type, message) {
    if (!el) {
      return;
    }
    if (!message) {
      el.textContent = "";
      el.className = "alert hidden";
      return;
    }
    el.textContent = message;
    el.className = `alert alert-${type}`;
  }

  function setAuthenticityBadges(verdict) {
    window.CertiFlowAuthenticityUI.setAuthenticityBadge(certViewAuthenticityBadge, verdict);
    window.CertiFlowAuthenticityUI.setAuthenticityBadge(authenticityPanelBadge, verdict);
  }

  function displayValue(value) {
    if (value === null || value === undefined || value === "") {
      return "—";
    }
    if (typeof value === "object") {
      try {
        return JSON.stringify(value);
      } catch (_error) {
        return "—";
      }
    }
    return String(value);
  }

  function renderAuthenticityComparison(comparison) {
    authenticityComparisonBody.textContent = "";
    const entries = comparison && typeof comparison === "object"
      ? Object.entries(comparison)
      : [];
    if (entries.length === 0) {
      const emptyRow = document.createElement("tr");
      const emptyCell = document.createElement("td");
      emptyCell.colSpan = 4;
      emptyCell.textContent = "No issuer comparison is available yet.";
      emptyRow.appendChild(emptyCell);
      authenticityComparisonBody.appendChild(emptyRow);
      return;
    }

    entries.forEach(([field, item]) => {
      const row = document.createElement("tr");
      const nameCell = document.createElement("th");
      nameCell.scope = "row";
      nameCell.textContent = formatDetailLabel(field);
      row.appendChild(nameCell);

      ["certificate_value", "issuer_value"].forEach((key) => {
        const cell = document.createElement("td");
        cell.textContent = displayValue(item && item[key]);
        row.appendChild(cell);
      });

      const resultCell = document.createElement("td");
      const level = String((item && (item.match_level || item.level)) || "missing").toLowerCase();
      const result = document.createElement("span");
      result.className = `authenticity-match authenticity-match-${level.replace(/[^a-z_]/g, "")}`;
      result.textContent = formatDetailLabel(level);
      resultCell.appendChild(result);
      row.appendChild(resultCell);
      authenticityComparisonBody.appendChild(row);
    });
  }

  function renderAuthenticitySignals(signals) {
    authenticitySignals.textContent = "";
    const safeSignals = Array.isArray(signals) ? signals : [];
    const groups = [
      { severity: "critical", icon: "🚨", label: "Critical" },
      { severity: "warning", icon: "⚠️", label: "Warnings" },
      { severity: "info", icon: "ℹ️", label: "Information" },
    ];
    let renderedCount = 0;

    groups.forEach((group) => {
      const matching = safeSignals.filter(
        (signal) => String(signal && signal.severity).toLowerCase() === group.severity
      );
      if (matching.length === 0) {
        return;
      }
      const section = document.createElement("section");
      section.className = `authenticity-signal-group authenticity-signal-${group.severity}`;
      const heading = document.createElement("h5");
      heading.textContent = `${group.icon} ${group.label}`;
      section.appendChild(heading);
      const list = document.createElement("ul");
      matching.forEach((signal) => {
        const item = document.createElement("li");
        item.textContent = displayValue(signal && signal.message);
        list.appendChild(item);
      });
      section.appendChild(list);
      authenticitySignals.appendChild(section);
      renderedCount += matching.length;
    });

    if (renderedCount === 0) {
      const empty = document.createElement("p");
      empty.className = "authenticity-empty";
      empty.textContent = "No signals recorded.";
      authenticitySignals.appendChild(empty);
    }
  }

  function renderAuthenticityCheck(check) {
    const displayedVerdict = ["queued", "running"].includes(check.status)
      ? check.status
      : check.verdict || check.status;
    setAuthenticityBadges(displayedVerdict);
    authenticitySummary.textContent = check.status === "failed"
      ? `Check failed: ${check.error || check.summary || "Unknown error."}`
      : check.summary || "No summary is available.";

    const confidence = Number(check.confidence);
    authenticityConfidence.textContent = Number.isFinite(confidence)
      ? `${Math.round(confidence * 100)}%`
      : "—";
    authenticityMethod.textContent = check.method
      ? String(check.method).replace(/_/g, " ")
      : "—";
    const record = check.issuer_record && typeof check.issuer_record === "object"
      ? check.issuer_record
      : {};
    authenticityIssuer.textContent =
      displayValue(record.issuer_org || check.issuer_key || "—");

    if (check.checked_at) {
      const parsedDate = new Date(check.checked_at);
      authenticityCheckedAt.textContent = Number.isNaN(parsedDate.getTime())
        ? displayValue(check.checked_at)
        : parsedDate.toLocaleString();
    } else {
      authenticityCheckedAt.textContent = "—";
    }

    const verificationUrl = check.verification_url;
    if (window.CertiFlowAuthenticityUI.isAllowedVerificationUrl(verificationUrl)) {
      authenticityVerificationLink.href = new URL(verificationUrl).toString();
      authenticityVerificationLink.classList.remove("hidden");
    } else {
      authenticityVerificationLink.removeAttribute("href");
      authenticityVerificationLink.classList.add("hidden");
    }

    renderAuthenticityComparison(check.field_comparison);
    renderAuthenticitySignals(check.signals);
    renderAuthenticityDebug(check.debug_details);
    if (check.status === "failed" && check.error) {
      setAlert(authenticityPanelAlert, "error", check.error);
    } else {
      setAlert(authenticityPanelAlert, "", "");
    }
  }

  function renderAuthenticityDebug(debugDetails) {
    if (!authenticityDebugContent) {
      return;
    }
    authenticityDebugContent.textContent = "";
    const details = debugDetails && typeof debugDetails === "object"
      ? debugDetails
      : {};

    function appendValue(label, value, parent = authenticityDebugContent) {
      const row = document.createElement("p");
      const key = document.createElement("strong");
      key.textContent = `${label}: `;
      const content = document.createElement("span");
      content.textContent = displayValue(value);
      row.append(key, content);
      parent.appendChild(row);
    }

    appendValue("Adapter", details.adapter || "No adapter selected");
    appendValue("Credential ID source", details.credential_id_source || "Not recorded");
    appendValue("Verification URL source", details.verification_url_source || "Not recorded");

    const fetches = Array.isArray(details.fetches) ? details.fetches : [];
    if (fetches.length === 0) {
      appendValue("HTTP requests", "No issuer request was recorded");
    } else {
      fetches.forEach((fetch, index) => {
        const section = document.createElement("section");
        section.className = "authenticity-history-item";
        const heading = document.createElement("h5");
        heading.textContent = `Issuer request ${index + 1}`;
        section.appendChild(heading);
        appendValue("Requested URL", fetch && fetch.requested_url, section);
        appendValue("Final URL", fetch && fetch.final_url, section);
        appendValue("HTTP status", fetch && fetch.http_status, section);
        if (fetch && fetch.error) {
          appendValue("Fetch error", fetch.error, section);
        }
        authenticityDebugContent.appendChild(section);
      });
    }

    const issuerFields = details.issuer_fields && typeof details.issuer_fields === "object"
      ? details.issuer_fields
      : {};
    appendValue("Issuer fields", Object.keys(issuerFields).length
      ? Object.entries(issuerFields)
        .map(([key, value]) => `${formatDetailLabel(key)}: ${displayValue(value)}`)
        .join(" | ")
      : "None found");

    const comparisons = details.comparisons && typeof details.comparisons === "object"
      ? details.comparisons
      : {};
    Object.entries(comparisons).forEach(([field, result]) => {
      const score = Number(result && result.score);
      const scoreText = Number.isFinite(score) ? score.toFixed(3) : "—";
      appendValue(
        `${formatDetailLabel(field)} comparison`,
        `${displayValue(result && result.match_level)} (score ${scoreText})`
      );
    });
  }

  function sleep(milliseconds) {
    return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
  }

  async function pollAuthenticity(check) {
    let current = check;
    const deadline = Date.now() + 60000;
    while (current && ["queued", "running"].includes(current.status) && Date.now() < deadline) {
      await sleep(Math.min(3000, deadline - Date.now()));
      if (Date.now() >= deadline) {
        break;
      }
      const controller = new AbortController();
      const timeout = window.setTimeout(
        () => controller.abort(),
        Math.max(1, deadline - Date.now())
      );
      try {
        current = await window.CertiFlowAPI.getAuthenticity(
          token,
          activeCert.id,
          { signal: controller.signal }
        );
        renderAuthenticityCheck(current);
      } catch (error) {
        if (controller.signal.aborted) {
          break;
        }
        if (handleUnauthorized(error)) {
          return null;
        }
        setAlert(authenticityPanelAlert, "error", error.message || "Unable to refresh authenticity status.");
        return null;
      } finally {
        window.clearTimeout(timeout);
      }
    }
    if (current && ["queued", "running"].includes(current.status)) {
      setAlert(authenticityPanelAlert, "info", "Still checking — refresh later.");
    }
    return current;
  }

  async function loadAuthenticity() {
    try {
      const check = await window.CertiFlowAPI.getAuthenticity(token, activeCert.id);
      renderAuthenticityCheck(check);
      if (check.status === "queued" || check.status === "running") {
        await pollAuthenticity(check);
      }
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      if (error.status === 404) {
        setAuthenticityBadges(activeCert.authenticity_verdict || "not_checked");
        authenticitySummary.textContent = "No authenticity check has been completed.";
        renderAuthenticityComparison(null);
        renderAuthenticitySignals([]);
        return;
      }
      setAlert(authenticityPanelAlert, "error", error.message || "Unable to load authenticity details.");
    }
  }

  if (authenticityVerifyForm) {
    authenticityVerifyForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const credentialId = authenticityCredentialInput.value.trim();
      const verificationUrl = authenticityUrlInput.value.trim();

      if (verificationUrl) {
        try {
          if (new URL(verificationUrl).protocol !== "https:") {
            throw new Error("Verification URL must use HTTPS.");
          }
        } catch (_error) {
          setAlert(authenticityPanelAlert, "error", "Enter a valid HTTPS verification URL.");
          authenticityUrlInput.focus();
          return;
        }
      }

      authenticityVerifyButton.disabled = true;
      authenticityVerifyButton.textContent = "Queueing…";
      setAlert(authenticityPanelAlert, "", "");
      try {
        const queued = await window.CertiFlowAPI.verifyAuthenticity(token, activeCert.id, {
          credential_id: credentialId || null,
          verification_url: verificationUrl || null,
        });
        authenticityHistoryLoaded = false;
        renderAuthenticityCheck(queued);
        await pollAuthenticity(queued);
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        setAlert(authenticityPanelAlert, "error", error.message || "Unable to queue authenticity verification.");
      } finally {
        authenticityVerifyButton.disabled = false;
        authenticityVerifyButton.textContent = "Re-verify";
      }
    });
  }

  if (authenticityHistory) {
    authenticityHistory.addEventListener("toggle", async () => {
      if (!authenticityHistory.open || authenticityHistoryLoaded) {
        return;
      }
      authenticityHistoryContent.textContent = "Loading history…";
      try {
        const history = await window.CertiFlowAPI.getAuthenticityHistory(token, activeCert.id);
        authenticityHistoryContent.textContent = "";
        authenticityHistoryLoaded = true;
        if (!Array.isArray(history) || history.length === 0) {
          const empty = document.createElement("p");
          empty.className = "authenticity-empty";
          empty.textContent = "No previous checks are recorded.";
          authenticityHistoryContent.appendChild(empty);
          return;
        }
        history.forEach((check) => {
          const item = document.createElement("article");
          item.className = "authenticity-history-item";
          const header = document.createElement("div");
          header.className = "authenticity-history-item-header";
          header.appendChild(window.CertiFlowAuthenticityUI.createAuthenticityBadge(check.verdict));
          const checked = document.createElement("time");
          checked.textContent = displayValue(check.checked_at);
          header.appendChild(checked);
          const summary = document.createElement("p");
          summary.textContent = check.status === "failed"
            ? `Check failed: ${check.error || check.summary || "Unknown error."}`
            : displayValue(check.summary);
          item.appendChild(header);
          item.appendChild(summary);
          authenticityHistoryContent.appendChild(item);
        });
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        authenticityHistoryContent.textContent = error.message || "Unable to load verification history.";
      }
    });
  }

  function handleUnauthorized(error) {
    if (error && error.status === 401) {
      window.CertiFlowAuth.clearAuthSession();
      window.location.replace("login.html");
      return true;
    }
    return false;
  }

  function formatDetailLabel(key) {
    return String(key)
      .replace(/_/g, " ")
      .replace(/\b\w/g, (ch) => ch.toUpperCase());
  }

  function statusBadgeClass(statusValue) {
    const normalized = (statusValue || "pending").toLowerCase();
    if (normalized === "verified") {
      return "badge badge-verified";
    }
    if (normalized === "rejected") {
      return "badge badge-rejected";
    }
    return "badge badge-pending";
  }

  function closeDrawer() {
    if (sidebar) {
      sidebar.classList.remove("open");
    }
    if (backdrop) {
      backdrop.classList.remove("open");
    }
    if (drawerToggle) {
      drawerToggle.setAttribute("aria-expanded", "false");
    }
  }

  if (drawerToggle) {
    drawerToggle.addEventListener("click", () => {
      const isOpen = sidebar && sidebar.classList.contains("open");
      if (isOpen) {
        closeDrawer();
      } else {
        if (sidebar) {
          sidebar.classList.add("open");
        }
        if (backdrop) {
          backdrop.classList.add("open");
        }
        drawerToggle.setAttribute("aria-expanded", "true");
      }
    });
  }
  if (backdrop) {
    backdrop.addEventListener("click", closeDrawer);
  }

  function closeProfileMenu() {
    if (profileDropdown) {
      profileDropdown.classList.add("hidden");
    }
    if (profileMenuBtn) {
      profileMenuBtn.setAttribute("aria-expanded", "false");
    }
  }

  if (profileMenuBtn) {
    profileMenuBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      const willOpen = profileDropdown.classList.contains("hidden");
      profileDropdown.classList.toggle("hidden", !willOpen);
      profileMenuBtn.setAttribute("aria-expanded", String(willOpen));
    });
  }

  document.addEventListener("click", (event) => {
    if (profileMenu && !profileMenu.contains(event.target)) {
      closeProfileMenu();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeProfileMenu();
    }
  });

  document.querySelectorAll("[data-logout-btn]").forEach((btn) => {
    btn.addEventListener("click", () => window.CertiFlowAuth.logout());
  });

  function renderUser(user) {
    document.querySelectorAll("[data-user-name]").forEach((el) => {
      el.textContent = user.full_name || "CertiFlow User";
    });
    document.querySelectorAll("[data-user-email]").forEach((el) => {
      el.textContent = user.email || "";
    });
    const parts = (user.full_name || "U").trim().split(/\s+/).filter(Boolean);
    const initials =
      parts.length >= 2
        ? `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase()
        : (parts[0] ? parts[0].slice(0, 2) : "U").toUpperCase();
    document.querySelectorAll("[data-user-initials]").forEach((el) => {
      el.textContent = initials;
    });
  }

  function addDetailRow(container, label, value) {
    const item = document.createElement("div");
    item.className = "detail-item";

    const keyEl = document.createElement("span");
    keyEl.className = "detail-key";
    keyEl.textContent = label;

    const valEl = document.createElement("span");
    valEl.className = "detail-val";
    const text = value !== null && value !== undefined ? String(value).trim() : "";
    valEl.textContent = text || "Not Available";

    item.appendChild(keyEl);
    item.appendChild(valEl);
    container.appendChild(item);
  }

  function buildDownloadFilename(cert, contentType) {
    const rawName = (cert && (cert.filename || cert.certificate_title)) || "";
    const extMatch = rawName.match(/\.(pdf|jpg|jpeg|png)$/i);
    let ext = extMatch ? `.${extMatch[1].toLowerCase()}` : "";
    if (!ext) {
      if (contentType.includes("pdf")) {
        ext = ".pdf";
      } else if (contentType.includes("png")) {
        ext = ".png";
      } else if (contentType.includes("jpeg") || contentType.includes("jpg")) {
        ext = ".jpg";
      }
    }

    const baseRaw = (cert && (cert.certificate_title || cert.filename)) || "certificate";
    const withoutExt = baseRaw.replace(/\.(pdf|jpg|jpeg|png)$/i, "");
    const sanitized = withoutExt
      .replace(/[<>:"/\\|?*\x00-\x1F]+/g, "_")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/^\.+|\.+$/g, "");

    return `${(sanitized || "certificate").slice(0, 120)}${ext}`;
  }

  function escapePdfText(value) {
    return String(value || "")
      .replace(/[^\x20-\x7E]/g, " ")
      .replace(/\\/g, "\\\\")
      .replace(/\(/g, "\\(")
      .replace(/\)/g, "\\)");
  }

  function wrapPdfText(text, maxChars) {
    const raw = String(text || "Not Available").trim() || "Not Available";
    const words = raw.split(/\s+/);
    const lines = [];
    let current = "";
    words.forEach((word) => {
      if (!current) {
        current = word;
      } else if ((current + " " + word).length <= maxChars) {
        current += " " + word;
      } else {
        lines.push(current);
        current = word;
      }
    });
    if (current) {
      lines.push(current);
    }
    return lines.length ? lines : ["Not Available"];
  }

  function buildDetailsPdfFilename(cert) {
    const rawTitle = (cert && (cert.certificate_title || cert.person_name)) || "certificate-details";
    const safeTitle = String(rawTitle)
      .replace(/[<>:"/\\|?*\x00-\x1F]/g, " ")
      .trim()
      .replace(/\s+/g, "-")
      .replace(/-+/g, "-")
      .slice(0, 80) || "certificate-details";
    return `${safeTitle}-details.pdf`;
  }

  function buildDetailsPdfBlob(cert) {
    const pageW = 612;
    const pageH = 792;
    const marginX = 48;
    const contentW = pageW - marginX * 2;
    const rows = [
      ["Person Name", cert.person_name || "Not Available"],
      ["Certificate Title", cert.certificate_title || "Not Available"],
      ["Organizer", cert.organizer || "Not Available"],
      ["Start Date", cert.start_date || "Not Available"],
      ["End Date", cert.end_date || "Not Available"],
      ["Duration", cert.duration || "Not Available"],
      ["Category", cert.category || "Not Available"],
      ["Verification Status", cert.verification_status || "Not Available"],
    ];

    const additional = cert.additional_details && typeof cert.additional_details === "object"
      ? Object.entries(cert.additional_details)
      : [];
    additional.forEach(([key, val]) => {
      const displayVal = Array.isArray(val)
        ? (val.length ? val.join(", ") : "Not Available")
        : (val !== null && val !== undefined && String(val).trim() ? String(val).trim() : "Not Available");
      rows.push([formatDetailLabel(key), displayVal]);
    });

    const pages = [];
    let ops = [];

    function startPage(isFirst) {
      ops = [];
      // Light blue-grey background (#F4F6FA)
      ops.push("0.957 0.965 0.980 rg");
      ops.push(`0 0 ${pageW} ${pageH} re f`);
      // Dark Navy header bar (#101B35)
      ops.push("0.063 0.106 0.208 rg");
      ops.push(`0 ${pageH - 76} ${pageW} 76 re f`);
      // Header text (White + Warm Yellow subtitle)
      ops.push("BT /F2 18 Tf 1 1 1 rg");
      ops.push(`1 0 0 1 ${marginX} ${pageH - 40} Tm (CertiFlow Certificate Details) Tj ET`);
      ops.push("BT /F1 10 Tf 0.961 0.784 0.298 rg");
      const subtitle = isFirst
        ? "Official Extracted Certificate Summary"
        : "Certificate Summary (Continued)";
      ops.push(`1 0 0 1 ${marginX} ${pageH - 58} Tm (${escapePdfText(subtitle)}) Tj ET`);
      // Card container
      ops.push("1 1 1 rg");
      ops.push(`${marginX} 48 ${contentW} ${pageH - 144} re f`);
      ops.push("0.88 0.84 0.78 RG 1 w");
      ops.push(`${marginX} 48 ${contentW} ${pageH - 144} re S`);
      return pageH - 122;
    }

    let y = startPage(true);

    rows.forEach(([label, value]) => {
      const wrapped = wrapPdfText(value, 58);
      const blockHeight = 16 + wrapped.length * 14 + 10;
      if (y - blockHeight < 64) {
        pages.push(ops.join("\n"));
        y = startPage(false);
      }
      // Label in muted brown (#7A6A5C)
      ops.push("BT /F2 9 Tf 0.478 0.416 0.361 rg");
      ops.push(`1 0 0 1 ${marginX + 18} ${y} Tm (${escapePdfText(String(label).toUpperCase())}) Tj ET`);
      y -= 15;
      // Value in dark brown (#493A2D)
      wrapped.forEach((line) => {
        ops.push("BT /F1 11 Tf 0.286 0.227 0.176 rg");
        ops.push(`1 0 0 1 ${marginX + 18} ${y} Tm (${escapePdfText(line)}) Tj ET`);
        y -= 14;
      });
      // Divider line
      ops.push("0.92 0.89 0.85 RG 0.5 w");
      ops.push(`${marginX + 18} ${y + 4} m ${pageW - marginX - 18} ${y + 4} l S`);
      y -= 12;
    });

    pages.push(ops.join("\n"));

    // Assemble PDF objects
    const objects = [];
    const addObj = (body) => {
      objects.push(body);
      return objects.length;
    };

    const fontRegularId = addObj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
    const fontBoldId = addObj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>");
    const pagesId = addObj("");
    const pageIds = [];

    pages.forEach((streamContent) => {
      const contentId = addObj(`<< /Length ${streamContent.length} >>\nstream\n${streamContent}\nendstream`);
      const pageId = addObj(
        `<< /Type /Page /Parent ${pagesId} 0 R /MediaBox [0 0 ${pageW} ${pageH}] ` +
        `/Resources << /Font << /F1 ${fontRegularId} 0 R /F2 ${fontBoldId} 0 R >> >> ` +
        `/Contents ${contentId} 0 R >>`
      );
      pageIds.push(pageId);
    });

    objects[pagesId - 1] = `<< /Type /Pages /Kids [${pageIds.map((id) => `${id} 0 R`).join(" ")}] /Count ${pageIds.length} >>`;
    const catalogId = addObj(`<< /Type /Catalog /Pages ${pagesId} 0 R >>`);

    let pdf = "%PDF-1.4\n";
    const offsets = [0];
    objects.forEach((obj, idx) => {
      offsets.push(pdf.length);
      pdf += `${idx + 1} 0 obj\n${obj}\nendobj\n`;
    });

    const xrefOffset = pdf.length;
    pdf += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
    for (let i = 1; i <= objects.length; i++) {
      pdf += `${String(offsets[i]).padStart(10, "0")} 00000 n \n`;
    }
    pdf += `trailer\n<< /Size ${objects.length + 1} /Root ${catalogId} 0 R >>\nstartxref\n${xrefOffset}\n%%EOF`;

    return new Blob([pdf], { type: "application/pdf" });
  }

  if (certViewDownloadDetailsBtn) {
    certViewDownloadDetailsBtn.addEventListener("click", () => {
      if (!activeCert || isDownloading) {
        return;
      }
      isDownloading = true;
      certViewDownloadDetailsBtn.disabled = true;
      certViewDownloadDetailsBtn.textContent = "Generating PDF...";
      setAlert(certViewAlert, "", "");

      try {
        const pdfBlob = buildDetailsPdfBlob(activeCert);
        const downloadUrl = URL.createObjectURL(pdfBlob);
        const link = document.createElement("a");
        link.href = downloadUrl;
        link.download = buildDetailsPdfFilename(activeCert);
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(downloadUrl), 1000);
      } catch (error) {
        setAlert(certViewAlert, "error", error.message || "Failed to generate certificate details PDF.");
      } finally {
        isDownloading = false;
        certViewDownloadDetailsBtn.disabled = false;
        certViewDownloadDetailsBtn.textContent = "Download Details";
      }
    });
  }

  const rawId = (new URLSearchParams(window.location.search).get("id") || "").trim();
  const certId = Number(rawId);
  if (!rawId || !Number.isInteger(certId) || certId <= 0) {
    certViewLoading.classList.add("hidden");
    setAlert(
      certViewAlert,
      "error",
      "Invalid or missing certificate ID. Use Back to Certificates to select a certificate."
    );
    return;
  }

  const cachedUser = window.CertiFlowAuth.getStoredUser();
  if (cachedUser) {
    renderUser(cachedUser);
  }
  try {
    const freshUser = await window.CertiFlowAPI.fetchCurrentUser(token);
    window.CertiFlowAuth.setStoredUser(freshUser);
    renderUser(freshUser);
  } catch (error) {
    if (handleUnauthorized(error)) {
      return;
    }
  }

  try {
    const detailsRes = await fetch(
      `${window.CertiFlowConfig.API_BASE_URL}/api/certificates/${encodeURIComponent(certId)}/details`,
      { headers: { Authorization: `Bearer ${token}` } }
    );
    if (!detailsRes.ok) {
      let errDetail = "Unable to load certificate details.";
      try {
        const errBody = await detailsRes.json();
        if (errBody && errBody.detail) errDetail = errBody.detail;
      } catch (_e) {}
      const err = new Error(errDetail);
      err.status = detailsRes.status;
      throw err;
    }
    const cert = await detailsRes.json();
    activeCert = cert;

    certViewTitle.textContent = cert.custom_display_name || cert.certificate_title || cert.filename || "Certificate Details";
    document.title = `${certViewTitle.textContent} — CertiFlow`;
    const statusText = cert.verification_status || "pending";
    certViewStatusBadge.className = statusBadgeClass(statusText);
    certViewStatusBadge.textContent = statusText;
    setAuthenticityBadges(cert.authenticity_verdict || "not_checked");
    authenticityCredentialInput.value = cert.credential_id || "";
    authenticityUrlInput.value = cert.verification_url || "";
    if (certViewDownloadDetailsBtn) {
      certViewDownloadDetailsBtn.classList.remove("hidden");
    }

    commonList.textContent = "";
    addDetailRow(commonList, "Person Name", cert.person_name);
    addDetailRow(commonList, "Certificate Title", cert.certificate_title);
    addDetailRow(commonList, "Organizer / Issuing Organization", cert.organizer);
    addDetailRow(commonList, "Start Date", cert.start_date);
    addDetailRow(commonList, "End Date", cert.end_date);
    addDetailRow(commonList, "Duration", cert.duration);
    addDetailRow(commonList, "Category", cert.category);
    addDetailRow(commonList, "Verification Status", cert.verification_status);

    additionalList.textContent = "";
    const extraEntries =
      cert.additional_details && typeof cert.additional_details === "object"
        ? Object.entries(cert.additional_details).filter(
            ([k, v]) => k && v !== null && v !== undefined && String(v).trim() !== ""
          )
        : [];
    if (extraEntries.length === 0) {
      addDetailRow(additionalList, "Additional Details", "Not Available");
    } else {
      extraEntries.forEach(([key, val]) => addDetailRow(additionalList, formatDetailLabel(key), val));
    }

    certViewLoading.classList.add("hidden");
    certViewContent.classList.remove("hidden");
    void loadAuthenticity();

    docLoading.classList.remove("hidden");
    try {
      const { blob, contentType } = await window.CertiFlowAPI.fetchCertificateBlob(
        token,
        cert.id,
        "file"
      );
      if (activeDocUrl) {
        window.URL.revokeObjectURL(activeDocUrl);
      }
      activeDocUrl = window.URL.createObjectURL(blob);
      docBody.textContent = "";

      if (contentType.includes("pdf")) {
        const frame = document.createElement("iframe");
        frame.className = "preview-media-pdf";
        frame.title = cert.certificate_title || "PDF Certificate";
        frame.src = activeDocUrl;
        docBody.appendChild(frame);
      } else {
        const img = document.createElement("img");
        img.className = "preview-media-img";
        img.alt = cert.certificate_title || "Certificate document";
        img.src = activeDocUrl;
        docBody.appendChild(img);

        if (zoomBtn) {
          zoomBtn.classList.remove("hidden");
          zoomBtn.addEventListener("click", () => {
            const zoomed = img.classList.toggle("zoomed");
            zoomBtn.textContent = zoomed ? "Zoom Out" : "Zoom In";
          });
        }
      }
      docBody.classList.remove("hidden");
    } catch (docError) {
      if (handleUnauthorized(docError)) {
        return;
      }
      setAlert(docAlert, "error", docError.message || "Original certificate file is unavailable.");
    } finally {
      docLoading.classList.add("hidden");
    }
  } catch (error) {
    certViewLoading.classList.add("hidden");
    if (handleUnauthorized(error)) {
      return;
    }
    setAlert(certViewAlert, "error", error.message || "Unable to load certificate details.");
  }
});

