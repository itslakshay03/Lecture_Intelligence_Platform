/**
 * LectraAI API Client
 *
 * Talks to the FastAPI backend. Base URL defaults to the local dev server
 * (http://127.0.0.1:8000) and can be overridden at build time with
 * VITE_API_BASE_URL without any code change.
 */

function resolveApiBaseUrl() {
  const configured =
    typeof import.meta !== 'undefined' && import.meta.env && import.meta.env.VITE_API_BASE_URL;
  if (configured) return configured;

  // When the built app is served by the API itself (Docker deploy, same
  // origin), talk to that origin instead of the local dev server.
  if (typeof window !== 'undefined' && window.location && window.location.hostname) {
    const host = window.location.hostname;
    if (host !== 'localhost' && host !== '127.0.0.1') {
      return window.location.origin;
    }
  }
  return 'http://127.0.0.1:8000';
}

export const API_BASE_URL = resolveApiBaseUrl();

export const AUTH_TOKEN_KEY = 'lectra_auth_token';

/**
 * Resolves a backend-relative media path (e.g. an on-screen frame at
 * `/frames/<video>/frame_0003.jpg`) to a URL the browser can load.
 * Absolute URLs and data URIs are returned untouched.
 */
export function resolveMediaUrl(src) {
  const value = String(src || '').trim();
  if (!value) return value;
  if (/^(?:[a-z]+:)?\/\//i.test(value) || value.startsWith('data:')) return value;
  return `${API_BASE_URL.replace(/\/$/, '')}${value.startsWith('/') ? '' : '/'}${value}`;
}

/**
 * Token management utilities.
 */
export function getAuthToken() {
  try {
    return localStorage.getItem(AUTH_TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setAuthToken(token) {
  try {
    if (token) {
      localStorage.setItem(AUTH_TOKEN_KEY, token);
    } else {
      localStorage.removeItem(AUTH_TOKEN_KEY);
    }
  } catch {
    /* localStorage unavailable */
  }
}

export function clearAuthToken() {
  setAuthToken(null);
}

/**
 * Registry for centralized 401 unauthorized handling.
 */
let unauthorizedHandler = null;

export function registerUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
  return () => {
    if (unauthorizedHandler === handler) {
      unauthorizedHandler = null;
    }
  };
}

/**
 * Attaches Authorization: Bearer <token> if a token is present.
 */
export function authHeaders(existingHeaders = {}) {
  const token = getAuthToken();
  const headers = { ...existingHeaders };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

async function parseError(response, fallback) {
  const data = await response.json().catch(() => ({}));
  return new Error(data.detail || fallback || `Server returned error ${response.status}`);
}

const UNREACHABLE_MESSAGE =
  "Can't reach the LectraAI backend. Make sure the server is running, then try again.";

/**
 * fetch() wrapper with error handling, unreachable backend detection,
 * automatic Authorization header attachment, and centralized 401 handling.
 */
async function requestJson(url, options = {}) {
  const headers = authHeaders(options.headers || {});
  const mergedOptions = { ...options, headers };

  let response;
  try {
    response = await fetch(url, mergedOptions);
  } catch (err) {
    if (err instanceof TypeError) throw new Error(UNREACHABLE_MESSAGE);
    throw err;
  }

  // Intercept 401 Unauthorized globally
  if (response.status === 401 && typeof unauthorizedHandler === 'function') {
    try {
      unauthorizedHandler();
    } catch (e) {
      console.warn('Error in unauthorizedHandler:', e);
    }
  }

  return response;
}

/* =========================================================================
   AUTHENTICATION ENDPOINTS (Phase 2 & 3)
   ========================================================================= */

export async function registerApi({ name, email, password }) {
  const response = await requestJson(`${API_BASE_URL}/auth/register`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, email, password }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Registration failed');
  }

  return response.json();
}

export async function loginApi({ email, password }) {
  const response = await requestJson(`${API_BASE_URL}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Invalid email or password');
  }

  return response.json();
}

export async function fetchCurrentUserApi() {
  const response = await requestJson(`${API_BASE_URL}/auth/me`);

  if (!response.ok) {
    throw await parseError(response, 'Failed to fetch current user profile');
  }

  return response.json();
}

export async function logoutApi() {
  try {
    const response = await requestJson(`${API_BASE_URL}/auth/logout`, {
      method: 'POST',
    });
    return response.ok;
  } catch {
    return false;
  }
}

export async function fetchUserLecturesApi() {
  const response = await requestJson(`${API_BASE_URL}/lectures`);

  if (!response.ok) {
    throw await parseError(response, 'Failed to fetch user lectures');
  }

  return response.json();
}

export async function claimLocalLecturesApi(taskIds = []) {
  const response = await requestJson(`${API_BASE_URL}/lectures/claim-local`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ task_ids: taskIds }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Failed to claim local lectures');
  }

  return response.json();
}

export async function fetchDashboardStatsApi() {
  const response = await requestJson(`${API_BASE_URL}/dashboard/stats`);

  if (!response.ok) {
    throw await parseError(response, 'Failed to fetch dashboard statistics');
  }

  return response.json();
}

/* =========================================================================
   LECTURE & STUDY PACK PIPELINE ENDPOINTS
   ========================================================================= */

export async function submitYoutubeUrl(url, forceRefresh = false) {
  const response = await requestJson(`${API_BASE_URL}/youtube`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ url, force_refresh: forceRefresh }),
  });

  if (!response.ok) {
    throw await parseError(response, `Server returned error ${response.status}`);
  }

  return response.json();
}

export async function fetchTaskStatus(taskId) {
  const response = await requestJson(`${API_BASE_URL}/tasks/${taskId}`);

  if (!response.ok) {
    throw await parseError(response, `Failed to fetch status for task ${taskId}`);
  }

  const task = await response.json();
  if (task?.task_id !== taskId) {
    throw new Error('The server returned status for a different processing task.');
  }
  return task;
}

export async function fetchTaskContent(taskId, { signal } = {}) {
  const response = await requestJson(`${API_BASE_URL}/tasks/${taskId}/content`, { signal });

  if (!response.ok) {
    throw await parseError(response, `Failed to fetch study pack for task ${taskId}`);
  }

  const studyPack = await response.json();
  if (studyPack?.task_id !== taskId) {
    throw new Error('The server returned a Study Pack for a different processing task.');
  }
  return studyPack;
}

export function getDownloadUrl(taskId) {
  return `${API_BASE_URL}/download/${taskId}`;
}

/**
 * Downloads the authenticated PDF as a Blob object, ensuring Authorization
 * header is passed so protected /download/{taskId} endpoint does not 401.
 */
export async function downloadPdfBlob(taskId) {
  const response = await requestJson(`${API_BASE_URL}/download/${taskId}`);

  if (!response.ok) {
    throw await parseError(response, `Failed to download study guide PDF`);
  }

  return response.blob();
}

/* =========================================================================
   REAL USER LEARNING PROGRESS & ACTIVITY ENDPOINTS (Phase 7)
   ========================================================================= */

export async function recordLearningActivityApi({
  activityType,
  taskId = null,
  score = null,
  correctCount = null,
  totalCount = null,
  metadata = {},
}) {
  const response = await requestJson(`${API_BASE_URL}/learning/activity`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      activity_type: activityType,
      task_id: taskId,
      score,
      correct_count: correctCount,
      total_count: totalCount,
      metadata,
    }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Failed to record learning activity');
  }

  return response.json();
}

export async function fetchLearningProgressApi() {
  const response = await requestJson(`${API_BASE_URL}/learning/progress`);

  if (!response.ok) {
    throw await parseError(response, 'Failed to fetch learning progress');
  }

  return response.json();
}

/* =========================================================================
   ACCOUNT LIFECYCLE ENDPOINTS (password reset, verification, deletion)
   ========================================================================= */

export async function forgotPasswordApi({ email }) {
  const response = await requestJson(`${API_BASE_URL}/auth/forgot-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not start the password reset');
  }

  return response.json();
}

export async function resetPasswordApi({ token, newPassword }) {
  const response = await requestJson(`${API_BASE_URL}/auth/reset-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, new_password: newPassword }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not reset the password');
  }

  return response.json();
}

export async function changePasswordApi({ currentPassword, newPassword }) {
  const response = await requestJson(`${API_BASE_URL}/auth/change-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not change the password');
  }

  return response.json();
}

export async function verifyEmailApi({ token }) {
  const response = await requestJson(`${API_BASE_URL}/auth/verify-email`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not verify this email address');
  }

  return response.json();
}

export async function resendVerificationApi() {
  const response = await requestJson(`${API_BASE_URL}/auth/resend-verification`, {
    method: 'POST',
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not send the verification email');
  }

  return response.json();
}

export async function deleteAccountApi({ password }) {
  const response = await requestJson(`${API_BASE_URL}/auth/account/delete`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }),
  });

  if (!response.ok) {
    throw await parseError(response, 'Could not delete the account');
  }

  return response.json();
}
