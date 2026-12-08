document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth && window.CertiFlowAuth.getToken();
  if (!token) {
    window.location.href = "login.html";
    return;
  }

  const alertBox = document.getElementById("review-page-alert");
  const loadingBox = document.getElementById("review-page-loading");
  const workspaceContent = document.getElementById("review-workspace-content");
  const pageTitle = document.getElementById("review-page-title");
  const statusPill = document.getElementById("review-status-pill");
  const previewMedia = document.getElementById("review-preview-media");
  const retryBar = document.getElementById("review-retry-bar");
  const retryExtractBtn = document.getElementById("review-retry-extract-btn");

  const zoomOutBtn = document.getElementById("review-zoom-out");
  const zoomResetBtn = document.getElementById("review-zoom-reset");
  const zoomInBtn = document.getElementById("review-zoom-in");

  const swipeCard = document.getElementById("swipe-card");
  const stampReject = document.getElementById("swipe-stamp-reject");
  const stampApprove = document.getElementById("swipe-stamp-approve");
  const rejectBtn = document.getElementById("review-btn-reject");
  const approveBtn = document.getElementById("review-btn-approve");

  const personInput = document.getElementById("rw-person-name");
  const titleInput = document.getElementById("rw-cert-title");
  const organizerInput = document.getElementById("rw-organizer");
  const startDateInput = document.getElementById("rw-start-date");
  const endDateInput = document.getElementById("rw-end-date");
  const durationInput = document.getElementById("rw-duration");
  const categorySelect = document.getElementById("rw-category");
  const additionalContainer = document.getElementById("rw-additional-details");

  const batchProgressPill = document.getElementById("review-batch-progress");
  const batchCompleteCard = document.getElementById("review-batch-complete");
  const batchTotalEl = document.getElementById("batch-summary-total");
  const batchApprovedEl = document.getElementById("batch-summary-approved");
  const batchRejectedEl = document.getElementById("batch-summary-rejected");
  const batchRemainingEl = document.getElementById("batch-summary-remaining");

  const storedUser = window.CertiFlowAuth.getStoredUser();
  const queueKey = `certiflow_review_queue_${(storedUser && storedUser.id) || "user"}`;
  const urlParams = new URLSearchParams(window.location.search);
  const isBatchMode = urlParams.get("batch") === "1";

  const ALLOWED_SOURCES = {
    pending: { url: "pending-certificates.html", label: "Back to Pending Certificates" },
    rejected: { url: "rejected-certificates.html", label: "Back to Rejected Certificates" },
    verified: { url: "verified-certificates.html", label: "Back to Verified Certificates" },
    certificates: { url: "dashboard.html?section=certificates", label: "Back to Certificates" },
  };
  const rawFrom = (urlParams.get("from") || "certificates").trim().toLowerCase();
  const sourceKey = ALLOWED_SOURCES[rawFrom] ? rawFrom : "certificates";
  const sourceRoute = ALLOWED_SOURCES[sourceKey];
  const reviewBackLink = document.getElementById("review-back-link");
  if (reviewBackLink) {
    reviewBackLink.href = sourceRoute.url;
    reviewBackLink.textContent = sourceRoute.label;
  }

  function loadBatchState() {
    if (!isBatchMode) return null;
    try {
      const raw = window.localStorage.getItem(queueKey);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || !Array.isArray(parsed.queue) || parsed.queue.length === 0) return null;
      return parsed;
    } catch (_e) {
      return null;
    }
  }

  function saveBatchState(state) {
    if (!state) {
      window.localStorage.removeItem(queueKey);
      return;
    }
    window.localStorage.setItem(queueKey, JSON.stringify(state));
  }

  let batchState = loadBatchState();

  function updateBatchProgressUI() {
    if (!batchProgressPill) return;
    if (!batchState || !batchState.queue.length) {
      batchProgressPill.classList.add("hidden");
      return;
    }
    const currentNum = Math.min(batchState.index + 1, batchState.queue.length);
    const waiting = Math.max(0, batchState.queue.length - currentNum);
    batchProgressPill.textContent = `${currentNum} of ${batchState.queue.length} • ${waiting} waiting`;
    batchProgressPill.classList.remove("hidden");
  }

  function showBatchCompletion(state) {
    saveBatchState(null);
    if (workspaceContent) workspaceContent.classList.add("hidden");
    if (loadingBox) loadingBox.classList.add("hidden");
    if (batchTotalEl) batchTotalEl.textContent = String(state.queue.length);
    if (batchApprovedEl) batchApprovedEl.textContent = String(state.approved || 0);
    if (batchRejectedEl) batchRejectedEl.textContent = String(state.rejected || 0);
    if (batchRemainingEl) batchRemainingEl.textContent = "0";
    if (batchCompleteCard) batchCompleteCard.classList.remove("hidden");
  }

  function resetWorkspaceForNext() {
    activeCert = null;
    zoomLevel = 1;
    applyZoom();
    if (previewMedia) previewMedia.textContent = "";
    if (personInput) personInput.value = "";
    if (titleInput) titleInput.value = "";
    if (organizerInput) organizerInput.value = "";
    if (startDateInput) startDateInput.value = "";
    if (endDateInput) endDateInput.value = "";
    if (durationInput) durationInput.value = "";
    if (categorySelect) categorySelect.value = "";
    renderAdditionalDetails({});
  }

  let activeCert = null;
  let activeBlobUrl = null;
  let zoomLevel = 1;
  let isSubmitting = false;

  function showAlert(type, msg) {
    if (!alertBox) return;
    if (!msg) {
      alertBox.className = "alert hidden";
      alertBox.textContent = "";
      return;
    }
    alertBox.className = `alert alert-${type}`;
    alertBox.textContent = msg;
  }

  function applyZoom() {
    if (!previewMedia) return;
    previewMedia.style.transform = `scale(${zoomLevel})`;
    previewMedia.style.transformOrigin = "top center";
    if (zoomResetBtn) {
      zoomResetBtn.textContent = `${Math.round(zoomLevel * 100)}%`;
    }
  }

  if (zoomOutBtn) {
    zoomOutBtn.addEventListener("click", () => {
      zoomLevel = Math.max(0.5, Number((zoomLevel - 0.15).toFixed(2)));
      applyZoom();
    });
  }
  if (zoomInBtn) {
    zoomInBtn.addEventListener("click", () => {
      zoomLevel = Math.min(2.2, Number((zoomLevel + 0.15).toFixed(2)));
      applyZoom();
    });
  }
  if (zoomResetBtn) {
    zoomResetBtn.addEventListener("click", () => {
      zoomLevel = 1;
      applyZoom();
    });
  }

  function renderAdditionalDetails(details) {
    if (!additionalContainer) return;
    additionalContainer.textContent = "";
    const entries =
      details && typeof details === "object"
        ? Object.entries(details).filter(([k]) => k && String(k).trim() !== "")
        : [];
    if (entries.length === 0) {
      const empty = document.createElement("p");
      empty.className = "empty-hint";
      empty.style.margin = "0";
      empty.textContent = "No additional details extracted.";
      additionalContainer.appendChild(empty);
      return;
    }
    entries.forEach(([key, val]) => {
      const group = document.createElement("div");
      group.className = "form-group";
      const label = document.createElement("label");
      label.className = "form-label";
      label.textContent = key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      const input = document.createElement("input");
      input.type = "text";
      input.className = "form-control rw-additional-input";
      input.dataset.detailKey = key;
      input.value = Array.isArray(val) ? val.join(", ") : val != null ? String(val) : "";
      group.appendChild(label);
      group.appendChild(input);
      additionalContainer.appendChild(group);
    });
  }

  function collectAdditionalDetails() {
    const out = {};
    document.querySelectorAll(".rw-additional-input").forEach((input) => {
      const k = input.dataset.detailKey;
      const v = (input.value || "").trim();
      if (k && v) {
        out[k] = v;
      }
    });
    return out;
  }

  function populateForm(cert) {
    if (!cert) return;
    if (pageTitle) pageTitle.textContent = cert.certificate_title || "Review Certificate";
    if (statusPill) {
      const st = String(cert.verification_status || "pending").toLowerCase();
      statusPill.className = `badge ${
        st === "verified" ? "badge-success" : st === "rejected" ? "badge-danger" : "badge-warning"
      }`;
      statusPill.textContent = st === "pending" ? "Pending Review" : st.charAt(0).toUpperCase() + st.slice(1);
    }
    if (personInput) personInput.value = cert.person_name || "";
    if (titleInput) titleInput.value = cert.certificate_title || "";
    if (organizerInput) organizerInput.value = cert.organizer || "";
    if (startDateInput) startDateInput.value = cert.start_date || "";
    if (endDateInput) endDateInput.value = cert.end_date || "";
    if (durationInput) durationInput.value = cert.duration || "";
    if (categorySelect) categorySelect.value = cert.category || "";
    renderAdditionalDetails(cert.additional_details || {});
  }

  async function loadPreview(certId) {
    if (!previewMedia) return;
    const { blob, contentType } = await window.CertiFlowAPI.fetchCertificateBlob(token, certId, "file");
    if (activeBlobUrl) {
      window.URL.revokeObjectURL(activeBlobUrl);
    }
    activeBlobUrl = window.URL.createObjectURL(blob);
    previewMedia.textContent = "";

    if (contentType && contentType.includes("pdf")) {
      const frame = document.createElement("iframe");
      frame.className = "preview-media-pdf";
      frame.title = "Uploaded PDF Certificate";
      frame.src = activeBlobUrl;
      previewMedia.appendChild(frame);
    } else {
      const img = document.createElement("img");
      img.className = "preview-media-img";
      img.alt = "Uploaded Certificate";
      img.src = activeBlobUrl;
      previewMedia.appendChild(img);
    }
  }

  async function submitDecision(targetStatus) {
    if (!activeCert || isSubmitting) {
      return;
    }
    const actionLabel = targetStatus === "verified" ? "Approve" : "Reject";

    const personName = (personInput ? personInput.value : "").trim();
    const certTitle = (titleInput ? titleInput.value : "").trim();
    if (!personName || !certTitle) {
      showAlert("error", "Person Name and Certificate Title are required before saving.");
      return;
    }

    isSubmitting = true;
    if (rejectBtn) rejectBtn.disabled = true;
    if (approveBtn) approveBtn.disabled = true;
    showAlert("", "");

    try {
      const updated = await window.CertiFlowAPI.reviewCertificate(token, activeCert.id, {
        person_name: personName,
        certificate_title: certTitle,
        organizer: (organizerInput ? organizerInput.value : "").trim() || null,
        start_date: (startDateInput ? startDateInput.value : "") || null,
        end_date: (endDateInput ? endDateInput.value : "") || null,
        duration: (durationInput ? durationInput.value : "").trim() || null,
        category: (categorySelect ? categorySelect.value : "") || null,
        additional_details: collectAdditionalDetails(),
        verification_status: targetStatus,
      });

      if (batchState) {
        if (targetStatus === "verified") {
          batchState.approved = (batchState.approved || 0) + 1;
        } else {
          batchState.rejected = (batchState.rejected || 0) + 1;
        }
        batchState.index += 1;
        if (batchState.index < batchState.queue.length) {
          saveBatchState(batchState);
          const nextId = batchState.queue[batchState.index];
          window.history.replaceState(null, "", `certificate-review.html?id=${encodeURIComponent(nextId)}&batch=1`);
          await loadCertificateForReview(nextId);
          isSubmitting = false;
          if (rejectBtn) rejectBtn.disabled = false;
          if (approveBtn) approveBtn.disabled = false;
          return;
        }
        showBatchCompletion(batchState);
        isSubmitting = false;
        return;
      }

      if (targetStatus === "verified" && updated && updated.id) {
        window.location.href = `certificate-view.html?id=${encodeURIComponent(updated.id)}&from=${encodeURIComponent(sourceKey)}`;
        return;
      }
      window.location.href = sourceKey === "certificates"
        ? "dashboard.html?section=certificates&review_status=rejected"
        : sourceRoute.url;
    } catch (err) {
      if (err && err.status === 401) {
        window.CertiFlowAuth.clearAuth();
        window.location.href = "login.html";
        return;
      }
      showAlert("error", (err && err.message) || `Failed to ${actionLabel.toLowerCase()} certificate.`);
      isSubmitting = false;
      if (rejectBtn) rejectBtn.disabled = false;
      if (approveBtn) approveBtn.disabled = false;
    }
  }

  if (rejectBtn) {
    rejectBtn.addEventListener("click", () => submitDecision("rejected"));
  }
  if (approveBtn) {
    approveBtn.addEventListener("click", () => submitDecision("verified"));
  }

  // Tinder/Nykaa-style Swipe Interaction (Desktop mouse + Mobile touch)
  if (swipeCard) {
    const SWIPE_THRESHOLD = 110;
    let startX = 0;
    let startY = 0;
    let currentX = 0;
    let isDragging = false;
    let isHorizontal = false;

    const resetCard = () => {
      swipeCard.style.transition = "transform 0.25s cubic-bezier(0.22, 1, 0.36, 1)";
      swipeCard.style.transform = "translateX(0px) rotate(0deg)";
      if (stampReject) stampReject.style.opacity = "0";
      if (stampApprove) stampApprove.style.opacity = "0";
    };

    const onStart = (x, y) => {
      if (isSubmitting) return;
      startX = x;
      startY = y;
      currentX = 0;
      isDragging = true;
      isHorizontal = false;
      swipeCard.style.transition = "none";
    };

    const onMove = (x, y, e) => {
      if (!isDragging || isSubmitting) return;
      const dx = x - startX;
      const dy = y - startY;

      if (!isHorizontal) {
        if (Math.abs(dy) > Math.abs(dx) && Math.abs(dy) > 8) {
          isDragging = false;
          resetCard();
          return;
        }
        if (Math.abs(dx) > 8) {
          isHorizontal = true;
        }
      }

      if (isHorizontal) {
        if (e && e.cancelable) e.preventDefault();
        currentX = dx;
        const rotate = Math.max(-12, Math.min(12, dx * 0.045));
        swipeCard.style.transform = `translateX(${dx}px) rotate(${rotate}deg)`;
        const ratio = Math.min(1, Math.abs(dx) / SWIPE_THRESHOLD);
        if (dx < 0) {
          if (stampReject) stampReject.style.opacity = String(ratio);
          if (stampApprove) stampApprove.style.opacity = "0";
        } else {
          if (stampApprove) stampApprove.style.opacity = String(ratio);
          if (stampReject) stampReject.style.opacity = "0";
        }
      }
    };

    const onEnd = () => {
      if (!isDragging) return;
      isDragging = false;
      const dx = currentX;
      resetCard();
      if (isHorizontal && Math.abs(dx) >= SWIPE_THRESHOLD) {
        submitDecision(dx > 0 ? "verified" : "rejected");
      }
    };

    swipeCard.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      onStart(e.clientX, e.clientY);
    });
    window.addEventListener("mousemove", (e) => onMove(e.clientX, e.clientY, e));
    window.addEventListener("mouseup", onEnd);

    swipeCard.addEventListener(
      "touchstart",
      (e) => {
        if (e.touches.length === 1) {
          onStart(e.touches[0].clientX, e.touches[0].clientY);
        }
      },
      { passive: true }
    );
    swipeCard.addEventListener(
      "touchmove",
      (e) => {
        if (e.touches.length === 1) {
          onMove(e.touches[0].clientX, e.touches[0].clientY, e);
        }
      },
      { passive: false }
    );
    swipeCard.addEventListener("touchend", onEnd);
  }

  async function runAutomaticExtraction(certId) {
    if (retryBar) retryBar.classList.add("hidden");
    if (loadingBox) {
      loadingBox.textContent = "Extracting certificate details...";
      loadingBox.classList.remove("hidden");
    }
    const extracted = await window.CertiFlowAPI.extractCertificateAI(token, certId);
    const fields = (extracted && extracted.extracted_data) ? extracted.extracted_data : extracted;
    console.debug("[CertiFlow] Auto AI extraction response:", fields);
    const merged = { ...activeCert };
    ["person_name", "certificate_title", "organizer", "start_date", "end_date", "duration", "category"].forEach((k) => {
      if (fields && fields[k] !== null && fields[k] !== undefined && String(fields[k]).trim() !== "") {
        merged[k] = fields[k];
      }
    });
    if (fields && fields.additional_details && typeof fields.additional_details === "object") {
      merged.additional_details = { ...(activeCert.additional_details || {}), ...fields.additional_details };
    }
    activeCert = merged;
  }

  if (retryExtractBtn) {
    retryExtractBtn.addEventListener("click", async () => {
      if (!activeCert || isSubmitting) return;
      retryExtractBtn.disabled = true;
      retryExtractBtn.textContent = "Retrying...";
      showAlert("", "");
      try {
        await runAutomaticExtraction(activeCert.id);
        populateForm(activeCert);
        if (loadingBox) loadingBox.classList.add("hidden");
        if (workspaceContent) workspaceContent.classList.remove("hidden");
      } catch (err) {
        if (loadingBox) loadingBox.classList.add("hidden");
        if (retryBar) retryBar.classList.remove("hidden");
        showAlert("error", (err && err.message) || "Automatic extraction failed. Please try again.");
      } finally {
        retryExtractBtn.disabled = false;
        retryExtractBtn.textContent = "Retry Extraction";
      }
    });
  }

  async function pollUntilExtracted(certId) {
    const maxAttempts = 20;
    for (let attempt = 0; attempt < maxAttempts; attempt++) {
      const st = String((activeCert && activeCert.extraction_status) || "").toLowerCase();
      if (st === "completed" || st === "failed") {
        return;
      }
      if (loadingBox) {
        loadingBox.textContent = st === "processing"
          ? "Extracting certificate details..."
          : "Reading your certificate...";
      }
      const delayMs = attempt < 6 ? 700 : 1200;
      await new Promise((resolve) => window.setTimeout(resolve, delayMs));
      activeCert = await window.CertiFlowAPI.getCertificate(token, certId);
    }
  }

  async function loadCertificateForReview(certId) {
    resetWorkspaceForNext();
    updateBatchProgressUI();
    if (workspaceContent) workspaceContent.classList.add("hidden");
    if (retryBar) retryBar.classList.add("hidden");
    if (loadingBox) {
      loadingBox.textContent = "Reading your certificate...";
      loadingBox.classList.remove("hidden");
    }
    showAlert("", "");

    try {
      activeCert = await window.CertiFlowAPI.getCertificate(token, certId);
      const exStatus = String(activeCert.extraction_status || "").toLowerCase();
      if (exStatus === "queued" || exStatus === "processing") {
        await pollUntilExtracted(certId);
      }
      const finalExStatus = String(activeCert.extraction_status || "").toLowerCase();
      if (finalExStatus !== "completed" && String(activeCert.verification_status || "pending").toLowerCase() === "pending") {
        try {
          await runAutomaticExtraction(certId);
        } catch (aiErr) {
          if (retryBar) retryBar.classList.remove("hidden");
          showAlert("error", (aiErr && aiErr.message) || activeCert.extraction_error || "Automatic extraction failed. Click Retry Extraction or edit fields manually.");
        }
      }
      populateForm(activeCert);
      await loadPreview(certId);
      if (loadingBox) loadingBox.classList.add("hidden");
      if (workspaceContent) workspaceContent.classList.remove("hidden");
    } catch (err) {
      if (err && err.status === 401) {
        window.CertiFlowAuth.clearAuth();
        window.location.href = "login.html";
        return;
      }
      if (loadingBox) loadingBox.classList.add("hidden");
      showAlert("error", (err && err.message) || "Unable to load certificate for review.");
    }
  }

  const rawId = (urlParams.get("id") || "").trim();
  const initialCertId = batchState && batchState.queue[batchState.index]
    ? Number(batchState.queue[batchState.index])
    : Number(rawId);

  if (!initialCertId || !Number.isInteger(initialCertId) || initialCertId <= 0) {
    if (loadingBox) loadingBox.classList.add("hidden");
    showAlert("error", "Invalid or missing certificate ID.");
    return;
  }

  await loadCertificateForReview(initialCertId);
});

