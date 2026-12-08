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
  const certViewDownloadDetailsBtn = document.getElementById("cert-view-download-details-btn");
  const certViewAlert = document.getElementById("cert-view-alert");
  const certViewBackBtn = document.getElementById("cert-view-back-btn");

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

