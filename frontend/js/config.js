// Frontend runtime configuration (never store backend secrets or env variables here).
(function () {
  const isLocalHost =
    window.location.hostname === "localhost" ||
    window.location.hostname === "127.0.0.1" ||
    !window.location.hostname;

  const defaultApiBase =
    window.location.protocol === "file:"
      ? "http://127.0.0.1:8000"
      : window.location.port === "8000"
        ? window.location.origin
        : isLocalHost
          ? "http://127.0.0.1:8000"
          : `${window.location.protocol}//${window.location.hostname}:8000`;

  window.CertiFlowConfig = {
    API_BASE_URL: (window.CERTIFLOW_API_BASE || defaultApiBase).replace(/\/+$/, ""),
  };
})();

