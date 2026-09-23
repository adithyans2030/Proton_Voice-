import { describe, expect, it } from "vitest"
import { formatRelative, parseServerTimestamp, parseUnixSeconds } from "./format"

describe("parseServerTimestamp", () => {
  it("treats SQLite's space-separated timestamp as UTC, not local time", () => {
    const date = parseServerTimestamp("2026-09-23 10:15:30")
    expect(date.toISOString()).toBe("2026-09-23T10:15:30.000Z")
  })

  it("passes a real ISO string through unchanged", () => {
    const date = parseServerTimestamp("2026-09-23T10:15:30Z")
    expect(date.toISOString()).toBe("2026-09-23T10:15:30.000Z")
  })
})

describe("parseUnixSeconds", () => {
  it("converts time.time()-style seconds (not milliseconds) to the right instant", () => {
    // A conversation/message/job timestamp, e.g. from Python's time.time() — a different shape
    // from the CURRENT_TIMESTAMP text parseServerTimestamp handles; mixing them up is the bug
    // this pair of tests exists to catch.
    expect(parseUnixSeconds(1789995330).toISOString()).toBe("2026-09-21T12:55:30.000Z")
  })
})

describe("formatRelative", () => {
  const now = new Date("2026-09-23T12:00:00Z")

  it("says 'just now' for anything under a minute", () => {
    expect(formatRelative(new Date("2026-09-23T11:59:40Z"), now)).toBe("just now")
  })

  it("uses minutes, then hours, then days as the gap grows", () => {
    expect(formatRelative(new Date("2026-09-23T11:55:00Z"), now)).toMatch(/minute/)
    expect(formatRelative(new Date("2026-09-23T09:00:00Z"), now)).toMatch(/hour/)
    expect(formatRelative(new Date("2026-09-21T12:00:00Z"), now)).toMatch(/day/)
  })

  it("falls back to a plain date (not a relative phrase) once it's a week or more old", () => {
    // Not asserting one exact string: Intl.DateTimeFormat(undefined, ...) deliberately follows
    // the runtime's own locale (§13), so the exact wording ("Sep 1, 2026" vs "1 Sept 2026", ...)
    // varies by machine on purpose.
    const result = formatRelative(new Date("2026-09-01T12:00:00Z"), now)
    expect(result).toContain("2026")
    expect(result).not.toMatch(/ago|just now/)
  })
})
