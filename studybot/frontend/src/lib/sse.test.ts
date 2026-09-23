import { describe, expect, it } from "vitest"
import { parseJSON, readSSE } from "./sse"

/** A Response whose body streams the given chunks one at a time — including a chunk boundary
 * landing in the middle of a frame, the real-world case that breaks a naive `split("\n\n")`. */
function responseFromChunks(chunks: string[]): Response {
  const encoder = new TextEncoder()
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
  return new Response(stream)
}

async function collect(response: Response) {
  const frames = []
  for await (const frame of readSSE(response)) frames.push(frame)
  return frames
}

describe("readSSE", () => {
  it("parses a simple event/data frame", async () => {
    const frames = await collect(responseFromChunks(['event: sources\ndata: {"n":1}\n\n']))
    expect(frames).toEqual([{ event: "sources", data: '{"n":1}' }])
  })

  it("reassembles a frame split across two stream chunks", async () => {
    const frames = await collect(
      responseFromChunks(["event: tok", 'en\ndata: {"text":"hi"}\n', "\n"]),
    )
    expect(frames).toEqual([{ event: "token", data: '{"text":"hi"}' }])
  })

  it("parses multiple frames in one chunk, in order", async () => {
    const frames = await collect(
      responseFromChunks(["event: a\ndata: 1\n\nevent: b\ndata: 2\n\nevent: c\ndata: 3\n\n"]),
    )
    expect(frames.map((f) => f.event)).toEqual(["a", "b", "c"])
  })

  it("ignores keep-alive comment lines", async () => {
    const frames = await collect(responseFromChunks([": keep-alive\n\nevent: done\ndata: {}\n\n"]))
    expect(frames).toEqual([{ event: "done", data: "{}" }])
  })

  it("defaults to a 'message' event when none is given", async () => {
    const frames = await collect(responseFromChunks(["data: hello\n\n"]))
    expect(frames[0].event).toBe("message")
  })

  it("yields nothing for a response with no body", async () => {
    const frames = await collect(new Response(null))
    expect(frames).toEqual([])
  })
})

describe("parseJSON", () => {
  it("parses a frame's data as JSON", () => {
    expect(parseJSON<{ n: number }>({ event: "x", data: '{"n":5}' })).toEqual({ n: 5 })
  })
})
