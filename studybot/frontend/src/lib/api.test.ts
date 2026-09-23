import { afterEach, describe, expect, it, vi } from "vitest"
import { api, ApiError } from "./api"

function mockFetchOnce(response: {
  status: number
  body?: unknown
  headers?: Record<string, string>
}) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      ok: response.status >= 200 && response.status < 300,
      status: response.status,
      headers: new Headers(response.headers ?? {}),
      json: () => Promise.resolve(response.body),
    }),
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("api.get", () => {
  it("returns the parsed body on success", async () => {
    mockFetchOnce({ status: 200, body: { ok: true } })
    await expect(api.get("/api/health")).resolves.toEqual({ ok: true })
  })

  it("returns undefined for a 204 with no body", async () => {
    mockFetchOnce({ status: 204 })
    await expect(api.get("/api/auth/logout")).resolves.toBeUndefined()
  })

  it("surfaces FastAPI's plain-string detail", async () => {
    mockFetchOnce({ status: 401, body: { detail: "Wrong username or password." } })
    await expect(api.get("/api/auth/me")).rejects.toMatchObject({
      status: 401,
      message: "Wrong username or password.",
    })
  })

  it("surfaces the first message from a pydantic-style array detail", async () => {
    mockFetchOnce({
      status: 422,
      body: { detail: [{ msg: "field required", loc: ["body", "username"] }] },
    })
    await expect(api.get("/api/auth/status")).rejects.toMatchObject({ message: "field required" })
  })

  it("falls back to a generic message when the error body isn't JSON at all", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 502,
        headers: new Headers(),
        json: () => Promise.reject(new Error("not json")),
      }),
    )
    await expect(api.get("/api/health")).rejects.toMatchObject({
      status: 502,
      message: "Request failed (502).",
    })
  })

  it("carries Retry-After for the rate limiter", async () => {
    mockFetchOnce({
      status: 429,
      body: { detail: "Too many failed attempts." },
      headers: { "Retry-After": "120" },
    })
    const error = await api.get("/api/auth/login").catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).retryAfterSeconds).toBe(120)
  })
})

describe("api.post", () => {
  it("sends the body as JSON", async () => {
    mockFetchOnce({ status: 200, body: { id: 1 } })
    await api.post("/api/auth/login", { username: "a", password: "b" })
    const [, init] = vi.mocked(fetch).mock.calls[0]
    expect(init?.method).toBe("POST")
    expect(init?.body).toBe(JSON.stringify({ username: "a", password: "b" }))
  })

  it("sends no body when none is given", async () => {
    mockFetchOnce({ status: 204 })
    await api.post("/api/auth/logout")
    const [, init] = vi.mocked(fetch).mock.calls[0]
    expect(init?.body).toBeUndefined()
  })
})
