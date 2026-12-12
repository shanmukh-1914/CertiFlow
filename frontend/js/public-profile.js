document.addEventListener("DOMContentLoaded", async () => {
  const loading = document.getElementById("public-profile-loading");
  const unavailable = document.getElementById("public-profile-unavailable");
  const error = document.getElementById("public-profile-error");
  const content = document.getElementById("public-profile-content");
  const slug = new URLSearchParams(window.location.search).get("u");

  function showState(state) {
    loading.hidden = state !== "loading";
    unavailable.hidden = state !== "unavailable";
    error.hidden = state !== "error";
    content.hidden = state !== "content";
  }

  function formatDate(value) {
    if (!value) return "Date unavailable";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "Date unavailable";
    return date.toLocaleDateString(undefined, {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  }

  function makeTextElement(tagName, className, text) {
    const element = document.createElement(tagName);
    if (className) element.className = className;
    element.textContent = text || "";
    return element;
  }

  function renderCertificate(certificate, isIssuerVerified) {
    const article = document.createElement("article");
    article.className = `public-certificate-card ${
      isIssuerVerified ? "public-certificate-verified" : "public-certificate-self-declared"
    }`;

    const imageLink = document.createElement("a");
    imageLink.className = "public-certificate-thumbnail-link";
    imageLink.href = certificate.thumbnail_url;
    imageLink.target = "_blank";
    imageLink.rel = "noopener noreferrer";
    imageLink.setAttribute("aria-label", `Open certificate image: ${certificate.title}`);

    const image = document.createElement("img");
    image.className = "public-certificate-thumbnail";
    image.src = certificate.thumbnail_url;
    image.alt = `Certificate thumbnail: ${certificate.title}`;
    image.loading = "lazy";
    imageLink.appendChild(image);

    const details = document.createElement("div");
    details.className = "public-certificate-details";
    details.appendChild(makeTextElement("h3", "public-certificate-title", certificate.title));
    if (certificate.organizer) {
      details.appendChild(makeTextElement("p", "public-certificate-organizer", certificate.organizer));
    }
    if (certificate.category) {
      details.appendChild(makeTextElement("p", "public-certificate-category", certificate.category));
    }
    if (certificate.issue_date) {
      details.appendChild(
        makeTextElement("p", "public-certificate-date", `Issued ${formatDate(certificate.issue_date)}`)
      );
    }

    if (isIssuerVerified) {
      const issuer = certificate.issuer || certificate.organizer || "the issuer";
      details.appendChild(
        makeTextElement(
          "p",
          "public-certificate-confirmation",
          `Authentic — confirmed with ${issuer} on ${formatDate(certificate.checked_at)}`
        )
      );
      if (certificate.verification_url) {
        const officialLink = document.createElement("a");
        officialLink.className = "public-official-record-link";
        officialLink.href = certificate.verification_url;
        officialLink.target = "_blank";
        officialLink.rel = "noopener noreferrer";
        officialLink.textContent = "View official record";
        details.appendChild(officialLink);
      }
    } else {
      details.appendChild(
        makeTextElement(
          "p",
          "public-certificate-self-declared-label",
          "Self-declared — not issuer-verified"
        )
      );
    }

    article.appendChild(imageLink);
    article.appendChild(details);
    return article;
  }

  if (!slug) {
    showState("unavailable");
    return;
  }

  const profilePath = `/api/public/profiles/${encodeURIComponent(slug)}`;
  const apiUrl = `${window.CertiFlowConfig.API_BASE_URL}${profilePath}`;
  try {
    const response = await fetch(apiUrl, {
      method: "GET",
      headers: { Accept: "application/json" },
    });
    if (response.status === 404) {
      showState("unavailable");
      return;
    }
    if (!response.ok) {
      throw new Error(`Profile request failed with status ${response.status}.`);
    }
    const profile = await response.json();

    document.getElementById("public-profile-name").textContent = profile.full_name || "CertiFlow member";
    document.getElementById("public-profile-member-since").textContent =
      `Member since ${formatDate(profile.member_since)}`;

    const issuerVerified = Array.isArray(profile.issuer_verified) ? profile.issuer_verified : [];
    const selfDeclared = Array.isArray(profile.self_declared) ? profile.self_declared : [];
    document.getElementById("issuer-verified-total").textContent = String(issuerVerified.length);
    document.getElementById("self-declared-total").textContent = String(selfDeclared.length);
    document.getElementById("issuer-verified-empty").hidden = issuerVerified.length > 0;
    document.getElementById("self-declared-empty").hidden = selfDeclared.length > 0;

    const thumbnailUrl = (publicId) =>
      `${window.CertiFlowConfig.API_BASE_URL}${profilePath}/certificates/${encodeURIComponent(
        publicId
      )}/thumbnail`;
    const verifiedList = document.getElementById("issuer-verified-list");
    const selfDeclaredList = document.getElementById("self-declared-list");
    issuerVerified.forEach((certificate) => {
      certificate.thumbnail_url = thumbnailUrl(certificate.public_id);
      verifiedList.appendChild(renderCertificate(certificate, true));
    });
    selfDeclared.forEach((certificate) => {
      certificate.thumbnail_url = thumbnailUrl(certificate.public_id);
      selfDeclaredList.appendChild(renderCertificate(certificate, false));
    });

    showState("content");
  } catch (requestError) {
    console.error("[CertiFlowPublicProfile] Unable to load profile", requestError);
    showState("error");
  }
});
