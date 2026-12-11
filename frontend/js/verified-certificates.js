// Dedicated verified-certificates.html page controller with dynamic card layout.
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

  const verifiedPageCount = document.getElementById("verified-page-count");
  const verifiedAlert = document.getElementById("verified-alert");
  const verifiedLoading = document.getElementById("verified-loading");
  const verifiedEmpty = document.getElementById("verified-empty");
  const verifiedCardsGrid = document.getElementById("verified-cards-grid");

  const detailsModal = document.getElementById("details-modal");
  const detailsModalTitle = document.getElementById("details-modal-title");
  const detailsModalList = document.getElementById("details-modal-list");
  const detailsModalClose = document.getElementById("details-modal-close");
  const detailsCloseBtn = document.getElementById("details-close-btn");

  const previewModal = document.getElementById("preview-modal");
  const previewModalTitle = document.getElementById("preview-modal-title");
  const previewModalClose = document.getElementById("preview-modal-close");
  const previewCloseBtn = document.getElementById("preview-close-btn");
  const previewZoomBtn = document.getElementById("preview-zoom-btn");
  const previewDownloadBtn = document.getElementById("preview-download-btn");
  const previewModalAlert = document.getElementById("preview-modal-alert");
  const previewModalLoading = document.getElementById("preview-modal-loading");
  const previewModalBody = document.getElementById("preview-modal-body");

  let activePreviewObjectUrl = null;
  let activePreviewCert = null;
  let isDownloadingPreview = false;
  const activeThumbUrls = [];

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

  let activeReviewCertId = null;
  let isReviewBusy = false;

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

  if (sidebar) {
    sidebar.querySelectorAll(".sidebar-link").forEach((link) => {
      link.addEventListener("click", closeDrawer);
    });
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

  function openDetailsModal(cert) {
    if (!detailsModal || !detailsModalList) {
      return;
    }
    if (detailsModalTitle) {
      detailsModalTitle.textContent = cert.certificate_title || cert.filename || "Certificate Details";
    }

    detailsModalList.textContent = "";
    const addRow = (label, value) => {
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
      detailsModalList.appendChild(item);
    };

    addRow("Person Name", cert.person_name);
    addRow("Certificate Title", cert.certificate_title);
    addRow("Organizer", cert.organizer);
    addRow("Category", cert.category);
    addRow("Start Date", cert.start_date);
    addRow("End Date", cert.end_date);
    addRow("Duration", cert.duration);

    if (cert.additional_details && typeof cert.additional_details === "object") {
      Object.entries(cert.additional_details).forEach(([key, val]) => {
        if (val !== null && val !== undefined && String(val).trim() !== "") {
          addRow(formatDetailLabel(key), val);
        }
      });
    }

    detailsModal.classList.remove("hidden");
  }

  function closeDetailsModal() {
    if (detailsModal) {
      detailsModal.classList.add("hidden");
    }
  }

  if (detailsModalClose) {
    detailsModalClose.addEventListener("click", closeDetailsModal);
  }
  if (detailsCloseBtn) {
    detailsCloseBtn.addEventListener("click", closeDetailsModal);
  }
  if (detailsModal) {
    detailsModal.addEventListener("click", (event) => {
      if (event.target === detailsModal) {
        closeDetailsModal();
      }
    });
  }

  function closePreviewModal() {
    if (previewModal) {
      previewModal.classList.add("hidden");
    }
    if (previewModalBody) {
      previewModalBody.textContent = "";
      previewModalBody.classList.add("hidden");
    }
    if (previewZoomBtn) {
      previewZoomBtn.classList.add("hidden");
      previewZoomBtn.textContent = "Zoom In";
    }
    if (activePreviewObjectUrl) {
      window.URL.revokeObjectURL(activePreviewObjectUrl);
      activePreviewObjectUrl = null;
    }
    activePreviewCert = null;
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

    const baseRaw =
      (cert &&
        ((cert.custom_display_name && cert.custom_display_name.trim()) ||
          cert.certificate_title ||
          cert.filename)) ||
      "certificate";
    const withoutExt = baseRaw.replace(/\.(pdf|jpg|jpeg|png)$/i, "");
    const sanitized = withoutExt
      .replace(/[<>:"/\\|?*\x00-\x1F]+/g, "_")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/^\.+|\.+$/g, "");

    return `${(sanitized || "certificate").slice(0, 120)}${ext}`;
  }

  async function openPreviewModal(cert) {
    if (!previewModal || !previewModalBody) {
      return;
    }
    closePreviewModal();
    activePreviewCert = cert;
    if (previewModalTitle) {
      previewModalTitle.textContent = cert.certificate_title || cert.filename || "Certificate Preview";
    }
    setAlert(previewModalAlert, "", "");
    previewModalLoading.classList.remove("hidden");
    previewModal.classList.remove("hidden");

    try {
      const { blob, contentType } = await window.CertiFlowAPI.fetchCertificateBlob(
        token,
        cert.id,
        "file"
      );
      activePreviewObjectUrl = window.URL.createObjectURL(blob);
      previewModalBody.textContent = "";

      if (contentType.includes("pdf")) {
        const frame = document.createElement("iframe");
        frame.className = "preview-media-pdf";
        frame.title = cert.certificate_title || "PDF Certificate";
        frame.src = activePreviewObjectUrl;
        previewModalBody.appendChild(frame);
      } else {
        const img = document.createElement("img");
        img.className = "preview-media-img";
        img.alt = cert.certificate_title || "Certificate preview";
        img.src = activePreviewObjectUrl;
        previewModalBody.appendChild(img);

        if (previewZoomBtn) {
          previewZoomBtn.classList.remove("hidden");
          previewZoomBtn.onclick = () => {
            const zoomed = img.classList.toggle("zoomed");
            previewZoomBtn.textContent = zoomed ? "Zoom Out" : "Zoom In";
          };
        }
      }

      previewModalBody.classList.remove("hidden");
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(
        previewModalAlert,
        "error",
        error.message || "Original certificate file is unavailable."
      );
    } finally {
      previewModalLoading.classList.add("hidden");
    }
  }

  if (previewModalClose) {
    previewModalClose.addEventListener("click", closePreviewModal);
  }
  if (previewCloseBtn) {
    previewCloseBtn.addEventListener("click", closePreviewModal);
  }
  if (previewDownloadBtn) {
    previewDownloadBtn.addEventListener("click", async () => {
      if (!activePreviewCert || isDownloadingPreview) {
        return;
      }

      isDownloadingPreview = true;
      previewDownloadBtn.disabled = true;
      previewDownloadBtn.textContent = "Downloading...";
      setAlert(previewModalAlert, "", "");

      let tempUrl = null;
      try {
        const { blob, contentType } = await window.CertiFlowAPI.fetchCertificateBlob(
          token,
          activePreviewCert.id,
          "file"
        );
        const filename = buildDownloadFilename(activePreviewCert, contentType);
        tempUrl = window.URL.createObjectURL(blob);

        const link = document.createElement("a");
        link.href = tempUrl;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
      } catch (error) {
        if (handleUnauthorized(error)) {
          return;
        }
        setAlert(
          previewModalAlert,
          "error",
          error.message || "Unable to download original certificate."
        );
      } finally {
        if (tempUrl) {
          window.URL.revokeObjectURL(tempUrl);
        }
        isDownloadingPreview = false;
        previewDownloadBtn.disabled = false;
        previewDownloadBtn.textContent = "Download Certificate";
      }
    });
  }
  if (previewModal) {
    previewModal.addEventListener("click", (event) => {
      if (event.target === previewModal) {
        closePreviewModal();
      }
    });
  }

  function setReviewBusyState(busy) {
    isReviewBusy = busy;
    [reviewExtractAiBtn, reviewApproveBtn, reviewRejectBtn, reviewCancelBtn, reviewModalClose].forEach(
      (btn) => {
        if (btn) {
          btn.disabled = busy;
        }
      }
    );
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
    reviewPersonNameInput.value = data.person_name || "";
    reviewTitleInput.value = data.certificate_title || "";
    reviewOrganizerInput.value = data.organizer || "";
    reviewStartDateInput.value = data.start_date || "";
    reviewEndDateInput.value = data.end_date || "";
    reviewDurationInput.value = data.duration || "";
    reviewCategorySelect.value = data.category || "";
    renderReviewAdditionalDetails(data.additional_details || null);
  }

  function openReviewModal(cert) {
    activeReviewCertId = cert.id;
    setAlert(reviewModalAlert, "", "");
    setReviewBusyState(false);
    reviewModalFilename.textContent = cert.filename || cert.certificate_title || "Certificate";
    const statusText = cert.verification_status || "pending";
    reviewModalStatusBadge.className = statusBadgeClass(statusText);
    reviewModalStatusBadge.textContent = statusText;
    populateReviewForm(cert);
    reviewModal.classList.remove("hidden");
    reviewPersonNameInput.focus();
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
    if (event.key === "Escape") {
      closeProfileMenu();
      closeDetailsModal();
      closePreviewModal();
      if (reviewModal && !reviewModal.classList.contains("hidden")) {
        closeReviewModal();
      }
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
        setAlert(reviewModalAlert, "error", error.message || "AI extraction failed.");
      } finally {
        setReviewBusyState(false);
        reviewExtractAiBtn.textContent = "Extract with AI";
      }
    });
  }

  async function submitReview(targetStatus) {
    if (!activeReviewCertId || isReviewBusy) {
      return;
    }
    const personName = reviewPersonNameInput.value.trim();
    const certificateTitle = reviewTitleInput.value.trim();
    const startDate = reviewStartDateInput.value.trim();
    const endDate = reviewEndDateInput.value.trim();

    if (!personName) {
      setAlert(reviewModalAlert, "error", "Person Name is required.");
      return;
    }
    if (!certificateTitle) {
      setAlert(reviewModalAlert, "error", "Certificate Title is required.");
      return;
    }
    if (startDate && endDate && endDate < startDate) {
      setAlert(reviewModalAlert, "error", "End Date cannot be earlier than Start Date.");
      return;
    }

    setReviewBusyState(true);
    const activeBtn = targetStatus === "verified" ? reviewApproveBtn : reviewRejectBtn;
    const originalLabel = activeBtn.textContent;
    activeBtn.textContent = targetStatus === "verified" ? "Approving..." : "Rejecting...";

    try {
      const updated = await window.CertiFlowAPI.reviewCertificate(token, activeReviewCertId, {
        person_name: personName,
        certificate_title: certificateTitle,
        organizer: reviewOrganizerInput.value.trim() || null,
        start_date: startDate || null,
        end_date: endDate || null,
        duration: reviewDurationInput.value.trim() || null,
        category: reviewCategorySelect.value || null,
        additional_details: collectReviewAdditionalDetails(),
        verification_status: targetStatus,
      });
      setReviewBusyState(false);
      closeReviewModal();
      if (targetStatus === "verified" && updated && updated.id) {
        window.location.href = `certificate-view.html?id=${encodeURIComponent(updated.id)}&from=verified`;
        return;
      }
      setAlert(
        verifiedAlert,
        "success",
        `Certificate "${updated.certificate_title}" marked as ${updated.verification_status}.`
      );
      await loadVerifiedCertificates();
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(reviewModalAlert, "error", error.message || "Failed to save review.");
      setReviewBusyState(false);
    } finally {
      activeBtn.textContent = originalLabel;
    }
  }

  if (reviewApproveBtn) {
    reviewApproveBtn.addEventListener("click", () => submitReview("verified"));
  }
  if (reviewRejectBtn) {
    reviewRejectBtn.addEventListener("click", () => submitReview("rejected"));
  }

  async function loadVerifiedCertificates() {
    verifiedLoading.classList.remove("hidden");
    try {
      const certificates = await window.CertiFlowAPI.listCertificates(token);
      const verified = (Array.isArray(certificates) ? certificates : []).filter(
        (cert) => (cert.verification_status || "").toLowerCase() === "verified"
      );

      while (activeThumbUrls.length > 0) {
        window.URL.revokeObjectURL(activeThumbUrls.pop());
      }
      verifiedPageCount.textContent = `${verified.length} verified`;
      verifiedCardsGrid.textContent = "";

      if (verified.length === 0) {
        verifiedCardsGrid.classList.add("hidden");
        verifiedEmpty.classList.remove("hidden");
        return;
      }

      verifiedEmpty.classList.add("hidden");
      verifiedCardsGrid.classList.remove("hidden");

      verified.forEach((cert) => {
        const card = document.createElement("article");
        card.className = "verified-cert-card";

        const header = document.createElement("div");
        header.className = "verified-card-header";

        const titleRow = document.createElement("div");
        titleRow.className = "verified-card-title-row";

        const thumbBtn = document.createElement("button");
        thumbBtn.type = "button";
        thumbBtn.className = "cert-thumb-btn";
        thumbBtn.setAttribute("aria-label", `Preview ${cert.certificate_title || "certificate"}`);
        thumbBtn.addEventListener("click", () => openPreviewModal(cert));

        const thumbFallback = document.createElement("span");
        thumbFallback.className = "cert-thumb-fallback";
        thumbFallback.textContent = "...";
        thumbBtn.appendChild(thumbFallback);

        window.CertiFlowAPI.fetchCertificateBlob(token, cert.id, "thumbnail")
          .then(({ blob }) => {
            const thumbUrl = window.URL.createObjectURL(blob);
            activeThumbUrls.push(thumbUrl);
            const img = document.createElement("img");
            img.className = "cert-thumb-img";
            img.alt = `${cert.certificate_title || "Certificate"} thumbnail`;
            img.src = thumbUrl;
            thumbBtn.textContent = "";
            thumbBtn.appendChild(img);
          })
          .catch(() => {
            thumbFallback.textContent = "N/A";
          });

        const titleEl = document.createElement("h3");
        titleEl.className = "verified-card-title";
        titleEl.textContent = cert.custom_display_name || cert.certificate_title || cert.filename || "Verified Certificate";

        const renameBtn = document.createElement("button");
        renameBtn.type = "button";
        renameBtn.className = "btn btn-ghost btn-sm";
        renameBtn.textContent = "Rename";
        renameBtn.style.marginLeft = "auto";

        const renameBox = document.createElement("div");
        renameBox.className = "hidden";
        renameBox.style.display = "flex";
        renameBox.style.alignItems = "center";
        renameBox.style.gap = "0.45rem";
        renameBox.style.marginTop = "0.55rem";
        renameBox.style.flexWrap = "wrap";

        const renameInput = document.createElement("input");
        renameInput.type = "text";
        renameInput.className = "form-control";
        renameInput.maxLength = 150;
        renameInput.style.flex = "1 1 180px";
        renameInput.style.padding = "0.35rem 0.6rem";
        renameInput.value = cert.custom_display_name || cert.certificate_title || "";

        const saveRenameBtn = document.createElement("button");
        saveRenameBtn.type = "button";
        saveRenameBtn.className = "btn btn-primary btn-sm";
        saveRenameBtn.textContent = "Save";

        const cancelRenameBtn = document.createElement("button");
        cancelRenameBtn.type = "button";
        cancelRenameBtn.className = "btn btn-secondary btn-sm";
        cancelRenameBtn.textContent = "Cancel";

        renameBox.appendChild(renameInput);
        renameBox.appendChild(saveRenameBtn);
        renameBox.appendChild(cancelRenameBtn);

        renameBtn.addEventListener("click", () => {
          renameInput.value = cert.custom_display_name || cert.certificate_title || "";
          renameBox.classList.remove("hidden");
          renameInput.focus();
        });

        cancelRenameBtn.addEventListener("click", () => {
          renameBox.classList.add("hidden");
        });

        saveRenameBtn.addEventListener("click", async () => {
          const nextName = (renameInput.value || "").trim();
          if (!nextName) {
            setAlert(verifiedAlert, "error", "Display name cannot be empty.");
            return;
          }
          saveRenameBtn.disabled = true;
          cancelRenameBtn.disabled = true;
          saveRenameBtn.textContent = "Saving...";
          setAlert(verifiedAlert, "", "");
          try {
            const updated = await window.CertiFlowAPI.renameCertificate(token, cert.id, nextName);
            cert.custom_display_name = updated.custom_display_name;
            titleEl.textContent = updated.custom_display_name || updated.certificate_title || "Verified Certificate";
            renameBox.classList.add("hidden");
          } catch (err) {
            if (handleUnauthorized(err)) return;
            setAlert(verifiedAlert, "error", (err && err.message) || "Failed to rename certificate.");
          } finally {
            saveRenameBtn.disabled = false;
            cancelRenameBtn.disabled = false;
            saveRenameBtn.textContent = "Save";
          }
        });

        titleRow.appendChild(thumbBtn);
        titleRow.appendChild(titleEl);
        titleRow.appendChild(renameBtn);

        const badges = document.createElement("div");
        badges.className = "verified-card-badges";

        if (cert.category) {
          const catBadge = document.createElement("span");
          catBadge.className = "badge badge-accent";
          catBadge.textContent = cert.category;
          badges.appendChild(catBadge);
        }

        const statusBadge = document.createElement("span");
        statusBadge.className = "badge badge-verified";
        statusBadge.textContent = "verified";
        badges.appendChild(statusBadge);
        badges.appendChild(
          window.CertiFlowAuthenticityUI.createAuthenticityBadge(
            cert.authenticity_verdict || "not_checked"
          )
        );

        header.appendChild(titleRow);
        header.appendChild(badges);
        card.appendChild(header);
        card.appendChild(renameBox);

        const meta = document.createElement("div");
        meta.className = "verified-card-meta";
        const addMetaLine = (label, value) => {
          if (value === null || value === undefined || String(value).trim() === "") {
            return;
          }
          const line = document.createElement("div");
          line.textContent = `${label}: ${value}`;
          meta.appendChild(line);
        };

        addMetaLine("Recipient", cert.person_name);
        addMetaLine("Organizer", cert.organizer);
        if (cert.start_date || cert.end_date) {
          addMetaLine("Dates", `${cert.start_date || "—"} to ${cert.end_date || "—"}`);
        }
        addMetaLine("Duration", cert.duration);
        card.appendChild(meta);

        if (cert.additional_details && typeof cert.additional_details === "object") {
          const extraEntries = Object.entries(cert.additional_details).filter(
            ([k, v]) => k && v !== null && v !== undefined && String(v).trim() !== ""
          );
          if (extraEntries.length > 0) {
            const extraBox = document.createElement("div");
            extraBox.className = "verified-card-extra";
            extraEntries.forEach(([key, val]) => {
              const line = document.createElement("div");
              line.textContent = `${formatDetailLabel(key)}: ${val}`;
              extraBox.appendChild(line);
            });
            card.appendChild(extraBox);
          }
        }

        const actions = document.createElement("div");
        actions.className = "verified-card-actions";

        const viewBtn = document.createElement("a");
        viewBtn.href = `certificate-view.html?id=${encodeURIComponent(cert.id)}&from=verified`;
        viewBtn.className = "btn btn-primary btn-sm";
        viewBtn.textContent = "View Details";

        const reviewBtn = document.createElement("button");
        reviewBtn.type = "button";
        reviewBtn.className = "btn btn-secondary btn-sm";
        reviewBtn.textContent = "Review";
        reviewBtn.addEventListener("click", () => openReviewModal(cert));

        const downloadWrap = document.createElement("div");
        downloadWrap.className = "verified-download-wrap";

        const downloadIconBtn = document.createElement("button");
        downloadIconBtn.type = "button";
        downloadIconBtn.className = "btn btn-secondary btn-sm verified-download-trigger";
        downloadIconBtn.setAttribute("aria-label", "Download certificate report");
        downloadIconBtn.setAttribute("aria-haspopup", "menu");
        downloadIconBtn.setAttribute("aria-expanded", "false");
        downloadIconBtn.innerHTML =
          '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>';

        const downloadMenu = document.createElement("div");
        downloadMenu.className = "verified-download-menu hidden";
        downloadMenu.setAttribute("role", "menu");

        [
          { label: "Download Original Certificate", fmt: "original" },
          { label: "Download PDF", fmt: "pdf" },
          { label: "Download Excel", fmt: "xlsx" },
          { label: "Download CSV", fmt: "csv" },
        ].forEach(({ label, fmt }) => {
          const itemBtn = document.createElement("button");
          itemBtn.type = "button";
          itemBtn.className = "verified-download-item";
          itemBtn.setAttribute("role", "menuitem");
          itemBtn.textContent = label;
          itemBtn.addEventListener("click", async () => {
            downloadMenu.classList.add("hidden");
            downloadIconBtn.setAttribute("aria-expanded", "false");
            downloadIconBtn.disabled = true;
            setAlert(verifiedAlert, "", "");
            try {
              if (fmt === "original") {
                const { blob, contentType } = await window.CertiFlowAPI.fetchCertificateBlob(
                  token,
                  cert.id,
                  "file"
                );
                const filename = buildDownloadFilename(cert, contentType);
                const url = window.URL.createObjectURL(blob);
                const link = document.createElement("a");
                link.href = url;
                link.download = filename;
                document.body.appendChild(link);
                link.click();
                link.remove();
                setTimeout(() => window.URL.revokeObjectURL(url), 1000);
                return;
              }
              const res = await fetch(
                `${window.CertiFlowConfig.API_BASE_URL}/api/certificates/export/${fmt}?certificate_id=${encodeURIComponent(cert.id)}`,
                { headers: { Authorization: `Bearer ${token}` } }
              );
              if (res.status === 401) {
                window.CertiFlowAuth.clearAuth();
                window.location.href = "login.html";
                return;
              }
              if (!res.ok) {
                throw new Error(`Failed to download ${fmt.toUpperCase()} report.`);
              }
              const blob = await res.blob();
              const cd = res.headers.get("Content-Disposition") || "";
              const match = cd.match(/filename="?([^"]+)"?/i);
              const fallbackBase = (cert.custom_display_name || cert.certificate_title || "certificate")
                .replace(/[<>:"/\\|?*\x00-\x1F]+/g, "")
                .trim()
                .replace(/\s+/g, "_") || `certificate_${cert.id}`;
              const filename = (match && match[1]) || `${fallbackBase}.${fmt}`;
              const url = window.URL.createObjectURL(blob);
              const link = document.createElement("a");
              link.href = url;
              link.download = filename;
              document.body.appendChild(link);
              link.click();
              link.remove();
              setTimeout(() => window.URL.revokeObjectURL(url), 1000);
            } catch (err) {
              setAlert(verifiedAlert, "error", (err && err.message) || "Download failed.");
            } finally {
              downloadIconBtn.disabled = false;
            }
          });
          downloadMenu.appendChild(itemBtn);
        });

        downloadIconBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          const willOpen = downloadMenu.classList.contains("hidden");
          document.querySelectorAll(".verified-download-menu").forEach((m) => m.classList.add("hidden"));
          downloadMenu.classList.toggle("hidden", !willOpen);
          downloadIconBtn.setAttribute("aria-expanded", String(willOpen));
        });

        document.addEventListener("click", () => {
          downloadMenu.classList.add("hidden");
          downloadIconBtn.setAttribute("aria-expanded", "false");
        });

        downloadWrap.appendChild(downloadIconBtn);
        downloadWrap.appendChild(downloadMenu);

        actions.appendChild(viewBtn);
        actions.appendChild(reviewBtn);
        actions.appendChild(downloadWrap);
        card.appendChild(actions);

        verifiedCardsGrid.appendChild(card);
      });
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(verifiedAlert, "error", error.message || "Unable to load verified certificates.");
    } finally {
      verifiedLoading.classList.add("hidden");
    }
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

  await loadVerifiedCertificates();
});
