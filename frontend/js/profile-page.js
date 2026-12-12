document.addEventListener("DOMContentLoaded", async () => {
  const token = window.CertiFlowAuth && window.CertiFlowAuth.getToken();
  if (!token) {
    window.location.href = "login.html";
    return;
  }

  function formatDate(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  }

  function getInitials(name, email) {
    const source = (name || email || "U").trim();
    const parts = source.split(/\s+/).filter(Boolean);
    if (parts.length >= 2) {
      return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
    }
    return source.slice(0, 2).toUpperCase();
  }

  function renderUser(user) {
    if (!user) return;
    document.querySelectorAll("[data-user-name]").forEach((el) => {
      el.textContent = user.full_name || "CertiFlow User";
    });
    document.querySelectorAll("[data-user-email]").forEach((el) => {
      el.textContent = user.email || "—";
    });
    document.querySelectorAll("[data-user-id]").forEach((el) => {
      el.textContent = user.id != null ? String(user.id) : "—";
    });
    document.querySelectorAll("[data-user-created]").forEach((el) => {
      el.textContent = formatDate(user.created_at);
    });
    const initials = getInitials(user.full_name, user.email);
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
  } catch (err) {
    if (err && err.status === 401) {
      window.CertiFlowAuth.clearAuth();
      window.location.href = "login.html";
      return;
    }
  }

  const publicProfileAlert = document.getElementById("public-profile-alert");
  const profileLinkInput = document.getElementById("public-profile-link");
  const profileCardPreview = document.getElementById("profile-card-preview");
  const profileVisibility = document.getElementById("public-profile-visibility");
  const profileVisibilityButton = document.getElementById("toggle-profile-visibility");
  let publicProfile = null;
  let profileCardObjectUrl = null;

  function showPublicProfileAlert(type, message) {
    if (!publicProfileAlert) return;
    publicProfileAlert.className = message ? `alert alert-${type}` : "alert hidden";
    publicProfileAlert.textContent = message || "";
  }

  function handlePublicProfileError(err) {
    if (err && err.status === 401) {
      window.CertiFlowAuth.clearAuth();
      window.location.href = "login.html";
      return true;
    }
    showPublicProfileAlert(
      "error",
      (err && err.message) || "Unable to load public profile settings."
    );
    return false;
  }

  function renderPublicProfile(profile) {
    publicProfile = profile;
    if (profileLinkInput) profileLinkInput.value = profile.profile_url;
    const authenticCount = document.getElementById("issuer-verified-count");
    const selfDeclaredCount = document.getElementById("self-declared-count");
    if (authenticCount) authenticCount.textContent = String(profile.authentic_count);
    if (selfDeclaredCount) selfDeclaredCount.textContent = String(profile.self_declared_count);
    if (profileVisibility) {
      profileVisibility.textContent = profile.profile_public ? "Public" : "Private";
      profileVisibility.className = `badge ${
        profile.profile_public ? "badge-verified" : "badge-accent"
      }`;
    }
    if (profileVisibilityButton) {
      profileVisibilityButton.textContent = profile.profile_public
        ? "Make profile private"
        : "Make profile public";
      profileVisibilityButton.setAttribute("aria-pressed", String(profile.profile_public));
    }
  }

  async function loadProfileCardPreview() {
    const { blob } = await window.CertiFlowAPI.fetchMyProfileAsset(token, "card.png");
    if (profileCardObjectUrl) window.URL.revokeObjectURL(profileCardObjectUrl);
    profileCardObjectUrl = window.URL.createObjectURL(blob);
    if (profileCardPreview) {
      profileCardPreview.src = profileCardObjectUrl;
      profileCardPreview.hidden = false;
    }
  }

  async function loadPublicProfileSettings() {
    try {
      const profile = await window.CertiFlowAPI.getMyPublicProfile(token);
      renderPublicProfile(profile);
      await loadProfileCardPreview();
    } catch (err) {
      handlePublicProfileError(err);
    }
  }

  async function downloadProfileAsset(asset) {
    try {
      const { blob, filename } = await window.CertiFlowAPI.fetchMyProfileAsset(token, asset);
      const objectUrl = window.URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.setTimeout(() => window.URL.revokeObjectURL(objectUrl), 1000);
    } catch (err) {
      handlePublicProfileError(err);
    }
  }

  async function copyPublicProfileLink() {
    const profileUrl = publicProfile && publicProfile.profile_url;
    if (!profileUrl || !profileLinkInput) return;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(profileUrl);
      } else {
        profileLinkInput.select();
        if (!document.execCommand("copy")) {
          throw new Error("Copy is not supported by this browser.");
        }
      }
      showPublicProfileAlert("success", "Profile link copied.");
    } catch (err) {
      showPublicProfileAlert("error", (err && err.message) || "Unable to copy the profile link.");
    }
  }

  if (document.getElementById("my-certiflow-card")) {
    const visibilityButton = document.getElementById("toggle-profile-visibility");
    const regenerateButton = document.getElementById("regenerate-profile-link");

    loadPublicProfileSettings();

    document.getElementById("download-profile-card").addEventListener("click", () => {
      downloadProfileAsset("card.png");
    });
    document.getElementById("download-profile-qr").addEventListener("click", () => {
      downloadProfileAsset("qr.png");
    });
    document.getElementById("copy-profile-link").addEventListener("click", copyPublicProfileLink);
    document.getElementById("share-profile-link").addEventListener("click", async () => {
      if (!publicProfile) return;
      try {
        if (navigator.share) {
          await navigator.share({
            title: "My CertiFlow profile",
            url: publicProfile.profile_url,
          });
        } else {
          await copyPublicProfileLink();
        }
      } catch (err) {
        if (!err || err.name !== "AbortError") {
          showPublicProfileAlert(
            "error",
            (err && err.message) || "Unable to share the profile link."
          );
        }
      }
    });
    visibilityButton.addEventListener("click", async () => {
      if (!publicProfile) return;
      visibilityButton.disabled = true;
      try {
        const updated = await window.CertiFlowAPI.updateMyPublicProfile(
          token,
          !publicProfile.profile_public
        );
        renderPublicProfile(updated);
        showPublicProfileAlert(
          "success",
          updated.profile_public ? "Your profile is public." : "Your profile is private."
        );
      } catch (err) {
        handlePublicProfileError(err);
      } finally {
        visibilityButton.disabled = false;
      }
    });
    regenerateButton.addEventListener("click", async () => {
      if (!window.confirm("Regenerate your public link? The current link and QR code will stop working.")) {
        return;
      }
      regenerateButton.disabled = true;
      try {
        const updated = await window.CertiFlowAPI.regenerateMyPublicProfileLink(token);
        renderPublicProfile(updated);
        await loadProfileCardPreview();
        showPublicProfileAlert("success", "Your public profile link was regenerated.");
      } catch (err) {
        handlePublicProfileError(err);
      } finally {
        regenerateButton.disabled = false;
      }
    });
    window.addEventListener("beforeunload", () => {
      if (profileCardObjectUrl) window.URL.revokeObjectURL(profileCardObjectUrl);
    });
  }

  // Sidebar mobile toggle
  const sidebar = document.getElementById("dashboard-sidebar");
  const sidebarToggle = document.getElementById("drawer-toggle");
  const sidebarBackdrop = document.getElementById("sidebar-backdrop");
  if (sidebar && sidebarToggle && sidebarBackdrop) {
    const closeSidebar = () => {
      sidebar.classList.remove("open");
      sidebarBackdrop.classList.remove("open");
    };
    sidebarToggle.addEventListener("click", () => {
      sidebar.classList.toggle("open");
      sidebarBackdrop.classList.toggle("open");
    });
    sidebarBackdrop.addEventListener("click", closeSidebar);
  }

  // Profile dropdown toggle
  const profileBtn = document.getElementById("profile-menu-btn");
  const profileDropdown = document.getElementById("profile-menu-dropdown");
  if (profileBtn && profileDropdown) {
    profileBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      const isOpen = !profileDropdown.classList.contains("hidden");
      profileDropdown.classList.toggle("hidden", isOpen);
      profileBtn.setAttribute("aria-expanded", String(!isOpen));
    });
    document.addEventListener("click", () => {
      profileDropdown.classList.add("hidden");
      profileBtn.setAttribute("aria-expanded", "false");
    });
  }

  // Logout
  document.querySelectorAll("[data-logout-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      window.CertiFlowAuth.clearAuth();
      window.location.href = "login.html";
    });
  });

  // Password visibility toggles
  document.querySelectorAll("[data-toggle-password]").forEach((toggleBtn) => {
    toggleBtn.addEventListener("click", () => {
      const targetId = toggleBtn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      toggleBtn.textContent = isPassword ? "Hide" : "Show";
      toggleBtn.setAttribute("aria-pressed", String(isPassword));
    });
  });

  // Change Password form
  const changeForm = document.getElementById("change-password-form");
  if (changeForm) {
    const alertBox = document.getElementById("change-password-alert");
    const submitBtn = document.getElementById("change-password-submit");
    const currentInput = document.getElementById("current-password");
    const newInput = document.getElementById("new-password");
    const confirmInput = document.getElementById("confirm-new-password");

    const showAlert = (type, msg) => {
      if (!alertBox) return;
      if (!msg) {
        alertBox.className = "alert hidden";
        alertBox.textContent = "";
        return;
      }
      alertBox.className = `alert alert-${type}`;
      alertBox.textContent = msg;
    };

    changeForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      showAlert("", "");

      const currentPassword = currentInput ? currentInput.value : "";
      const newPassword = newInput ? newInput.value : "";
      const confirmPassword = confirmInput ? confirmInput.value : "";

      if (!currentPassword) {
        showAlert("error", "Please enter your current password.");
        return;
      }
      if (newPassword.length < 8) {
        showAlert("error", "New password must be at least 8 characters long.");
        return;
      }
      if (newPassword !== confirmPassword) {
        showAlert("error", "New password and confirmation do not match.");
        return;
      }

      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Updating...";
      }

      try {
        await window.CertiFlowAPI.changePassword(token, {
          current_password: currentPassword,
          new_password: newPassword,
          confirm_password: confirmPassword,
        });
        showAlert("success", "Password updated successfully. Redirecting to login...");
        window.CertiFlowAuth.clearAuth();
        setTimeout(() => {
          window.location.href = "login.html";
        }, 1200);
      } catch (err) {
        if (err && err.status === 401) {
          window.CertiFlowAuth.clearAuth();
          window.location.href = "login.html";
          return;
        }
        showAlert("error", (err && err.message) || "Failed to update password.");
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = "Update Password";
        }
      }
    });
  }
});

