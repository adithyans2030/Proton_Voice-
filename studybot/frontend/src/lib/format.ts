/** The backend stores document/collection timestamps as SQLite's `CURRENT_TIMESTAMP`: a UTC
 * string like "2026-09-23 10:15:30" — no "T", no "Z". Most browsers parse that as *local* time if
 * handed to `new Date()` directly (silently wrong by your UTC offset); Safari refuses to parse it
 * at all. Converting to real ISO-8601 first fixes both. */
export function parseServerTimestamp(value: string): Date {
  return new Date(value.includes("T") ? value : `${value.replace(" ", "T")}Z`)
}

/** Conversations, messages and jobs use a *different* timestamp shape from documents/collections:
 * a `REAL` column holding `time.time()` — seconds since the epoch as a float — not the
 * `CURRENT_TIMESTAMP` text string `parseServerTimestamp` handles. Mixing the two up is a real,
 * easy-to-make bug (a `TypeError`-free one, since both take a value and return a `Date`), so this
 * gets its own name rather than overloading one function on the caller's memory of which table
 * they're looking at. */
export function parseUnixSeconds(value: number): Date {
  return new Date(value * 1000)
}

const RELATIVE = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" })
const DATE = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" })

/** "2 hours ago", "yesterday", or a plain date once it's more than a week old. */
export function formatRelative(date: Date, now = new Date()): string {
  const seconds = (date.getTime() - now.getTime()) / 1000
  const minutes = seconds / 60
  const hours = minutes / 60
  const days = hours / 24

  if (Math.abs(seconds) < 60) return "just now"
  if (Math.abs(minutes) < 60) return RELATIVE.format(Math.round(minutes), "minute")
  if (Math.abs(hours) < 24) return RELATIVE.format(Math.round(hours), "hour")
  if (Math.abs(days) < 7) return RELATIVE.format(Math.round(days), "day")
  return DATE.format(date)
}
