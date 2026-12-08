// Dedicated category-details.html page controller.
document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth.requireAuth();
  if (!token) {
    return;
  }

  const CATEGORY_ICONS = {
    FDP: "\uD83C\uDF93",
    Workshop: "\uD83D\uDEE0",
    Internship: "\uD83D\uDCBC",
    Webinar: "\uD83D\uDCBB",
    Conference: "\uD83C\uDFDF",
    Training: "\uD83D\uDCD8",
    Academic: "\uD83C\uDFEB",
    "Professional Certification": "\uD83D\uDCDC",
    Achievement: "\uD83C\uDFC6",
    Participation: "\uD83E\uDD1D",
    Other: "\uD83D\uDCC1",
  };

  const sidebar = document.getElementById("dashboard-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const drawerToggle = document.getElementById("drawer-toggle");
  const profileMenu = document.getElementById("profile-menu");
  const profileMenuBtn = document.getElementById("profile-menu-btn");
  const profileDropdown = document.getElementById("profile-menu-dropdown");

  const catPageTitle = document.getElementById("cat-page-title");
  const catPageIcon = document.getElementById("cat-page-icon");
  const catPageCount = document.getElementById("cat-page-count");
  const catAlert = document.getElementById("cat-alert");
  const catLoading = document.getElementById("cat-loading");
  const catEmpty = document.getElementById("cat-empty");
  const catTableWrap = document.getElementById("cat-table-wrap");
  const catTableBody = document.getElementById("cat-table-body");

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

  function formatDate(isoValue) {
    if (!isoValue) {
      return "—";
    }
    const parsed = new Date(isoValue);
    if (Number.isNaN(parsed.getTime())) {
      return "—";
    }
    return parsed.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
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
        window.location.href = `certificate-view.html?id=${encodeURIComponent(updated.id)}`;
        return;
      }
      setAlert(
        catAlert,
        "success",
        `Certificate "${updated.certificate_title}" marked as ${updated.verification_status}.`
      );
      await loadCategoryCertificates();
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

  const rawCategory = (new URLSearchParams(window.location.search).get("name") || "").trim();
  const isValidCategory = Object.prototype.hasOwnProperty.call(CATEGORY_ICONS, rawCategory);

  if (!isValidCategory) {
    catPageTitle.textContent = "Invalid Category";
    setAlert(
      catAlert,
      "error",
      "The requested category was not found. Use Back to Categories to choose a valid category."
    );
    return;
  }

  catPageTitle.textContent = rawCategory;
  catPageIcon.textContent = CATEGORY_ICONS[rawCategory];
  document.title = `${rawCategory} — CertiFlow`;

  async function loadCategoryCertificates() {
    catLoading.classList.remove("hidden");
    try {
      const certificates = await window.CertiFlowAPI.listCertificates(token);
      const matching = (Array.isArray(certificates) ? certificates : []).filter(
        (cert) => (cert.category || "").trim() === rawCategory
      );

      const noun = matching.length === 1 ? "certificate" : "certificates";
      catPageCount.textContent = `${matching.length} ${noun}`;
      catTableBody.textContent = "";

      if (matching.length === 0) {
        catTableWrap.classList.add("hidden");
        catEmpty.classList.remove("hidden");
        return;
      }

      catEmpty.classList.add("hidden");
      catTableWrap.classList.remove("hidden");

      matching.forEach((cert) => {
        const row = document.createElement("tr");

        const personCell = document.createElement("td");
        personCell.setAttribute("data-label", "Person Name");
        personCell.textContent = cert.person_name || "—";

        const titleCell = document.createElement("td");
        titleCell.className = "cert-filename-cell";
        titleCell.setAttribute("data-label", "Certificate Title");
        titleCell.textContent = cert.custom_display_name || cert.certificate_title || cert.filename || "Certificate";

        const organizerCell = document.createElement("td");
        organizerCell.setAttribute("data-label", "Organizer");
        organizerCell.textContent = cert.organizer || "—";

        const dateCell = document.createElement("td");
        dateCell.setAttribute("data-label", "Date");
        dateCell.textContent = cert.start_date || formatDate(cert.created_at);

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

        const viewLink = document.createElement("a");
        viewLink.href = `certificate-view.html?id=${encodeURIComponent(cert.id)}`;
        viewLink.className = "btn btn-ghost btn-sm";
        viewLink.textContent = "View Details";

        const reviewBtn = document.createElement("button");
        reviewBtn.type = "button";
        reviewBtn.className = "btn btn-secondary btn-sm";
        reviewBtn.textContent = "Review";
        reviewBtn.addEventListener("click", () => openReviewModal(cert));

        actionsWrap.appendChild(viewLink);
        actionsWrap.appendChild(reviewBtn);
        actionCell.appendChild(actionsWrap);

        row.appendChild(personCell);
        row.appendChild(titleCell);
        row.appendChild(organizerCell);
        row.appendChild(dateCell);
        row.appendChild(statusCell);
        row.appendChild(actionCell);
        catTableBody.appendChild(row);
      });
    } catch (error) {
      if (handleUnauthorized(error)) {
        return;
      }
      setAlert(catAlert, "error", error.message || "Unable to load category certificates.");
    } finally {
      catLoading.classList.add("hidden");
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

  await loadCategoryCertificates();
});

