document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth && window.CertiFlowAuth.getToken();
  if (!token) {
    window.location.href = "login.html";
    return;
  }

  const targetStatus = (document.body.getAttribute("data-status-filter") || "pending").toLowerCase();
  const listEl = document.getElementById("status-cert-list");
  const loadingEl = document.getElementById("status-cert-loading");
  const alertEl = document.getElementById("status-cert-alert");
  const countEl = document.getElementById("status-cert-count");
  let pollTimer = null;

  function showAlert(type, msg) {
    if (!alertEl) return;
    if (!msg) {
      alertEl.className = "alert hidden";
      alertEl.textContent = "";
      return;
    }
    alertEl.className = `alert alert-${type}`;
    alertEl.textContent = msg;
  }

  function formatDate(iso) {
    if (!iso) return "Unknown date";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "Unknown date";
    return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function renderList(filtered) {
    if (countEl) countEl.textContent = String(filtered.length);
    if (loadingEl) loadingEl.classList.add("hidden");
    if (!listEl) return;

    listEl.textContent = "";
    if (filtered.length === 0) {
      const empty = document.createElement("p");
      empty.className = "empty-hint";
      empty.textContent = `No ${targetStatus} certificates found.`;
      listEl.appendChild(empty);
      return;
    }

    filtered.forEach(async (cert) => {
      const card = document.createElement("article");
      card.className = "card";
      card.style.display = "flex";
      card.style.alignItems = "center";
      card.style.justifyContent = "space-between";
      card.style.gap = "1rem";
      card.style.flexWrap = "wrap";

      const left = document.createElement("div");
      left.style.display = "flex";
      left.style.alignItems = "center";
      left.style.gap = "1rem";

      const thumb = document.createElement("img");
      thumb.alt = cert.certificate_title || "Certificate thumbnail";
      thumb.style.width = "64px";
      thumb.style.height = "48px";
      thumb.style.objectFit = "cover";
      thumb.style.borderRadius = "8px";
      thumb.style.border = "1px solid #30476B";
      thumb.style.background = "#101B35";

      const info = document.createElement("div");
      const title = document.createElement("div");
      title.style.fontWeight = "600";
      title.textContent = cert.custom_display_name || cert.certificate_title || "Untitled Certificate";

      const exStatus = String(cert.extraction_status || "queued").toLowerCase();
      const meta = document.createElement("div");
      meta.className = "panel-subtitle";
      meta.style.margin = "0.2rem 0 0";
      if (exStatus === "queued" || exStatus === "processing") {
        meta.textContent = `Extracting certificate details... • ${formatDate(cert.created_at)}`;
      } else if (exStatus === "failed") {
        meta.textContent = `Extraction failed • ${formatDate(cert.created_at)}`;
      } else {
        meta.textContent = `${cert.person_name || "Not Available"} • ${cert.organizer || "Organizer N/A"} • ${formatDate(cert.created_at)}`;
      }

      info.appendChild(title);
      info.appendChild(meta);
      left.appendChild(thumb);
      left.appendChild(info);

      const actions = document.createElement("div");
      actions.style.display = "flex";
      actions.style.alignItems = "center";
      actions.style.gap = "0.65rem";

      if (targetStatus === "pending" && (exStatus === "queued" || exStatus === "processing")) {
        const exBadge = document.createElement("span");
        exBadge.className = "badge badge-accent";
        exBadge.textContent = exStatus === "processing" ? "Extracting..." : "Queued";
        actions.appendChild(exBadge);
      } else if (targetStatus === "pending" && exStatus === "failed") {
        const exBadge = document.createElement("span");
        exBadge.className = "badge badge-danger";
        exBadge.textContent = "Extraction Failed";
        actions.appendChild(exBadge);
      }

      const badge = document.createElement("span");
      badge.className = `badge ${targetStatus === "rejected" ? "badge-danger" : "badge-warning"}`;
      badge.textContent = targetStatus === "rejected" ? "Rejected" : "Pending";

      const actionLink = document.createElement("a");
      actionLink.href = `certificate-review.html?id=${encodeURIComponent(cert.id)}&from=${encodeURIComponent(targetStatus)}`;
      actionLink.className = "btn btn-primary btn-sm";
      actionLink.textContent = targetStatus === "rejected" ? "Inspect & Re-Review" : "Review";

      actions.appendChild(badge);
      actions.appendChild(actionLink);

      card.appendChild(left);
      card.appendChild(actions);
      listEl.appendChild(card);

      try {
        const { blob } = await window.CertiFlowAPI.fetchCertificateBlob(token, cert.id, "thumbnail");
        thumb.src = window.URL.createObjectURL(blob);
      } catch (_e) {
        // Keep styled placeholder box if thumbnail unavailable
      }
    });
  }

  async function refreshStatusList() {
    try {
      const all = await window.CertiFlowAPI.listCertificates(token);
      const filtered = (Array.isArray(all) ? all : []).filter(
        (c) => String(c.verification_status || "pending").toLowerCase() === targetStatus
      );
      renderList(filtered);

      const stillExtracting = targetStatus === "pending" && filtered.some((c) => {
        const st = String(c.extraction_status || "").toLowerCase();
        return st === "queued" || st === "processing";
      });
      if (stillExtracting) {
        pollTimer = window.setTimeout(refreshStatusList, 1500);
      }
    } catch (err) {
      if (err && err.status === 401) {
        window.CertiFlowAuth.clearAuth();
        window.location.href = "login.html";
        return;
      }
      if (loadingEl) loadingEl.classList.add("hidden");
      showAlert("error", (err && err.message) || `Unable to load ${targetStatus} certificates.`);
    }
  }

  window.addEventListener("beforeunload", () => {
    if (pollTimer) window.clearTimeout(pollTimer);
  });

  await refreshStatusList();
});
