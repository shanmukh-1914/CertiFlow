// Three-step Forgot Password & Email OTP Verification flow.
document.addEventListener("DOMContentLoaded", () => {
  if (window.CertiFlowAuth.redirectIfAuthenticated()) {
    return;
  }

  const emailForm = document.getElementById("step-email-form");
  const otpForm = document.getElementById("step-otp-form");
  const passwordForm = document.getElementById("step-password-form");
  const successPanel = document.getElementById("step-success-panel");

  const emailInput = document.getElementById("reset-email");
  const otpInput = document.getElementById("otp-code");
  const newPasswordInput = document.getElementById("new-password");
  const confirmPasswordInput = document.getElementById("confirm-new-password");

  const sendOtpBtn = document.getElementById("send-otp-btn");
  const verifyOtpBtn = document.getElementById("verify-otp-btn");
  const resendOtpBtn = document.getElementById("resend-otp-btn");
  const changeEmailBtn = document.getElementById("change-email-btn");
  const resetPasswordBtn = document.getElementById("reset-password-btn");
  const returnLoginBtn = document.getElementById("return-login-btn");

  const formAlert = document.getElementById("form-alert");
  const stepSubtitle = document.getElementById("step-subtitle");
  const otpTargetEmail = document.getElementById("otp-target-email");

  const pills = [
    document.getElementById("pill-step-1"),
    document.getElementById("pill-step-2"),
    document.getElementById("pill-step-3"),
  ];

  let activeEmail = "";
  let resetToken = "";
  let cooldownTimerId = null;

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

  function updateStepper(currentStep, completedAll = false) {
    pills.forEach((pill, index) => {
      const stepNumber = index + 1;
      pill.classList.remove("active", "done");
      if (completedAll || stepNumber < currentStep) {
        pill.classList.add("done");
      } else if (stepNumber === currentStep) {
        pill.classList.add("active");
      }
    });
  }

  function showStep(stepNumber) {
    emailForm.classList.toggle("hidden", stepNumber !== 1);
    otpForm.classList.toggle("hidden", stepNumber !== 2);
    passwordForm.classList.toggle("hidden", stepNumber !== 3);
    successPanel.classList.toggle("hidden", stepNumber !== 4);

    if (stepNumber === 1) {
      stepSubtitle.textContent = "Enter your registered email address to receive a 6-digit OTP.";
      updateStepper(1, false);
    } else if (stepNumber === 2) {
      stepSubtitle.textContent = "Check your inbox and enter the 6-digit verification code.";
      updateStepper(2, false);
    } else if (stepNumber === 3) {
      stepSubtitle.textContent = "Choose a strong new password for your CertiFlow account.";
      updateStepper(3, false);
    } else {
      stepSubtitle.textContent = "Your password has been updated and active sessions were signed out.";
      updateStepper(3, true);
    }
  }

  function stopCooldownTimer() {
    if (cooldownTimerId !== null) {
      window.clearInterval(cooldownTimerId);
      cooldownTimerId = null;
    }
  }

  function startCooldownTimer(seconds) {
    stopCooldownTimer();
    let remaining = Math.max(0, Number(seconds) || 60);

    const updateLabel = () => {
      if (remaining <= 0) {
        stopCooldownTimer();
        resendOtpBtn.disabled = false;
        resendOtpBtn.textContent = "Resend code";
      } else {
        resendOtpBtn.disabled = true;
        resendOtpBtn.textContent = `Resend code in ${remaining}s`;
      }
    };

    updateLabel();
    cooldownTimerId = window.setInterval(() => {
      remaining -= 1;
      updateLabel();
    }, 1000);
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

  otpInput.addEventListener("input", () => {
    otpInput.value = otpInput.value.replace(/\D/g, "").slice(0, 6);
  });

  function validatePasswordStrength(password) {
    if (password.length < 8) {
      return "Password must be at least 8 characters long.";
    }
    if (password.length > 128) {
      return "Password must be 128 characters or less.";
    }
    if (!/[A-Z]/.test(password)) {
      return "Password must include at least one uppercase letter.";
    }
    if (!/[a-z]/.test(password)) {
      return "Password must include at least one lowercase letter.";
    }
    if (!/\d/.test(password)) {
      return "Password must include at least one number.";
    }
    if (!/[^A-Za-z0-9]/.test(password)) {
      return "Password must include at least one special character.";
    }
    return "";
  }

  emailForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setAlert("", "");
    setFieldError(emailInput, "reset-email-error", "");

    const email = emailInput.value.trim();
    if (!email) {
      setFieldError(emailInput, "reset-email-error", "Email address is required.");
      return;
    }
    if (!emailInput.checkValidity()) {
      setFieldError(emailInput, "reset-email-error", "Please enter a valid email address.");
      return;
    }

    sendOtpBtn.disabled = true;
    sendOtpBtn.textContent = "Sending code...";

    try {
      const result = await window.CertiFlowAPI.requestPasswordReset(email);
      activeEmail = email;
      resetToken = "";
      otpTargetEmail.textContent = activeEmail;
      otpInput.value = "";
      showStep(2);
      setAlert("info", result.message);
      startCooldownTimer(result.cooldown_seconds || 60);
    } catch (error) {
      setAlert("error", error.message || "Unable to request verification code.");
    } finally {
      sendOtpBtn.disabled = false;
      sendOtpBtn.textContent = "Send Verification Code";
    }
  });

  resendOtpBtn.addEventListener("click", async () => {
    if (!activeEmail || resendOtpBtn.disabled) {
      return;
    }
    setAlert("", "");
    resendOtpBtn.disabled = true;
    resendOtpBtn.textContent = "Sending...";

    try {
      const result = await window.CertiFlowAPI.requestPasswordReset(activeEmail);
      otpInput.value = "";
      setAlert("info", result.message);
      startCooldownTimer(result.cooldown_seconds || 60);
    } catch (error) {
      setAlert("error", error.message || "Please wait before requesting another code.");
      startCooldownTimer(60);
    }
  });

  changeEmailBtn.addEventListener("click", () => {
    stopCooldownTimer();
    resetToken = "";
    setAlert("", "");
    setFieldError(otpInput, "otp-code-error", "");
    showStep(1);
  });

  otpForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setAlert("", "");
    setFieldError(otpInput, "otp-code-error", "");

    const otp = otpInput.value.trim();
    if (!/^\d{6}$/.test(otp)) {
      setFieldError(otpInput, "otp-code-error", "Enter the 6-digit numeric verification code.");
      return;
    }

    verifyOtpBtn.disabled = true;
    verifyOtpBtn.textContent = "Verifying...";

    try {
      const result = await window.CertiFlowAPI.verifyResetOTP(activeEmail, otp);
      resetToken = result.reset_token;
      stopCooldownTimer();
      showStep(3);
      setAlert("success", result.message);
    } catch (error) {
      setAlert("error", error.message || "Invalid or expired verification code.");
    } finally {
      verifyOtpBtn.disabled = false;
      verifyOtpBtn.textContent = "Verify Code";
    }
  });

  passwordForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setAlert("", "");
    setFieldError(newPasswordInput, "new-password-error", "");
    setFieldError(confirmPasswordInput, "confirm-new-password-error", "");

    const newPassword = newPasswordInput.value;
    const confirmPassword = confirmPasswordInput.value;

    const strengthError = validatePasswordStrength(newPassword);
    if (strengthError) {
      setFieldError(newPasswordInput, "new-password-error", strengthError);
      return;
    }

    if (confirmPassword !== newPassword) {
      setFieldError(
        confirmPasswordInput,
        "confirm-new-password-error",
        "Passwords do not match."
      );
      return;
    }

    resetPasswordBtn.disabled = true;
    resetPasswordBtn.textContent = "Updating password...";

    try {
      const result = await window.CertiFlowAPI.resetPassword({
        email: activeEmail,
        reset_token: resetToken,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });

      resetToken = "";
      newPasswordInput.value = "";
      confirmPasswordInput.value = "";
      returnLoginBtn.href = `login.html?reset=1&email=${encodeURIComponent(activeEmail)}`;
      showStep(4);
      setAlert("success", result.message);
    } catch (error) {
      setAlert("error", error.message || "Unable to reset password.");
    } finally {
      resetPasswordBtn.disabled = false;
      resetPasswordBtn.textContent = "Reset Password";
    }
  });
});

