/* Shared session & API utilities for Model B isolated sessions */

const SESSION_KEY = 'ard_session_id';

export function getSessionId() {
  const params = new URLSearchParams(window.location.search);
  const urlSid = params.get('sessionId');
  if (urlSid && urlSid.trim()) {
    localStorage.setItem(SESSION_KEY, urlSid.trim());
    return urlSid.trim();
  }
  let stored = localStorage.getItem(SESSION_KEY);
  if (!stored) {
    stored = `room_${Math.random().toString(36).slice(2, 10)}`;
    localStorage.setItem(SESSION_KEY, stored);
  }
  return stored;
}

export function setSessionId(sid) {
  localStorage.setItem(SESSION_KEY, sid);
  const url = new URL(window.location.href);
  url.searchParams.set('sessionId', sid);
  window.history.replaceState({}, '', url.toString());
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
