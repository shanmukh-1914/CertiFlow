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

