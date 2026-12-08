// Registration form validation and API submission.
document.addEventListener("DOMContentLoaded", () => {
  if (window.CertiFlowAuth.redirectIfAuthenticated()) {
    return;
  }

  const form = document.getElementById("register-form");
  const fullNameInput = document.getElementById("full-name");
  const emailInput = document.getElementById("email");
  const passwordInput = document.getElementById("password");
  const confirmPasswordInput = document.getElementById("confirm-password");
  const submitBtn = document.getElementById("register-submit");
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

  function clearFieldErrors() {
    setFieldError(fullNameInput, "full-name-error", "");
    setFieldError(emailInput, "email-error", "");
    setFieldError(passwordInput, "password-error", "");
    setFieldError(confirmPasswordInput, "confirm-password-error", "");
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
    clearFieldErrors();
    let valid = true;

    const fullName = fullNameInput.value.trim();
    const email = emailInput.value.trim();
    const password = passwordInput.value;
    const confirmPassword = confirmPasswordInput.value;

    if (!fullName) {
      setFieldError(fullNameInput, "full-name-error", "Full name is required.");
      valid = false;
    } else if (fullName.length > 255) {
      setFieldError(fullNameInput, "full-name-error", "Full name must be 255 characters or less.");
      valid = false;
    }

    if (!email) {
      setFieldError(emailInput, "email-error", "Email address is required.");
      valid = false;
    } else if (!emailInput.checkValidity()) {
      setFieldError(emailInput, "email-error", "Please enter a valid email address.");
      valid = false;
    }

    if (password.length < 8) {
      setFieldError(
        passwordInput,
        "password-error",
        "Password must be at least 8 characters long."
      );
      valid = false;
    } else if (password.length > 128) {
      setFieldError(
        passwordInput,
        "password-error",
        "Password must be 128 characters or less."
      );
      valid = false;
    }

    if (confirmPassword !== password) {
      setFieldError(
        confirmPasswordInput,
        "confirm-password-error",
        "Passwords do not match."
      );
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
    submitBtn.textContent = "Creating account...";

    try {
      const createdUser = await window.CertiFlowAPI.registerUser({
        full_name: fullNameInput.value.trim(),
        email: emailInput.value.trim(),
        password: passwordInput.value,
      });

      setAlert(
        "success",
        "Account created successfully! Redirecting you to the login page..."
      );
      const nextEmail = encodeURIComponent(createdUser.email || emailInput.value.trim());
      window.setTimeout(() => {
        window.location.href = `login.html?registered=1&email=${nextEmail}`;
      }, 900);
    } catch (error) {
      setAlert("error", error.message || "Registration failed. Please try again.");
      submitBtn.disabled = false;
      submitBtn.textContent = "Create Account";
    }
  });
});

