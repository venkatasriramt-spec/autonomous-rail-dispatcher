/* Shared session & API utilities for Model B isolated sessions */

const LEGACY_SESSION_KEY = 'ard_session_id';

// Clear any legacy persisted session IDs so fresh page opens always start clean
try {
  localStorage.removeItem(LEGACY_SESSION_KEY);
} catch {
  // ignore storage errors
}

let _activeSessionId = null;

export function hasExplicitUrlSession() {
  const params = new URLSearchParams(window.location.search);
  return Boolean(params.get('sessionId')?.trim());
}

export function getSessionId() {
  const params = new URLSearchParams(window.location.search);
  const urlSid = params.get('sessionId');
  if (urlSid && urlSid.trim()) {
    _activeSessionId = urlSid.trim();
    return _activeSessionId;
  }
  if (!_activeSessionId) {
    _activeSessionId = `room_${Math.random().toString(36).slice(2, 10)}`;
  }
  return _activeSessionId;
}

export function setSessionId(sid) {
  _activeSessionId = sid || null;
  const url = new URL(window.location.href);
  if (url.searchParams.has('sessionId')) {
    if (sid) {
      url.searchParams.set('sessionId', sid);
    } else {
      url.searchParams.delete('sessionId');
    }
    window.history.replaceState({}, '', url.toString());
  }
}

export function clearSessionId(expectedSid = null) {
  if (!expectedSid || _activeSessionId === expectedSid) {
    _activeSessionId = null;
  }
}

export async function closeSession(sid) {
  if (!sid || sid === 'default') return;
  try {
    await fetch(`/api/sim/sessions/${encodeURIComponent(sid)}`, { method: 'DELETE' });
  } catch {
    // ignore cleanup errors
  }
}

export async function apiFetch(path, options = {}, sessionId = null) {
  const sid = sessionId || getSessionId();
  const sep = path.includes('?') ? '&' : '?';
  const url = `${path}${sep}sessionId=${encodeURIComponent(sid)}`;
  const res = await fetch(url, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      'X-Session-Id': sid,
      ...options.headers,
    },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

export function getWebSocketUrl(sessionId) {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws/telemetry?sessionId=${encodeURIComponent(sessionId)}`;
}

export function formatDuration(sec) {
  if (sec === null || sec === undefined || !Number.isFinite(sec)) return 'Indefinite';
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const remS = s % 60;
  if (m < 60) return remS > 0 ? `${m}m ${remS}s` : `${m}m`;
  const h = Math.floor(m / 60);
  const remM = m % 60;
  return `${h}h ${remM}m`;
}
