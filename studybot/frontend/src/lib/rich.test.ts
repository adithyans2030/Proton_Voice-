import { describe, expect, it } from "vitest"
import type { InlineToken } from "./rich"
import { parseInline, parseRich, speakable, splitSentences } from "./rich"

/** The header cells in these table fixtures are always plain text — a small helper beats casting
 * at every call site. */
function textOf(token: InlineToken): string {
  if (token.t !== "text") throw new Error(`expected a text token, got ${token.t}`)
  return token.v
}

describe("parseInline", () => {
  it("finds bold, code, citations, and plain text in order", () => {
    expect(parseInline("Use **log_param** or `mlflow.log_params` [1][2] now")).toEqual([
      { t: "text", v: "Use " },
      { t: "strong", v: "log_param" },
      { t: "text", v: " or " },
      { t: "code", v: "mlflow.log_params" },
      { t: "text", v: " " },
      { t: "cite", n: 1 },
      { t: "cite", n: 2 },
      { t: "text", v: " now" },
    ])
  })

  it("splits a grouped citation into separate cite tokens", () => {
    expect(
      parseInline("true [1, 3]; also [2;4]")
        .filter((t) => t.t === "cite")
        .map((t) => (t as { n: number }).n),
    ).toEqual([1, 3, 2, 4])
  })

  it("leaves brackets that aren't citations as plain text", () => {
    expect(parseInline("array[i] and [note]")).toEqual([{ t: "text", v: "array[i] and [note]" }])
  })
})

describe("parseRich", () => {
  it("treats HTML as data, never markup", () => {
    const blocks = parseRich("<img src=x onerror=alert(1)> and <script>alert(2)</script>")
    expect(blocks).toHaveLength(1)
    expect(blocks[0]).toMatchObject({
      inline: [{ t: "text", v: "<img src=x onerror=alert(1)> and <script>alert(2)</script>" }],
    })
  })

  it("recognises paragraphs, headings, bullet and numbered lists", () => {
    const blocks = parseRich("# Title\nIntro line\n\n- one\n- two [1]\n\n1. first\n2) second")
    expect(blocks.map((b) => b.type)).toEqual(["h", "p", "ul", "ol"])
    expect(blocks[2]).toMatchObject({ items: expect.arrayContaining([]) })
    if (blocks[2].type === "ul") {
      expect(blocks[2].items).toHaveLength(2)
      expect(blocks[2].items[1].at(-1)).toEqual({ t: "cite", n: 1 })
    }
    if (blocks[3].type === "ol") expect(blocks[3].items).toHaveLength(2)
  })

  it("keeps fenced code verbatim, including markup and unclosed fences", () => {
    const closed = parseRich('before\n```python\nx = "**not bold**" # [1]\n```\nafter')
    expect(closed.map((b) => b.type)).toEqual(["p", "pre", "p"])
    expect(closed[1]).toMatchObject({ text: 'x = "**not bold**" # [1]' })

    const open = parseRich("```\nnever closed")
    expect(open).toEqual([{ type: "pre", text: "never closed" }])
  })

  it("parses a markdown table with a header row", () => {
    const [table] = parseRich(
      "| Method | Pixels |\n|---|---|\n| Bilinear | 4 |\n| Bicubic | 16 [1] |",
    )
    if (table.type !== "table") throw new Error("expected a table")
    expect(table.head?.map((c) => textOf(c[0]))).toEqual(["Method", "Pixels"])
    expect(table.rows).toHaveLength(2)
    expect(table.rows[1][1]).toEqual([
      { t: "text", v: "16 " },
      { t: "cite", n: 1 },
    ])
  })

  it("handles a table with no header row, and a pipe in an ordinary sentence", () => {
    const [table] = parseRich("| a | b |\n| c | d |")
    if (table.type !== "table") throw new Error("expected a table")
    expect(table.head).toBeNull()
    expect(table.rows).toHaveLength(2)
    expect(parseRich("use a | pipe here")[0].type).toBe("p")
  })

  it("never throws on empty or odd input", () => {
    expect(parseRich("")).toEqual([])
    expect(parseRich(null)).toEqual([])
    expect(() => parseRich("**unclosed and `unclosed and [1 and | | |\r\n\r\n```")).not.toThrow()
  })
})

describe("speakable", () => {
  it("drops citation markers, code, urls and markdown symbols", () => {
    expect(speakable("Bicubic uses **16 pixels** [1][2] and is smoother [3, 4].")).toBe(
      "Bicubic uses 16 pixels and is smoother .",
    )
    expect(speakable("Use `mlflow.log_param` here.")).toBe("Use mlflow.log param here.")
    expect(speakable("See https://www.youtube.com/watch?v=abc for more")).toBe("See for more")
    expect(speakable("- first point\n- second point")).toBe("first point second point")
    expect(speakable("## Heading\n1. one\n2) two")).toBe("Heading one two")
    expect(speakable("| a | b |")).toBe("a b")
  })

  it("skips code blocks entirely and returns '' when nothing speakable remains", () => {
    expect(speakable('Before\n```python\nprint("x")\n```\nAfter')).toBe("Before After")
    expect(speakable("```never closed\ncode")).toBe("")
    expect(speakable("[1][2]")).toBe("")
    expect(speakable("   ")).toBe("")
    expect(speakable(null)).toBe("")
  })
})

describe("splitSentences", () => {
  it("separates finished sentences from the unfinished tail", () => {
    expect(splitSentences("First one. Second one! Third is unfin")).toEqual([
      ["First one.", " Second one!"],
      " Third is unfin",
    ])
    expect(splitSentences("no end yet")).toEqual([[], "no end yet"])
    expect(splitSentences("line one\nline two")).toEqual([["line one\n"], "line two"])
  })

  it("doesn't split on decimals or short abbreviation-like tokens", () => {
    expect(splitSentences("It has 3.5 million pixels. Next")).toEqual([
      ["It has 3.5 million pixels."],
      " Next",
    ])
    expect(splitSentences("A 4x4 grid")).toEqual([[], "A 4x4 grid"])
  })

  it("yields the same sentences whether streamed in small pieces or given all at once", () => {
    const text = "Alpha is first. Beta is second! Gamma? Delta finishes here.\nEpsilon"
    const spoken: string[] = []
    let buffer = ""
    for (const piece of text.match(/.{1,4}/gs) ?? []) {
      buffer += piece
      const [done, rest] = splitSentences(buffer)
      spoken.push(...done)
      buffer = rest
    }
    spoken.push(buffer)
    expect(spoken.join("")).toBe(text)
  })
})
