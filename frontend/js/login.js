// Login form validation, JWT session storage, and redirect to dashboard.
document.addEventListener("DOMContentLoaded", () => {
  if (window.CertiFlowAuth.redirectIfAuthenticated()) {
    return;
  }

  const form = document.getElementById("login-form");
  const emailInput = document.getElementById("email");
  const passwordInput = document.getElementById("password");
  const submitBtn = document.getElementById("login-submit");
  const formAlert = document.getElementById("form-alert");

  function setAlert(type, message) {
    if (!message) {
      formAlert.textContent = "";
      formAlert.className = "alert hidden";
      return;
    }
    formAlert.textContent = message;
    formAlert.className = `alert alert-${type}`;
  }

  function setFieldError(input, errorId, message) {
    const errorEl = document.getElementById(errorId);
    if (errorEl) {
      errorEl.textContent = message || "";
    }
    input.classList.toggle("is-invalid", Boolean(message));
  }

  const params = new URLSearchParams(window.location.search);
  const prefillEmail = params.get("email");
  if (prefillEmail) {
    emailInput.value = prefillEmail;
  }
  if (params.get("registered") === "1") {
    setAlert("success", "Registration complete. Please sign in with your credentials.");
  } else if (params.get("reset") === "1") {
    setAlert("success", "Your password has been reset. Sign in with your new password.");
  }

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

  function validateForm() {
    setFieldError(emailInput, "email-error", "");
    setFieldError(passwordInput, "password-error", "");
    let valid = true;

    const email = emailInput.value.trim();
    const password = passwordInput.value;

    if (!email) {
      setFieldError(emailInput, "email-error", "Email address is required.");
      valid = false;
    } else if (!emailInput.checkValidity()) {
      setFieldError(emailInput, "email-error", "Please enter a valid email address.");
      valid = false;
    }

    if (!password) {
      setFieldError(passwordInput, "password-error", "Password is required.");
      valid = false;
    }

    return valid;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setAlert("", "");

    if (!validateForm()) {
      return;
    }

    submitBtn.disabled = true;
    submitBtn.textContent = "Signing in...";

    try {
      const tokenResponse = await window.CertiFlowAPI.loginUser({
        email: emailInput.value.trim(),
        password: passwordInput.value,
      });
      window.CertiFlowAuth.setAuthSession(tokenResponse);
      window.location.href = "index.html";
    } catch (error) {
      setAlert("error", error.message || "Sign in failed. Please check your credentials.");
      submitBtn.disabled = false;
      submitBtn.textContent = "Sign In";
    }
  });
});

