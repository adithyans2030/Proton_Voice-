/** A thin, typed wrapper around fetch for the real StudyBot API — no separate mocked contract
 * (see PLAN.md's frontend rewrite tracker for why). Session auth is a cookie the browser already
 * sends same-origin, so there's no token to attach; the only thing every call needs is JSON
 * headers and `credentials: "same-origin"` (belt-and-suspenders — same-origin is already fetch's
 * default, but explicit here since auth depends on it). */

export class ApiError extends Error {
  status: number
  retryAfterSeconds?: number

  constructor(status: number, message: string, retryAfterSeconds?: number) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.retryAfterSeconds = retryAfterSeconds
  }
}

/** FastAPI's error body is usually `{"detail": "a message"}`, but a raw pydantic validation
 * failure (a field missing entirely, not something our forms should ever send) is instead
 * `{"detail": [{"msg": "...", ...}, ...]}`. Handle both rather than showing "[object Object]". */
function extractDetail(body: unknown, fallback: string): string {
  if (typeof body !== "object" || body === null || !("detail" in body)) return fallback
  const detail = (body as { detail: unknown }).detail
  if (typeof detail === "string") return detail
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: string }
    if (typeof first.msg === "string") return first.msg
  }
  return fallback
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, {
    ...init,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...init?.headers },
  })

  if (!response.ok) {
    let body: unknown = null
    try {
      body = await response.json()
    } catch {
      // A non-JSON error body (e.g. a proxy/network failure page) — fall through to the generic message.
    }
    const retryAfter = response.headers.get("Retry-After")
    throw new ApiError(
      response.status,
      extractDetail(body, `Request failed (${response.status}).`),
      retryAfter ? Number(retryAfter) : undefined,
    )
  }

  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export const api = {
  get: <T>(path: string) => request<T>(path),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, {
      method: "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
}
