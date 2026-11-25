export class ApiError extends Error {
  status: number;
  code: string;
  body: unknown;
  constructor(status: number, code: string, message: string, body: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.body = body;
  }
}

function readCsrfCookie(): string {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

/** Django rotates the CSRF token at login, so it must be read fresh from the cookie on every unsafe
 *  request. Only when no cookie exists yet do we ask the server to set one. */
async function currentCsrf(): Promise<string> {
  let token = readCsrfCookie();
  if (!token) {
    const r = await fetch("/api/v1/auth/csrf/", { credentials: "same-origin" });
    token = readCsrfCookie() || (await r.json()).csrf_token;
  }
  return token;
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (init.json !== undefined) headers.set("Content-Type", "application/json");
  if (method !== "GET" && method !== "HEAD") headers.set("X-CSRFToken", await currentCsrf());
  const res = await fetch(`/api/v1${path}`, {
    ...init,
    method,
    headers,
    credentials: "same-origin",
    body: init.json !== undefined ? JSON.stringify(init.json) : init.body,
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : `Request failed (${res.status})`;
    throw new ApiError(res.status, body?.code ?? "error", detail, body);
  }
  return body as T;
}

export interface Page<T> {
  count: number;
  results: T[];
}
