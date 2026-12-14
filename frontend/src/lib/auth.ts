const TOKEN_KEY = "slotlock.token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

export const AUTH_CLEARED_EVENT = "slotlock:auth-cleared";

export function notifyAuthCleared(): void {
  window.dispatchEvent(new Event(AUTH_CLEARED_EVENT));
}
