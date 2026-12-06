/** Empty in dev: Vite proxies `/api` to the backend (see vite.config.js). For production builds without a proxy, set VITE_API_URL. */
export const API_BASE = import.meta.env.VITE_API_URL ?? '';

export const apiUrl = (path) => `${API_BASE}${path}`;

export function isAbortLikeError(err) {
  return (
    err?.name === 'AbortError' ||
    err?.name === 'CanceledError' ||
    err?.code === 'ERR_CANCELED'
  );
}

export function formatApiError(err) {
  if (err?.name === 'TimeoutError' || err?.code === 'ECONNABORTED') {
    return 'The request timed out. Large datasets or optimizations may still be finishing on the backend.';
  }
  let msg = err?.message ?? 'Unknown error';
  const data = err?.response?.data;
  if (data && typeof data === 'object') {
    if (data.error != null) msg = String(data.error);
    else if (data.message != null) msg = String(data.message);
    else if (data.detail != null) {
      msg = typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail);
    }
  } else if (typeof data === 'string' && data.trim()) {
    msg = data;
  }
  if (!err?.response && (err?.code === 'ERR_NETWORK' || msg === 'Network Error')) {
    msg =
      'No response from the server. Check that the API is running (e.g. uvicorn on http://127.0.0.1:8000). Large CSV backtests may take several minutes — check the backend console. In development, use `npm run dev` and the Vite proxy to `/api`.';
  }
  return msg;
}

/**
 * Safely trigger a file download from a Blob without leaking object URLs or DOM nodes.
 */
export function downloadBlobSafely(blobData, filename, mimeType) {
  const blob =
    blobData instanceof Blob
      ? blobData
      : new Blob([blobData], mimeType ? { type: mimeType } : undefined);
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.rel = 'noopener';
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    link.remove();
    // Defer revocation so the browser has started reading the object URL.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
