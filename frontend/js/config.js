// Frontend runtime configuration (never store backend secrets or env variables here).
(function () {
  const defaultApiBase =
    window.location.protocol === "file:"
      ? "http://127.0.0.1:8000"
      : window.location.port === "8000"
        ? window.location.origin
        : `${window.location.protocol}//${window.location.hostname || "127.0.0.1"}:8000`;

  window.CertiFlowConfig = {
    API_BASE_URL: (window.CERTIFLOW_API_BASE || defaultApiBase).replace(/\/+$/, ""),
  };
})();

