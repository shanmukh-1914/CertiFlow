// Protected dashboard bootstrap, live /api/auth/me check, certificate upload & management.
document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth.requireAuth();
  if (!token) {
    return;
  }

  const MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024;
  const ALLOWED_EXTENSIONS = new Set([".pdf", ".jpg", ".jpeg", ".png"]);
  const ALLOWED_MIME_TYPES = new Set(["application/pdf", "image/jpeg", "image/png"]);

  const sidebar = document.getElementById("dashboard-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const drawerToggle = document.getElementById("drawer-toggle");
  const statusAlert = document.getElementById("dashboard-alert");
  const topbarTitle = document.getElementById("topbar-section-title");

  const dropzone = document.getElementById("upload-dropzone");
  const fileInput = document.getElementById("certificate-file-input");
  const browseFilesBtn = document.getElementById("browse-files-btn");
  const selectedQueueEl = document.getElementById("selected-files-queue");
  const uploadSubmitBtn = document.getElementById("upload-submit-btn");
  const clearQueueBtn = document.getElementById("clear-queue-btn");
  const uploadAlert = document.getElementById("cert-upload-alert");
  const progressWrap = document.getElementById("upload-progress-wrap");
  const progressFill = document.getElementById("upload-progress-fill");
  const progressPercent = document.getElementById("upload-progress-percent");
  const progressLabel = document.getElementById("upload-progress-label");

  const certListAlert = document.getElementById("cert-list-alert");
  const certListLoading = document.getElementById("cert-list-loading");
  const certEmptyState = document.getElementById("cert-empty-state");
  const certTableWrap = document.getElementById("cert-table-wrap");
  const certTableBody = document.getElementById("cert-table-body");
  const refreshCertsBtn = document.getElementById("refresh-certs-btn");

  const searchInput = document.getElementById("cert-search-input");
  const statusFilterSelect = document.getElementById("cert-status-filter");
  const categoryFilterSelect = document.getElementById("cert-category-filter");
  const sortOrderSelect = document.getElementById("cert-sort-order");
  const resetFiltersBtn = document.getElementById("cert-reset-filters-btn");

  const semanticSearchInput = document.getElementById("semantic-search-input");
  const semanticSearchBtn = document.getElementById("semantic-search-btn");
  const semanticClearBtn = document.getElementById("semantic-clear-btn");
  const semanticSearchAlert = document.getElementById("semantic-search-alert");
  const semanticSearchLoading = document.getElementById("semantic-search-loading");
  const semanticSearchEmpty = document.getElementById("semantic-search-empty");
  const semanticSearchResults = document.getElementById("semantic-search-results");

  const exportCsvBtn = document.getElementById("export-csv-btn");
  const exportXlsxBtn = document.getElementById("export-xlsx-btn");
  const exportPdfBtn = document.getElementById("export-pdf-btn");

  const statTotalEl = document.querySelector("[data-stat-total]");
  const statVerifiedEl = document.querySelector("[data-stat-verified]");
  const statPendingEl = document.querySelector("[data-stat-pending]");
  const statRejectedEl = document.querySelector("[data-stat-rejected]");
  const statCategoriesEl = document.querySelector("[data-stat-categories]");

  const categoriesGrid = document.getElementById("categories-grid");

  const reviewModal = document.getElementById("review-modal");
  const reviewModalClose = document.getElementById("review-modal-close");
  const reviewCancelBtn = document.getElementById("review-cancel-btn");
  const reviewExtractAiBtn = document.getElementById("review-extract-ai-btn");
  const reviewApproveBtn = document.getElementById("review-approve-btn");
  const reviewRejectBtn = document.getElementById("review-reject-btn");
  const reviewModalAlert = document.getElementById("review-modal-alert");
  const reviewModalFilename = document.getElementById("review-modal-filename");
  const reviewModalStatusBadge = document.getElementById("review-modal-status-badge");

  const reviewPersonNameInput = document.getElementById("review-person-name");
  const reviewTitleInput = document.getElementById("review-certificate-title");
  const reviewOrganizerInput = document.getElementById("review-organizer");
  const reviewStartDateInput = document.getElementById("review-start-date");
  const reviewEndDateInput = document.getElementById("review-end-date");
  const reviewDurationInput = document.getElementById("review-duration");
  const reviewCategorySelect = document.getElementById("review-category");
  const reviewAdditionalEmpty = document.getElementById("review-additional-details-empty");
  const reviewAdditionalList = document.getElementById("review-additional-details-list");

  let selectedFiles = [];
  let isUploading = false;
  let allCertificates = [];
  let isSemanticSearching = false;
  let isExporting = false;
  let activeReviewCertId = null;
  let isReviewBusy = false;

  const CATEGORY_DEFINITIONS = [
    { name: "FDP", icon: "\uD83C\uDF93" },
    { name: "Workshop", icon: "\uD83D\uDEE0" },
    { name: "Internship", icon: "\uD83D\uDCBC" },
    { name: "Webinar", icon: "\uD83D\uDCBB" },
    { name: "Conference", icon: "\uD83C\uDFDF" },
    { name: "Training", icon: "\uD83D\uDCD8" },
    { name: "Academic", icon: "\uD83C\uDFEB" },
    { name: "Professional Certification", icon: "\uD83D\uDCDC" },
    { name: "Achievement", icon: "\uD83C\uDFC6" },
    { name: "Participation", icon: "\uD83E\uDD1D" },
    { name: "Other", icon: "\uD83D\uDCC1" },
  ];

  const sectionTitles = {
    overview: "Dashboard Overview",
    certificates: "Certificates",
    categories: "Categories",
    profile: "Account & Security",
  };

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

  function openDrawer() {
    if (sidebar) {
      sidebar.classList.add("open");
    }
    if (backdrop) {
      backdrop.classList.add("open");
    }
    if (drawerToggle) {
      drawerToggle.setAttribute("aria-expanded", "true");
    }
  }

  if (drawerToggle) {
    drawerToggle.addEventListener("click", () => {
      if (sidebar && sidebar.classList.contains("open")) {
        closeDrawer();
      } else {
        openDrawer();
      }
    });
  }

  if (backdrop) {
    backdrop.addEventListener("click", closeDrawer);
  }

  if (sidebar) {
    sidebar.querySelectorAll("a.sidebar-link").forEach((link) => {
      link.addEventListener("click", closeDrawer);
    });
  }

  const navButtons = document.querySelectorAll("[data-section-target]");
  const sections = document.querySelectorAll("[data-section-panel]");

  function activateSection(sectionKey) {
    navButtons.forEach((btn) => {
      const active = btn.getAttribute("data-section-target") === sectionKey;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-current", active ? "page" : "false");
    });

    sections.forEach((panel) => {
      const match = panel.getAttribute("data-section-panel") === sectionKey;
      panel.classList.toggle("hidden", !match);
    });

    if (topbarTitle && sectionTitles[sectionKey]) {
      topbarTitle.textContent = sectionTitles[sectionKey];
    }

    closeDrawer();
  }

  navButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-section-target");
      if (target) {
        activateSection(target);
      }
    });
  });

  const initialSection = new URLSearchParams(window.location.search).get("section");
  if (initialSection && sectionTitles[initialSection]) {
    activateSection(initialSection);
  }

  document.querySelectorAll("[data-goto-section]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-goto-section");
      if (target) {
        activateSection(target);
      }
    });
  });

  document.querySelectorAll("[data-logout-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      window.CertiFlowAuth.logout();
    });
  });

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

  function formatBytes(bytes) {
    if (bytes < 1024) {
      return `${bytes} B`;
    }
    if (bytes < 1024 * 1024) {
      return `${(bytes / 1024).toFixed(1)} KB`;
    }
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatUploadDate(isoValue) {
    if (!isoValue) {
      return "—";
    }
    const parsed = new Date(isoValue);
    if (Number.isNaN(parsed.getTime())) {
      return "—";
    }
    return parsed.toLocaleString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function getFileExtension(filename) {
    const idx = filename.lastIndexOf(".");
    if (idx === -1) {
      return "";
    }
    return filename.slice(idx).toLowerCase();
  }

  function validateCandidateFile(file) {
    const ext = getFileExtension(file.name);
    if (!ALLOWED_EXTENSIONS.has(ext)) {
      return `"${file.name}" is not supported. Allowed types: PDF, JPG, JPEG, PNG.`;
    }
    if (file.type && !ALLOWED_MIME_TYPES.has(file.type.toLowerCase())) {
      return `"${file.name}" has an unsupported file MIME type (${file.type}).`;
    }
    if (file.size <= 0) {
      return `"${file.name}" is empty.`;
    }
    if (file.size > MAX_FILE_SIZE_BYTES) {
      return `"${file.name}" exceeds the 10 MB maximum file size limit.`;
    }
    return null;
  }

  function renderSelectedQueue() {
    if (!selectedQueueEl) {
      return;
    }
    selectedQueueEl.textContent = "";

    if (selectedFiles.length === 0) {
      selectedQueueEl.classList.add("hidden");
      uploadSubmitBtn.disabled = true;
      clearQueueBtn.classList.add("hidden");
      return;
    }

    selectedQueueEl.classList.remove("hidden");
    uploadSubmitBtn.disabled = isUploading;
    clearQueueBtn.classList.toggle("hidden", isUploading);

    selectedFiles.forEach((file, index) => {
      const item = document.createElement("div");
      item.className = "queue-item";

      const meta = document.createElement("div");
      meta.className = "queue-meta";

      const nameEl = document.createElement("span");
      nameEl.className = "queue-filename";
      nameEl.textContent = file.name;

      const sizeEl = document.createElement("span");
      sizeEl.className = "queue-size";
      sizeEl.textContent = formatBytes(file.size);

      meta.appendChild(nameEl);
      meta.appendChild(sizeEl);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "queue-remove-btn";
      removeBtn.textContent = "Remove";
      removeBtn.disabled = isUploading;
      removeBtn.addEventListener("click", () => {
        selectedFiles.splice(index, 1);
        renderSelectedQueue();
      });

      item.appendChild(meta);
      item.appendChild(removeBtn);
      selectedQueueEl.appendChild(item);
    });
  }

  function addFilesToQueue(fileList) {
    setAlert(uploadAlert, "", "");
    const errors = [];

    Array.from(fileList || []).forEach((file) => {
      const error = validateCandidateFile(file);
      if (error) {
        errors.push(error);
        return;
      }
      const alreadyQueued = selectedFiles.some(
        (existing) =>
          existing.name === file.name &&
          existing.size === file.size &&
          existing.lastModified === file.lastModified
      );
      if (!alreadyQueued) {
        selectedFiles.push(file);
      }
    });

    if (errors.length > 0) {
      setAlert(uploadAlert, "error", errors.join(" "));
    }

    renderSelectedQueue();
  }

  function updateProgress(percent, labelText) {
    if (!progressWrap || !progressFill || !progressPercent) {
      return;
    }
    const clamped = Math.max(0, Math.min(100, percent));
    progressFill.style.width = `${clamped}%`;
    progressPercent.textContent = `${clamped}%`;
    if (labelText && progressLabel) {
      progressLabel.textContent = labelText;
    }
    const track = progressWrap.querySelector("[role='progressbar']");
    if (track) {
      track.setAttribute("aria-valuenow", String(clamped));
    }
  }

  function renderStats(certificates) {
    const total = certificates.length;
    const verified = certificates.filter(
      (item) => (item.verification_status || "").toLowerCase() === "verified"
    ).length;
    const pending = certificates.filter(
      (item) => (item.verification_status || "").toLowerCase() === "pending"
    ).length;
    const rejected = certificates.filter(
      (item) => (item.verification_status || "").toLowerCase() === "rejected"
    ).length;
    const activeCategories = new Set(
      certificates
        .map((item) => (item.category || "").trim())
        .filter(Boolean)
    );

    if (statTotalEl) {
      statTotalEl.textContent = String(total);
    }
    if (statVerifiedEl) {
      statVerifiedEl.textContent = String(verified);
    }
    if (statPendingEl) {
      statPendingEl.textContent = String(pending);
    }
    if (statRejectedEl) {
      statRejectedEl.textContent = String(rejected);
    }
    if (statCategoriesEl) {
      statCategoriesEl.textContent = String(activeCategories.size);
    }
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

  function renderCertificatesTable(certificates) {
    certTableBody.textContent = "";

    if (!certificates || certificates.length === 0) {
      certTableWrap.classList.add("hidden");
      certEmptyState.classList.remove("hidden");
      return;
    }

    certEmptyState.classList.add("hidden");
    certTableWrap.classList.remove("hidden");

    certificates.forEach((cert) => {
      const row = document.createElement("tr");

      const nameCell = document.createElement("td");
      nameCell.className = "cert-filename-cell";
      nameCell.setAttribute("data-label", "Filename");
      nameCell.textContent = cert.custom_display_name || cert.filename || cert.certificate_title || "Certificate";

      const dateCell = document.createElement("td");
      dateCell.setAttribute("data-label", "Upload Date");
      dateCell.textContent = formatUploadDate(cert.created_at);

      const statusCell = document.createElement("td");
      statusCell.setAttribute("data-label", "Status");
      const badge = document.createElement("span");
      badge.className = statusBadgeClass(cert.verification_status);
      badge.textContent = cert.verification_status || "pending";
      statusCell.appendChild(badge);

      const actionCell = document.createElement("td");
      actionCell.setAttribute("data-label", "Action");
      const actionsWrap = document.createElement("div");
      actionsWrap.className = "table-actions";

      const certStatus = String(cert.verification_status || "pending").toLowerCase();

      const reviewSlot = document.createElement("span");
      reviewSlot.className = "action-slot";
      const reviewLink = document.createElement("a");
      reviewLink.href = `certificate-review.html?id=${encodeURIComponent(cert.id)}&from=certificates`;
      reviewLink.className = "btn btn-secondary btn-sm";
      reviewLink.textContent = "Review";
      reviewSlot.appendChild(reviewLink);

      const deleteSlot = document.createElement("span");
      deleteSlot.className = "action-slot";
      const deleteBtn = document.createElement("button");
      deleteBtn.type = "button";
      deleteBtn.className = "btn-danger-outline";
      deleteBtn.textContent = "Delete";
      deleteSlot.appendChild(deleteBtn);

      const viewSlot = document.createElement("span");
      viewSlot.className = "action-slot";
      if (certStatus === "verified") {
        const viewLink = document.createElement("a");
        viewLink.href = `certificate-view.html?id=${encodeURIComponent(cert.id)}&from=certificates`;
        viewLink.className = "btn btn-ghost btn-sm";
        viewLink.textContent = "View Details";
        viewSlot.appendChild(viewLink);
      } else {
        const viewBlockedBtn = document.createElement("button");
        viewBlockedBtn.type = "button";
        viewBlockedBtn.className = "btn btn-ghost btn-sm";
        viewBlockedBtn.textContent = "View Details";

        const notApprovedTip = document.createElement("span");
        notApprovedTip.className = "view-not-approved-tip hidden";
        notApprovedTip.textContent = "Not Approved Yet";

        let tipTimer = null;
        viewBlockedBtn.addEventListener("click", () => {
          document.querySelectorAll(".view-not-approved-tip").forEach((el) => {
            if (el !== notApprovedTip) el.classList.add("hidden");
          });
          notApprovedTip.classList.remove("hidden");
          if (tipTimer) window.clearTimeout(tipTimer);
          tipTimer = window.setTimeout(() => {
            notApprovedTip.classList.add("hidden");
          }, 2500);
        });
        viewSlot.appendChild(viewBlockedBtn);
        viewSlot.appendChild(notApprovedTip);
      }

      const confirmBox = document.createElement("div");
      confirmBox.className = "delete-confirm-popover hidden";

      const confirmMsg = document.createElement("span");
      confirmMsg.style.fontSize = "0.8rem";
      confirmMsg.textContent = "Are you sure you want to delete this certificate?";

      const cancelDelBtn = document.createElement("button");
      cancelDelBtn.type = "button";
      cancelDelBtn.className = "btn btn-secondary btn-sm";
      cancelDelBtn.textContent = "Cancel";

      const yesDelBtn = document.createElement("button");
      yesDelBtn.type = "button";
      yesDelBtn.className = "btn-danger-outline";
      yesDelBtn.textContent = "Yes, Delete";

      confirmBox.appendChild(confirmMsg);
      confirmBox.appendChild(cancelDelBtn);
      confirmBox.appendChild(yesDelBtn);

      deleteBtn.addEventListener("click", () => {
        confirmBox.classList.remove("hidden");
        deleteBtn.classList.add("hidden");
      });

      cancelDelBtn.addEventListener("click", () => {
        confirmBox.classList.add("hidden");
        deleteBtn.classList.remove("hidden");
      });

      yesDelBtn.addEventListener("click", async () => {
        const displayName = cert.filename || cert.certificate_title || "this certificate";
        yesDelBtn.disabled = true;
        cancelDelBtn.disabled = true;
        yesDelBtn.textContent = "Deleting...";
        setAlert(certListAlert, "", "");

        try {
          await window.CertiFlowAPI.deleteCertificate(token, cert.id);
          setAlert(certListAlert, "success", `Deleted "${displayName}".`);
          await loadCertificates();
        } catch (error) {
          if (handleUnauthorized(error)) {
            return;
          }
          setAlert(certListAlert, "error", error.message || "Failed to delete certificate.");
          yesDelBtn.disabled = false;
          cancelDelBtn.disabled = false;
          yesDelBtn.textContent = "Yes, Delete";
        }
      });

      actionsWrap.appendChild(reviewSlot);
      actionsWrap.appendChild(deleteSlot);
      actionsWrap.appendChild(viewSlot);
      actionCell.appendChild(actionsWrap);
      actionCell.appendChild(confirmBox);

      row.appendChild(nameCell);
      row.appendChild(dateCell);
      row.appendChild(statusCell);
      row.appendChild(actionCell);
      certTableBody.appendChild(row);
    });
  }

  function applyCertificateFilters() {
    const query = (searchInput ? searchInput.value : "").trim().toLowerCase();
    const statusFilter = (statusFilterSelect ? statusFilterSelect.value : "all").toLowerCase();
    const categoryFilter = categoryFilterSelect ? categoryFilterSelect.value : "all";
    const sortOrder = sortOrderSelect ? sortOrderSelect.value : "newest";

    const filtered = allCertificates.filter((cert) => {
      if (query) {
        const personName = (cert.person_name || "").toLowerCase();
        const title = (cert.certificate_title || "").toLowerCase();
        const organizer = (cert.organizer || "").toLowerCase();
        if (
          !personName.includes(query) &&
          !title.includes(query) &&
          !organizer.includes(query)
        ) {
          return false;
        }
      }

      if (statusFilter !== "all") {
        const certStatus = (cert.verification_status || "pending").toLowerCase();
        if (certStatus !== statusFilter) {
          return false;
        }
      }

      if (categoryFilter !== "all") {
        if ((cert.category || "") !== categoryFilter) {
          return false;
        }
      }

      return true;
    });

    filtered.sort((a, b) => {
      const timeA = Date.parse(a.created_at || "") || 0;
      const timeB = Date.parse(b.created_at || "") || 0;
      if (timeA !== timeB) {
        return sortOrder === "oldest" ? timeA - timeB : timeB - timeA;
      }
      return sortOrder === "oldest" ? (a.id || 0) - (b.id || 0) : (b.id || 0) - (a.id || 0);
    });

    renderCertificatesTable(filtered);
  }

  function renderRecentCertificatesList(recent) {
    const container = document.getElementById("analytics-recent-list");
    if (!container) {
      return;
    }
    container.textContent = "";
    if (!Array.isArray(recent) || recent.length === 0) {
      const empty = document.createElement("p");
      empty.className = "empty-hint";
      empty.textContent = "No certificates uploaded yet. Upload your first certificate to see recent activity.";
      container.appendChild(empty);
      return;
    }

    recent.forEach((cert) => {
      const item = document.createElement("a");
      item.className = "recent-cert-item";
      item.href = `certificate-view.html?id=${encodeURIComponent(cert.id)}`;

      const main = document.createElement("div");
      main.className = "recent-cert-main";

      const title = document.createElement("div");
      title.className = "recent-cert-title";
      title.textContent = cert.custom_display_name || cert.certificate_title || "Untitled Certificate";

      const meta = document.createElement("div");
      meta.className = "recent-cert-meta";
      const dateStr = cert.created_at
        ? new Date(cert.created_at).toLocaleDateString(undefined, {
            year: "numeric",
            month: "short",
            day: "numeric",
          })
        : "Unknown date";
      meta.textContent = `${cert.person_name || "Not Available"} • ${cert.category || "Other"} • ${dateStr}`;

      main.appendChild(title);
      main.appendChild(meta);

      const status = document.createElement("span");
      const rawStatus = String(cert.verification_status || "pending").toLowerCase();
      status.className = `badge ${
        rawStatus === "verified"
          ? "badge-success"
          : rawStatus === "rejected"
          ? "badge-danger"
          : "badge-warning"
      }`;
      status.textContent = rawStatus.charAt(0).toUpperCase() + rawStatus.slice(1);

      item.appendChild(main);
      item.appendChild(status);
      container.appendChild(item);
    });
  }

  async function loadDashboardAnalytics() {
    const loadingEl = document.getElementById("analytics-loading");
    const alertEl = document.getElementById("analytics-alert");
    if (loadingEl) loadingEl.classList.remove("hidden");
    if (alertEl) {
      alertEl.classList.add("hidden");
      alertEl.textContent = "";
    }

    try {
      const res = await fetch(`${window.CertiFlowConfig.API_BASE_URL}/api/certificates/analytics`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) {
        throw new Error("Unable to load dashboard analytics.");
      }
      const data = await res.json();
      if (statTotalEl) statTotalEl.textContent = String(data.total_certificates ?? 0);
      if (statVerifiedEl) statVerifiedEl.textContent = String(data.verified_certificates ?? 0);
      if (statPendingEl) statPendingEl.textContent = String(data.pending_certificates ?? 0);
      if (statRejectedEl) statRejectedEl.textContent = String(data.rejected_certificates ?? 0);

      renderRecentCertificatesList(data.recent_certificates || []);
    } catch (err) {
      if (alertEl) {
        alertEl.textContent = err.message || "Failed to load dashboard analytics.";
        alertEl.className = "alert alert-error";
        alertEl.classList.remove("hidden");
      }
    } finally {
      if (loadingEl) loadingEl.classList.add("hidden");
    }
  }

  async function loadCertificates() {
    setAlert(certListAlert, "", "");
    certListLoading.classList.remove("hidden");
    refreshCertsBtn.disabled = true;

    try {
      const certificates = await window.CertiFlowAPI.listCertificates(token);
      allCertificates = Array.isArray(certificates) ? certificates : [];
      renderStats(allCertificates);
      applyCertificateFilters();
      renderCategoriesSection();
      await loadDashboardAnalytics();
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(
        certListAlert,
        "error",
        error.message || "Unable to load uploaded certificates."
      );
    } finally {
      certListLoading.classList.add("hidden");
      refreshCertsBtn.disabled = false;
    }
  }

  if (searchInput) {
    searchInput.addEventListener("input", applyCertificateFilters);
  }
  if (statusFilterSelect) {
    statusFilterSelect.addEventListener("change", applyCertificateFilters);
  }
  if (categoryFilterSelect) {
    categoryFilterSelect.addEventListener("change", applyCertificateFilters);
  }
  if (sortOrderSelect) {
    sortOrderSelect.addEventListener("change", applyCertificateFilters);
  }
  if (resetFiltersBtn) {
    resetFiltersBtn.addEventListener("click", () => {
      if (searchInput) {
        searchInput.value = "";
      }
      if (statusFilterSelect) {
        statusFilterSelect.value = "all";
      }
      if (categoryFilterSelect) {
        categoryFilterSelect.value = "all";
      }
      if (sortOrderSelect) {
        sortOrderSelect.value = "newest";
      }
      applyCertificateFilters();
    });
  }

  function renderSemanticResults(results) {
    if (!semanticSearchResults || !semanticSearchEmpty) {
      return;
    }
    semanticSearchResults.textContent = "";

    if (!results || results.length === 0) {
      semanticSearchResults.classList.add("hidden");
      semanticSearchEmpty.classList.remove("hidden");
      return;
    }

    semanticSearchEmpty.classList.add("hidden");
    semanticSearchResults.classList.remove("hidden");

    results.forEach((item) => {
      const card = document.createElement("article");
      card.className = "semantic-result-card";

      const header = document.createElement("div");
      header.className = "semantic-result-header";

      const title = document.createElement("h4");
      title.className = "semantic-result-title";
      title.textContent = item.custom_display_name || item.certificate_title || "Verified Certificate";

      const scoreBadge = document.createElement("span");
      scoreBadge.className = "badge badge-accent";
      const rankingPct = Math.round(
        Math.max(0, Math.min(1, Number(item.ranking_score ?? item.similarity_score ?? 0))) * 100
      );
      const cosinePct = Math.round(
        Math.max(0, Math.min(1, Number(item.similarity_score || 0))) * 100
      );
      scoreBadge.textContent = `${rankingPct}% match`;
      scoreBadge.title = `Cosine similarity: ${cosinePct}%`;

      header.appendChild(title);
      header.appendChild(scoreBadge);
      card.appendChild(header);

      const meta = document.createElement("div");
      meta.className = "semantic-result-meta";

      const addMetaLine = (label, value) => {
        if (!value) {
          return;
        }
        const line = document.createElement("div");
        line.textContent = `${label}: ${value}`;
        meta.appendChild(line);
      };

      addMetaLine("Recipient", item.person_name);
      addMetaLine("Organizer", item.organizer);
      addMetaLine("Category", item.category);
      addMetaLine("Duration", item.duration);
      if (item.start_date || item.end_date) {
        addMetaLine("Dates", `${item.start_date || "—"} to ${item.end_date || "—"}`);
      }

      card.appendChild(meta);

      const matchedCert = allCertificates.find((c) => c.id === item.certificate_id);
      const actions = document.createElement("div");
      actions.className = "table-actions";

      const viewLink = document.createElement("a");
      viewLink.href = `certificate-view.html?id=${encodeURIComponent(item.certificate_id)}`;
      viewLink.className = "btn btn-primary btn-sm";
      viewLink.textContent = "View Details";
      actions.appendChild(viewLink);

      if (matchedCert) {
        const reviewBtn = document.createElement("button");
        reviewBtn.type = "button";
        reviewBtn.className = "btn btn-secondary btn-sm";
        reviewBtn.textContent = "Review";
        reviewBtn.addEventListener("click", () => openReviewModal(matchedCert));
        actions.appendChild(reviewBtn);
      }
      card.appendChild(actions);

      semanticSearchResults.appendChild(card);
    });
  }

  async function runSemanticSearch() {
    if (!semanticSearchInput || isSemanticSearching) {
      return;
    }

    const query = semanticSearchInput.value.trim();
    setAlert(semanticSearchAlert, "", "");
    if (!query) {
      setAlert(semanticSearchAlert, "error", "Please enter a search query.");
      semanticSearchInput.focus();
      return;
    }

    isSemanticSearching = true;
    if (semanticSearchBtn) {
      semanticSearchBtn.disabled = true;
      semanticSearchBtn.textContent = "Searching...";
    }
    if (semanticClearBtn) {
      semanticClearBtn.disabled = true;
    }
    if (semanticSearchLoading) {
      semanticSearchLoading.classList.remove("hidden");
    }
    if (semanticSearchEmpty) {
      semanticSearchEmpty.classList.add("hidden");
    }
    if (semanticSearchResults) {
      semanticSearchResults.classList.add("hidden");
    }

    try {
      const response = await window.CertiFlowAPI.semanticSearchCertificates(token, query, 10);
      renderSemanticResults((response && response.results) || []);
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(
        semanticSearchAlert,
        "error",
        error.message || "Semantic search failed. Please try again."
      );
    } finally {
      isSemanticSearching = false;
      if (semanticSearchBtn) {
        semanticSearchBtn.disabled = false;
        semanticSearchBtn.textContent = "Search";
      }
      if (semanticClearBtn) {
        semanticClearBtn.disabled = false;
      }
      if (semanticSearchLoading) {
        semanticSearchLoading.classList.add("hidden");
      }
    }
  }

  if (semanticSearchBtn) {
    semanticSearchBtn.addEventListener("click", runSemanticSearch);
  }
  if (semanticSearchInput) {
    semanticSearchInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        runSemanticSearch();
      }
    });
  }
  if (semanticClearBtn) {
    semanticClearBtn.addEventListener("click", () => {
      if (semanticSearchInput) {
        semanticSearchInput.value = "";
      }
      setAlert(semanticSearchAlert, "", "");
      if (semanticSearchLoading) {
        semanticSearchLoading.classList.add("hidden");
      }
      if (semanticSearchEmpty) {
        semanticSearchEmpty.classList.add("hidden");
      }
      if (semanticSearchResults) {
        semanticSearchResults.textContent = "";
        semanticSearchResults.classList.add("hidden");
      }
    });
  }

  if (browseFilesBtn && fileInput) {
    browseFilesBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      fileInput.click();
    });
  }

  if (dropzone && fileInput) {
    dropzone.addEventListener("click", () => {
      fileInput.click();
    });

    dropzone.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        fileInput.click();
      }
    });

    ["dragenter", "dragover"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        dropzone.classList.add("drag-over");
      });
    });

    ["dragleave", "drop"].forEach((eventName) => {
      dropzone.addEventListener(eventName, (event) => {
        event.preventDefault();
        event.stopPropagation();
        dropzone.classList.remove("drag-over");
      });
    });

    dropzone.addEventListener("drop", (event) => {
      if (event.dataTransfer && event.dataTransfer.files) {
        addFilesToQueue(event.dataTransfer.files);
      }
    });

    fileInput.addEventListener("change", () => {
      if (fileInput.files) {
        addFilesToQueue(fileInput.files);
        fileInput.value = "";
      }
    });
  }

  if (clearQueueBtn) {
    clearQueueBtn.addEventListener("click", () => {
      selectedFiles = [];
      setAlert(uploadAlert, "", "");
      renderSelectedQueue();
    });
  }

  if (uploadSubmitBtn) {
    uploadSubmitBtn.addEventListener("click", async () => {
      if (selectedFiles.length === 0 || isUploading) {
        return;
      }

      isUploading = true;
      setAlert(uploadAlert, "", "");
      uploadSubmitBtn.disabled = true;
      uploadSubmitBtn.textContent = "Uploading...";
      clearQueueBtn.classList.add("hidden");
      progressWrap.classList.remove("hidden");
      updateProgress(0, "Uploading certificates...");
      renderSelectedQueue();

      try {
        const result = await window.CertiFlowAPI.uploadCertificates(
          token,
          selectedFiles,
          (percent) => updateProgress(percent, "Uploading certificates...")
        );
        updateProgress(100, "Upload complete");
        selectedFiles = [];
        const uploadedIds =
          result && Array.isArray(result.certificates)
            ? result.certificates.map((c) => c && c.id).filter(Boolean)
            : [];
        const rejectedFiles =
          result && Array.isArray(result.rejected_files) ? result.rejected_files : [];

        if (rejectedFiles.length > 0) {
          const rejectedSummary = rejectedFiles
            .map((item) => `Not Supported (${item.filename}): ${item.reason}`)
            .join(" | ");
          setAlert(uploadAlert, "error", rejectedSummary);
          if (uploadedIds.length === 0) {
            return;
          }
          await loadCertificates();
        }

        const storedUser = window.CertiFlowAuth && window.CertiFlowAuth.getStoredUser();
        const queueKey = `certiflow_review_queue_${(storedUser && storedUser.id) || "user"}`;
        if (uploadedIds.length > 1) {
          window.localStorage.setItem(
            queueKey,
            JSON.stringify({ queue: uploadedIds, index: 0, approved: 0, rejected: 0 })
          );
          window.location.href = `certificate-review.html?id=${encodeURIComponent(uploadedIds[0])}&batch=1&from=certificates`;
          return;
        }
        if (uploadedIds.length === 1) {
          window.localStorage.removeItem(queueKey);
          window.location.href = `certificate-review.html?id=${encodeURIComponent(uploadedIds[0])}&from=certificates`;
          return;
        }
        setAlert(
          uploadAlert,
          "success",
          (result && result.message) || "Certificates uploaded successfully."
        );
        await loadCertificates();
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        const msg =
          error && error.status === 422
            ? `Not Supported: ${error.message}`
            : (error && error.message) || "Certificate upload failed.";
        setAlert(uploadAlert, "error", msg);
      } finally {
        isUploading = false;
        uploadSubmitBtn.textContent = "Upload Selected Files";
        renderSelectedQueue();
        window.setTimeout(() => {
          if (!isUploading && progressWrap) {
            progressWrap.classList.add("hidden");
          }
        }, 1200);
      }
    });
  }

  if (refreshCertsBtn) {
    refreshCertsBtn.addEventListener("click", loadCertificates);
  }

  async function handleExport(format, triggerBtn) {
    if (isExporting) {
      return;
    }

    isExporting = true;
    setAlert(certListAlert, "", "");
    const exportButtons = [exportCsvBtn, exportXlsxBtn, exportPdfBtn].filter(Boolean);
    const originalLabel = triggerBtn ? triggerBtn.textContent : "";

    exportButtons.forEach((btn) => {
      btn.disabled = true;
    });
    if (triggerBtn) {
      triggerBtn.textContent = "Exporting...";
    }

    try {
      const filters = {
        status: statusFilterSelect ? statusFilterSelect.value : "all",
        category: categoryFilterSelect ? categoryFilterSelect.value : "all",
        search: searchInput ? searchInput.value.trim() : "",
        sort: sortOrderSelect ? sortOrderSelect.value : "newest",
      };
      const filename = await window.CertiFlowAPI.exportCertificates(token, format, filters);
      setAlert(certListAlert, "success", `Downloaded ${filename}.`);
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(certListAlert, "error", error.message || "Failed to export certificates.");
    } finally {
      isExporting = false;
      exportButtons.forEach((btn) => {
        btn.disabled = false;
      });
      if (triggerBtn) {
        triggerBtn.textContent = originalLabel;
      }
    }
  }

  if (exportCsvBtn) {
    exportCsvBtn.addEventListener("click", () => handleExport("csv", exportCsvBtn));
  }
  if (exportXlsxBtn) {
    exportXlsxBtn.addEventListener("click", () => handleExport("xlsx", exportXlsxBtn));
  }
  if (exportPdfBtn) {
    exportPdfBtn.addEventListener("click", () => handleExport("pdf", exportPdfBtn));
  }

  function renderCategoriesSection() {
    if (!categoriesGrid) {
      return;
    }

    const countsByCategory = {};
    allCertificates.forEach((cert) => {
      const cat = (cert.category || "").trim();
      if (cat) {
        countsByCategory[cat] = (countsByCategory[cat] || 0) + 1;
      }
    });

    categoriesGrid.textContent = "";
    CATEGORY_DEFINITIONS.forEach(({ name, icon }) => {
      const count = countsByCategory[name] || 0;
      const cardBtn = document.createElement("button");
      cardBtn.type = "button";
      cardBtn.className = "category-card";

      const iconWrap = document.createElement("span");
      iconWrap.className = "category-icon";
      iconWrap.setAttribute("aria-hidden", "true");
      iconWrap.textContent = icon;

      const infoWrap = document.createElement("span");
      infoWrap.className = "category-info";

      const nameEl = document.createElement("div");
      nameEl.className = "category-name";
      nameEl.textContent = name;

      const countEl = document.createElement("div");
      countEl.className = "category-count";
      countEl.textContent = `${count} ${count === 1 ? "certificate" : "certificates"}`;

      infoWrap.appendChild(nameEl);
      infoWrap.appendChild(countEl);
      cardBtn.appendChild(iconWrap);
      cardBtn.appendChild(infoWrap);

      cardBtn.addEventListener("click", () => {
        window.location.href = `category-details.html?name=${encodeURIComponent(name)}`;
      });

      categoriesGrid.appendChild(cardBtn);
    });
  }

  // Top-right Profile Dropdown Menu
  const profileMenu = document.getElementById("profile-menu");
  const profileMenuBtn = document.getElementById("profile-menu-btn");
  const profileDropdown = document.getElementById("profile-menu-dropdown");

  function closeProfileMenu() {
    if (profileDropdown) {
      profileDropdown.classList.add("hidden");
    }
    if (profileMenuBtn) {
      profileMenuBtn.setAttribute("aria-expanded", "false");
    }
  }

  function toggleProfileMenu() {
    if (!profileDropdown || !profileMenuBtn) {
      return;
    }
    const willOpen = profileDropdown.classList.contains("hidden");
    profileDropdown.classList.toggle("hidden", !willOpen);
    profileMenuBtn.setAttribute("aria-expanded", String(willOpen));
  }

  if (profileMenuBtn) {
    profileMenuBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleProfileMenu();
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

  document.querySelectorAll("[data-profile-action]").forEach((item) => {
    item.addEventListener("click", () => {
      const action = item.getAttribute("data-profile-action");
      closeProfileMenu();
      activateSection("profile");

      const targetMap = {
        profile: "profile-card-info",
        settings: "profile-card-security",
        security: "profile-card-security",
        "change-password": "profile-card-password",
      };
      const targetEl = document.getElementById(targetMap[action] || "profile-card-info");
      if (targetEl) {
        targetEl.scrollIntoView({ behavior: "smooth", block: "start" });
      }
      if (action === "change-password") {
        const curPw = document.getElementById("current-password");
        if (curPw) {
          curPw.focus();
        }
      }
    });
  });

  // Change Password Form & Visibility Toggles
  document.querySelectorAll("[data-toggle-password]").forEach((toggleBtn) => {
    toggleBtn.addEventListener("click", () => {
      const targetId = toggleBtn.getAttribute("data-toggle-password");
      const targetInput = document.getElementById(targetId);
      if (!targetInput) {
        return;
      }
      const reveal = targetInput.type === "password";
      targetInput.type = reveal ? "text" : "password";
      toggleBtn.textContent = reveal ? "Hide" : "Show";
      toggleBtn.setAttribute("aria-pressed", String(reveal));
    });
  });

  const changePasswordForm = document.getElementById("change-password-form");
  const currentPasswordInput = document.getElementById("current-password");
  const changeNewPasswordInput = document.getElementById("change-new-password");
  const changeConfirmPasswordInput = document.getElementById("change-confirm-password");
  const changePasswordSubmitBtn = document.getElementById("change-password-submit");
  const changePasswordAlert = document.getElementById("change-password-alert");

  if (changePasswordForm) {
    changePasswordForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      setAlert(changePasswordAlert, "", "");

      const currentPassword = currentPasswordInput.value;
      const newPassword = changeNewPasswordInput.value;
      const confirmPassword = changeConfirmPasswordInput.value;

      if (!currentPassword) {
        setAlert(changePasswordAlert, "error", "Current password is required.");
        currentPasswordInput.focus();
        return;
      }
      if (newPassword.length < 8) {
        setAlert(changePasswordAlert, "error", "New password must be at least 8 characters long.");
        changeNewPasswordInput.focus();
        return;
      }
      if (newPassword !== confirmPassword) {
        setAlert(changePasswordAlert, "error", "New passwords do not match.");
        changeConfirmPasswordInput.focus();
        return;
      }

      changePasswordSubmitBtn.disabled = true;
      changePasswordSubmitBtn.textContent = "Updating...";

      try {
        const res = await window.CertiFlowAPI.changePassword(token, {
          current_password: currentPassword,
          new_password: newPassword,
          confirm_password: confirmPassword,
        });
        changePasswordForm.reset();
        setAlert(
          changePasswordAlert,
          "success",
          (res && res.message) || "Password updated. Redirecting to sign in..."
        );
        window.setTimeout(() => {
          window.CertiFlowAuth.clearAuthSession();
          window.location.replace("login.html?reset=1");
        }, 1200);
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        setAlert(changePasswordAlert, "error", error.message || "Unable to change password.");
        changePasswordSubmitBtn.disabled = false;
        changePasswordSubmitBtn.textContent = "Update Password";
      }
    });
  }

  function setReviewBusyState(busy) {
    isReviewBusy = busy;
    if (reviewExtractAiBtn) {
      reviewExtractAiBtn.disabled = busy;
    }
    if (reviewApproveBtn) {
      reviewApproveBtn.disabled = busy;
    }
    if (reviewRejectBtn) {
      reviewRejectBtn.disabled = busy;
    }
    if (reviewCancelBtn) {
      reviewCancelBtn.disabled = busy;
    }
    if (reviewModalClose) {
      reviewModalClose.disabled = busy;
    }
  }

  function formatDetailLabel(key) {
    return String(key)
      .replace(/_/g, " ")
      .replace(/\b\w/g, (ch) => ch.toUpperCase());
  }

  function renderReviewAdditionalDetails(details) {
    if (!reviewAdditionalList || !reviewAdditionalEmpty) {
      return;
    }
    reviewAdditionalList.textContent = "";
    const entries =
      details && typeof details === "object"
        ? Object.entries(details).filter(
            ([k, v]) => k && v !== null && v !== undefined && String(v).trim() !== ""
          )
        : [];

    if (entries.length === 0) {
      reviewAdditionalEmpty.classList.remove("hidden");
      return;
    }

    reviewAdditionalEmpty.classList.add("hidden");
    entries.forEach(([key, value]) => {
      const group = document.createElement("div");
      group.className = "form-group";

      const label = document.createElement("label");
      label.className = "form-label";
      label.textContent = formatDetailLabel(key);

      const input = document.createElement("input");
      input.type = "text";
      input.className = "form-control";
      input.setAttribute("data-additional-key", key);
      input.value = String(value);

      group.appendChild(label);
      group.appendChild(input);
      reviewAdditionalList.appendChild(group);
    });
  }

  function collectReviewAdditionalDetails() {
    if (!reviewAdditionalList) {
      return null;
    }
    const collected = {};
    reviewAdditionalList.querySelectorAll("[data-additional-key]").forEach((input) => {
      const key = input.getAttribute("data-additional-key");
      const val = (input.value || "").trim();
      if (key && val) {
        collected[key] = val;
      }
    });
    return Object.keys(collected).length > 0 ? collected : null;
  }

  function populateReviewForm(data) {
    if (reviewPersonNameInput) {
      reviewPersonNameInput.value = data.person_name || "";
    }
    if (reviewTitleInput) {
      reviewTitleInput.value = data.certificate_title || "";
    }
    if (reviewOrganizerInput) {
      reviewOrganizerInput.value = data.organizer || "";
    }
    if (reviewStartDateInput) {
      reviewStartDateInput.value = data.start_date || "";
    }
    if (reviewEndDateInput) {
      reviewEndDateInput.value = data.end_date || "";
    }
    if (reviewDurationInput) {
      reviewDurationInput.value = data.duration || "";
    }
    if (reviewCategorySelect) {
      reviewCategorySelect.value = data.category || "";
    }
    renderReviewAdditionalDetails(data.additional_details || null);
  }

  function openReviewModal(cert) {
    if (!reviewModal) {
      return;
    }
    activeReviewCertId = cert.id;
    setAlert(reviewModalAlert, "", "");
    setReviewBusyState(false);

    if (reviewModalFilename) {
      reviewModalFilename.textContent = cert.filename || cert.certificate_title || "Certificate";
    }
    if (reviewModalStatusBadge) {
      const statusText = cert.verification_status || "pending";
      reviewModalStatusBadge.className = statusBadgeClass(statusText);
      reviewModalStatusBadge.textContent = statusText;
    }

    populateReviewForm(cert);
    reviewModal.classList.remove("hidden");
    if (reviewPersonNameInput) {
      reviewPersonNameInput.focus();
    }
  }

  function closeReviewModal() {
    if (!reviewModal || isReviewBusy) {
      return;
    }
    reviewModal.classList.add("hidden");
    activeReviewCertId = null;
    setAlert(reviewModalAlert, "", "");
  }

  if (reviewModalClose) {
    reviewModalClose.addEventListener("click", closeReviewModal);
  }
  if (reviewCancelBtn) {
    reviewCancelBtn.addEventListener("click", closeReviewModal);
  }
  if (reviewModal) {
    reviewModal.addEventListener("click", (event) => {
      if (event.target === reviewModal) {
        closeReviewModal();
      }
    });
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && reviewModal && !reviewModal.classList.contains("hidden")) {
      closeReviewModal();
    }
  });

  if (reviewExtractAiBtn) {
    reviewExtractAiBtn.addEventListener("click", async () => {
      if (!activeReviewCertId || isReviewBusy) {
        return;
      }

      setAlert(reviewModalAlert, "", "");
      setReviewBusyState(true);
      reviewExtractAiBtn.textContent = "Extracting...";

      try {
        const result = await window.CertiFlowAPI.extractCertificateAI(token, activeReviewCertId);
        const extracted = (result && result.extracted_data) || {};
        populateReviewForm({
          person_name: extracted.person_name || reviewPersonNameInput.value,
          certificate_title: extracted.certificate_title || reviewTitleInput.value,
          organizer: extracted.organizer || "",
          start_date: extracted.start_date || "",
          end_date: extracted.end_date || "",
          duration: extracted.duration || "",
          category: extracted.category || "",
          additional_details: extracted.additional_details || null,
        });
        setAlert(
          reviewModalAlert,
          "info",
          "AI extraction complete. Review or edit the fields below, then click Approve or Reject."
        );
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        setAlert(
          reviewModalAlert,
          "error",
          error.message || "Unable to extract certificate details with AI."
        );
      } finally {
        setReviewBusyState(false);
        reviewExtractAiBtn.textContent = "Extract with AI";
      }
    });
  }

  async function submitCertificateReview(targetStatus) {
    if (!activeReviewCertId || isReviewBusy) {
      return;
    }
    setAlert(reviewModalAlert, "", "");

    const personName = (reviewPersonNameInput.value || "").trim();
    const certificateTitle = (reviewTitleInput.value || "").trim();
    const startDate = (reviewStartDateInput.value || "").trim();
    const endDate = (reviewEndDateInput.value || "").trim();

    if (!personName) {
      setAlert(reviewModalAlert, "error", "Person Name is required.");
      reviewPersonNameInput.focus();
      return;
    }
    if (!certificateTitle) {
      setAlert(reviewModalAlert, "error", "Certificate Title is required.");
      reviewTitleInput.focus();
      return;
    }
    if (startDate && endDate && endDate < startDate) {
      setAlert(reviewModalAlert, "error", "End Date cannot be earlier than Start Date.");
      reviewEndDateInput.focus();
      return;
    }

    setReviewBusyState(true);
    const activeBtn = targetStatus === "verified" ? reviewApproveBtn : reviewRejectBtn;
    const originalText = activeBtn.textContent;
    activeBtn.textContent = targetStatus === "verified" ? "Approving..." : "Rejecting...";

    try {
      const updated = await window.CertiFlowAPI.reviewCertificate(token, activeReviewCertId, {
        person_name: personName,
        certificate_title: certificateTitle,
        organizer: (reviewOrganizerInput.value || "").trim() || null,
        start_date: startDate || null,
        end_date: endDate || null,
        duration: (reviewDurationInput.value || "").trim() || null,
        category: reviewCategorySelect.value || null,
        additional_details: collectReviewAdditionalDetails(),
        verification_status: targetStatus,
      });

      setReviewBusyState(false);
      closeReviewModal();
      if (targetStatus === "verified" && updated && updated.id) {
        window.location.href = `certificate-view.html?id=${encodeURIComponent(updated.id)}`;
        return;
      }
      setAlert(
        certListAlert,
        "success",
        `Certificate "${updated.certificate_title}" marked as ${updated.verification_status}.`
      );
      await loadCertificates();
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(reviewModalAlert, "error", error.message || "Failed to save certificate review.");
      setReviewBusyState(false);
    } finally {
      activeBtn.textContent = originalText;
    }
  }

  if (reviewApproveBtn) {
    reviewApproveBtn.addEventListener("click", () => submitCertificateReview("verified"));
  }
  if (reviewRejectBtn) {
    reviewRejectBtn.addEventListener("click", () => submitCertificateReview("rejected"));
  }

  function renderUser(user) {
    const formattedDate = user.created_at
      ? new Date(user.created_at).toLocaleDateString(undefined, {
          year: "numeric",
          month: "short",
          day: "numeric",
        })
      : "—";

    document.querySelectorAll("[data-user-name]").forEach((el) => {
      el.textContent = user.full_name || "CertiFlow User";
    });
    document.querySelectorAll("[data-user-email]").forEach((el) => {
      el.textContent = user.email || "";
    });
    document.querySelectorAll("[data-user-id]").forEach((el) => {
      el.textContent = user.id !== undefined ? `#${user.id}` : "—";
    });
    document.querySelectorAll("[data-user-created]").forEach((el) => {
      el.textContent = formattedDate;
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
    if (statusAlert) {
      statusAlert.textContent =
        error.message || "Could not refresh profile from the backend API.";
      statusAlert.className = "alert alert-error";
    }
  }

  await loadCertificates();
});
