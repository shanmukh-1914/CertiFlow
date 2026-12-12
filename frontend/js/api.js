// Shared HTTP API client for CertiFlow backend endpoints.
(function () {
  function extractApiErrorMessage(payload, fallbackMessage) {
    if (!payload) {
      return fallbackMessage;
    }
    if (typeof payload.detail === "string" && payload.detail.trim()) {
      return payload.detail;
    }
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      const messages = payload.detail
        .map((item) => {
          const field = Array.isArray(item.loc)
            ? item.loc.filter((part) => part !== "body").join(".")
            : "";
          const msg = item.msg || "Invalid value";
          return field ? `${field}: ${msg}` : msg;
        })
        .filter(Boolean);
      if (messages.length > 0) {
        return messages.join(" ");
      }
    }
    if (typeof payload.message === "string" && payload.message.trim()) {
      return payload.message;
    }
    return fallbackMessage;
  }

  async function apiRequest(path, options = {}) {
    const baseUrl = window.CertiFlowConfig.API_BASE_URL;
    const url = `${baseUrl}${path}`;

    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };

    if (options.token) {
      headers.Authorization = `Bearer ${options.token}`;
    }

    let response;
    try {
      response = await fetch(url, {
        method: options.method || "GET",
        headers,
        body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
        signal: options.signal,
      });
    } catch (networkError) {
      console.error("[CertiFlowAPI] Network error for", options.method || "GET", url, networkError);
      const error = new Error(
        "Unable to reach the CertiFlow API server. Verify the backend is running."
      );
      error.status = 0;
      error.url = url;
      error.cause = networkError;
      throw error;
    }

    let payload = null;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      try {
        payload = await response.json();
      } catch (_parseError) {
        payload = null;
      }
    }

    if (!response.ok) {
      const message = extractApiErrorMessage(
        payload,
        `Request failed with status ${response.status}.`
      );
      const error = new Error(message);
      error.status = response.status;
      error.payload = payload;
      throw error;
    }

    return payload;
  }

  window.CertiFlowAPI = {
    registerUser(data) {
      return apiRequest("/api/auth/register", {
        method: "POST",
        body: data,
      });
    },
    loginUser(data) {
      return apiRequest("/api/auth/login", {
        method: "POST",
        body: data,
      });
    },
    fetchCurrentUser(token) {
      return apiRequest("/api/auth/me", {
        method: "GET",
        token,
      });
    },
    getMyPublicProfile(token) {
      return apiRequest("/api/profile/me", {
        method: "GET",
        token,
      });
    },
    updateMyPublicProfile(token, profilePublic) {
      return apiRequest("/api/profile/me", {
        method: "PATCH",
        token,
        body: { profile_public: profilePublic },
      });
    },
    regenerateMyPublicProfileLink(token) {
      return apiRequest("/api/profile/me/regenerate-link", {
        method: "POST",
        token,
      });
    },
    async fetchMyProfileAsset(token, asset) {
      if (asset !== "card.png" && asset !== "qr.png") {
        throw new Error("Unsupported profile download.");
      }
      const baseUrl = window.CertiFlowConfig.API_BASE_URL;
      const url = `${baseUrl}/api/profile/me/${asset}`;
      const headers = token ? { Authorization: `Bearer ${token}` } : {};

      let response;
      try {
        response = await fetch(url, { method: "GET", headers });
      } catch (networkError) {
        console.error("[CertiFlowAPI] Profile asset fetch network error for", url, networkError);
        const error = new Error(
          "Unable to reach the CertiFlow API server. Verify the backend is running."
        );
        error.status = 0;
        error.url = url;
        error.cause = networkError;
        throw error;
      }

      if (!response.ok) {
        let payload = null;
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
          try {
            payload = await response.json();
          } catch (_parseError) {
            payload = null;
          }
        }
        const error = new Error(
          extractApiErrorMessage(payload, `Profile download failed with status ${response.status}.`)
        );
        error.status = response.status;
        throw error;
      }

      return {
        blob: await response.blob(),
        filename:
          (response.headers.get("content-disposition") || "").match(/filename="([^"]+)"/i)?.[1] ||
          `certiflow-${asset}`,
      };
    },
    requestPasswordReset(email) {
      return apiRequest("/api/auth/forgot-password", {
        method: "POST",
        body: { email },
      });
    },
    verifyResetOTP(email, otp) {
      return apiRequest("/api/auth/verify-reset-otp", {
        method: "POST",
        body: { email, otp },
      });
    },
    resetPassword(data) {
      return apiRequest("/api/auth/reset-password", {
        method: "POST",
        body: data,
      });
    },
    changePassword(token, data, newPassword, confirmPassword) {
      const payload =
        typeof data === "string"
          ? {
              current_password: data,
              new_password: newPassword,
              confirm_password: confirmPassword !== undefined ? confirmPassword : newPassword,
            }
          : data;
      return apiRequest("/api/auth/change-password", {
        method: "POST",
        token,
        body: payload,
      });
    },
    uploadCertificates(token, files, onProgress) {
      return new Promise((resolve, reject) => {
        const baseUrl = window.CertiFlowConfig.API_BASE_URL;
        const xhr = new XMLHttpRequest();
        xhr.open("POST", `${baseUrl}/api/certificates/upload`);
        if (token) {
          xhr.setRequestHeader("Authorization", `Bearer ${token}`);
        }

        xhr.upload.addEventListener("progress", (event) => {
          if (event.lengthComputable && typeof onProgress === "function") {
            const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
            onProgress(percent);
          }
        });

        xhr.addEventListener("load", () => {
          let payload = null;
          try {
            payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
          } catch (_err) {
            payload = null;
          }

          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(payload);
            return;
          }

          const message = extractApiErrorMessage(
            payload,
            `Upload failed with status ${xhr.status}.`
          );
          const error = new Error(message);
          error.status = xhr.status;
          error.payload = payload;
          reject(error);
        });

        xhr.addEventListener("error", () => {
          console.error("[CertiFlowAPI] XHR upload network error for", `${baseUrl}/api/certificates/upload`);
          const error = new Error(
            "Unable to reach the CertiFlow API server. Verify the backend is running."
          );
          error.status = 0;
          error.url = `${baseUrl}/api/certificates/upload`;
          reject(error);
        });

        const formData = new FormData();
        files.forEach((file) => {
          formData.append("files", file);
        });
        xhr.send(formData);
      });
    },
    listCertificates(token) {
      return apiRequest("/api/certificates/", {
        method: "GET",
        token,
      });
    },
    getCertificate(token, certificateId) {
      return apiRequest(`/api/certificates/${certificateId}`, {
        method: "GET",
        token,
      });
    },
    deleteCertificate(token, certificateId) {
      return apiRequest(`/api/certificates/${certificateId}`, {
        method: "DELETE",
        token,
      });
    },
    extractCertificateAI(token, certificateId) {
      return apiRequest(`/api/certificates/${certificateId}/extract-ai`, {
        method: "POST",
        token,
      });
    },
    reviewCertificate(token, certificateId, data) {
      return apiRequest(`/api/certificates/${certificateId}/review`, {
        method: "PUT",
        token,
        body: data,
      });
    },
    verifyAuthenticity(token, certificateId, values = {}) {
      return apiRequest(`/api/certificates/${certificateId}/authenticity/verify`, {
        method: "POST",
        token,
        body: {
          credential_id: values.credential_id || null,
          verification_url: values.verification_url || null,
        },
      });
    },
    getAuthenticity(token, certificateId, options = {}) {
      return apiRequest(`/api/certificates/${certificateId}/authenticity`, {
        method: "GET",
        token,
        signal: options.signal,
      });
    },
    getAuthenticityHistory(token, certificateId) {
      return apiRequest(`/api/certificates/${certificateId}/authenticity/history`, {
        method: "GET",
        token,
      });
    },
    getSupportedIssuers() {
      return apiRequest("/api/authenticity/issuers", {
        method: "GET",
      });
    },
    renameCertificate(token, certificateId, customDisplayName) {
      return apiRequest(`/api/certificates/${certificateId}/rename`, {
        method: "PATCH",
        token,
        body: { custom_display_name: customDisplayName },
      });
    },
    semanticSearchCertificates(token, query, limit = 10) {
      return apiRequest("/api/certificates/semantic-search", {
        method: "POST",
        token,
        body: { query, limit },
      });
    },
    async exportCertificates(token, format, filters = {}) {
      const allowedFormats = new Set(["csv", "xlsx", "pdf"]);
      if (!allowedFormats.has(format)) {
        throw new Error(`Unsupported export format: ${format}`);
      }

      const params = new URLSearchParams();
      if (filters.status && filters.status !== "all") {
        params.set("status", filters.status);
      }
      if (filters.category && filters.category !== "all") {
        params.set("category", filters.category);
      }
      if (filters.search && filters.search.trim()) {
        params.set("search", filters.search.trim());
      }
      if (filters.sort) {
        params.set("sort", filters.sort);
      }

      const queryString = params.toString();
      const baseUrl = window.CertiFlowConfig.API_BASE_URL;
      const url = `${baseUrl}/api/certificates/export/${format}${queryString ? `?${queryString}` : ""}`;

      const headers = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }

      let response;
      try {
        response = await fetch(url, { method: "GET", headers });
      } catch (networkError) {
        console.error("[CertiFlowAPI] Blob fetch network error for", url, networkError);
        const error = new Error(
          "Unable to reach the CertiFlow API server. Verify the backend is running."
        );
        error.status = 0;
        error.url = url;
        error.cause = networkError;
        throw error;
      }

      if (!response.ok) {
        let payload = null;
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
          try {
            payload = await response.json();
          } catch (_parseError) {
            payload = null;
          }
        }
        const message = extractApiErrorMessage(
          payload,
          `Export failed with status ${response.status}.`
        );
        const error = new Error(message);
        error.status = response.status;
        throw error;
      }

      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") || "";
      const filenameMatch = disposition.match(/filename="([^"]+)"/i);
      const filename = filenameMatch ? filenameMatch[1] : `certiflow_certificates.${format}`;

      const objectUrl = window.URL.createObjectURL(blob);
      try {
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
      } finally {
        window.URL.revokeObjectURL(objectUrl);
      }

      return filename;
    },
    async fetchCertificateBlob(token, certificateId, endpoint = "file") {
      const baseUrl = window.CertiFlowConfig.API_BASE_URL;
      const url = `${baseUrl}/api/certificates/${certificateId}/${endpoint}`;
      const headers = {};
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }

      let response;
      try {
        response = await fetch(url, { method: "GET", headers });
      } catch (networkError) {
        console.error("[CertiFlowAPI] Blob fetch network error for", url, networkError);
        const error = new Error(
          "Unable to reach the CertiFlow API server. Verify the backend is running."
        );
        error.status = 0;
        error.url = url;
        error.cause = networkError;
        throw error;
      }

      if (!response.ok) {
        const error = new Error(`Unable to load certificate (${response.status}).`);
        error.status = response.status;
        throw error;
      }

      const blob = await response.blob();
      return {
        blob,
        contentType: response.headers.get("content-type") || blob.type || "",
      };
    },
  };
})();

