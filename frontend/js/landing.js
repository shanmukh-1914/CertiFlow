// Landing page navigation and auth-aware action buttons.
document.addEventListener("DOMContentLoaded", () => {
  const mobileMenuBtn = document.getElementById("mobile-menu-btn");
  const mobileNavPanel = document.getElementById("mobile-nav-panel");

  if (mobileMenuBtn && mobileNavPanel) {
    mobileMenuBtn.addEventListener("click", () => {
      const isOpen = mobileNavPanel.classList.toggle("open");
      mobileMenuBtn.setAttribute("aria-expanded", String(isOpen));
    });
  }

  const isSignedIn = window.CertiFlowAuth && window.CertiFlowAuth.isAuthenticated();

  document.querySelectorAll("[data-auth-guest]").forEach((el) => {
    el.classList.toggle("hidden", isSignedIn);
  });

  document.querySelectorAll("[data-auth-user]").forEach((el) => {
    el.classList.toggle("hidden", !isSignedIn);
  });

  document.querySelectorAll("[data-logout-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      window.CertiFlowAuth.logout();
    });
  });
});

