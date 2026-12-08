// Session token management and route-guard helpers.
(function () {
  const TOKEN_KEY = "certiflow_access_token";
  const USER_KEY = "certiflow_user";

  function getToken() {
    return window.sessionStorage.getItem(TOKEN_KEY);
  }

  function getStoredUser() {
    const raw = window.sessionStorage.getItem(USER_KEY);
    if (!raw) {
      return null;
    }
    try {
      return JSON.parse(raw);
    } catch (_err) {
      return null;
    }
  }

  function setAuthSession(tokenResponse) {
    if (tokenResponse && tokenResponse.access_token) {
      window.sessionStorage.setItem(TOKEN_KEY, tokenResponse.access_token);
    }
    if (tokenResponse && tokenResponse.user) {
      const safeUser = {
        id: tokenResponse.user.id,
        full_name: tokenResponse.user.full_name,
        email: tokenResponse.user.email,
        created_at: tokenResponse.user.created_at,
      };
      window.sessionStorage.setItem(USER_KEY, JSON.stringify(safeUser));
    }
  }

  function setStoredUser(user) {
    if (!user) {
      return;
    }
    const safeUser = {
      id: user.id,
      full_name: user.full_name,
      email: user.email,
      created_at: user.created_at,
    };
    window.sessionStorage.setItem(USER_KEY, JSON.stringify(safeUser));
  }

  function clearAuthSession() {
    window.sessionStorage.removeItem(TOKEN_KEY);
    window.sessionStorage.removeItem(USER_KEY);
  }

  function isAuthenticated() {
    return Boolean(getToken());
  }

  function requireAuth() {
    const token = getToken();
    if (!token) {
      window.location.replace("login.html");
      return null;
    }
    return token;
  }

  function redirectIfAuthenticated() {
    if (isAuthenticated()) {
      window.location.replace("index.html");
      return true;
    }
    return false;
  }

  function logout() {
    clearAuthSession();
    window.location.href = "login.html";
  }

  window.CertiFlowAuth = {
    getToken,
    getStoredUser,
    setAuthSession,
    setStoredUser,
    clearAuthSession,
    clearAuth: clearAuthSession,
    isAuthenticated,
    requireAuth,
    redirectIfAuthenticated,
    logout,
  };
})();

