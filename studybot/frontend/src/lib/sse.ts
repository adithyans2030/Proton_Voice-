/** Reads a `text/event-stream` response body into `{event, data}` frames. Used for both
 * `/api/jobs/{id}/events` (indexing progress) and `/api/chat` (POST, so the browser's built-in
 * `EventSource` — GET only — can't be used; this is the same constraint the old plain-JS
 * dashboard worked around, just as a reusable async generator instead of hand-rolled parsing). */
export interface SseFrame {
  event: string
  data: string
}

export async function* readSSE(response: Response): AsyncGenerator<SseFrame> {
  const body = response.body
  if (!body) return
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ""

  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      let boundary = buffer.indexOf("\n\n")
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary)
        buffer = buffer.slice(boundary + 2)
        const parsed = parseFrame(frame)
        if (parsed) yield parsed
        boundary = buffer.indexOf("\n\n")
      }
    }
  } finally {
    reader.releaseLock()
  }
}

function parseFrame(frame: string): SseFrame | null {
  let event = "message"
  const dataLines: string[] = []
  for (const line of frame.split("\n")) {
    if (line.startsWith(":")) continue // a keep-alive comment, e.g. ": keep-alive"
    if (line.startsWith("event:")) event = line.slice(6).trim()
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim())
  }
  if (dataLines.length === 0) return null
  return { event, data: dataLines.join("\n") }
}

export function parseJSON<T>(frame: SseFrame): T {
  return JSON.parse(frame.data) as T
}
