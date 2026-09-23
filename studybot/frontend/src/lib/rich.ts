/** A small, dependency-free parser for the light Markdown StudyBot's answers use (headings,
 * bold, inline code, fenced code, lists, tables, `[n]` citations). Ported from the plain-JS
 * dashboard's `rich.js` (same algorithm, same test coverage) rather than pulling in
 * react-markdown + remark + rehype: chat is the single most-visited route in the app, and that
 * stack costs far more than this parser needs to for what these answers actually contain. It
 * only builds a data structure — MessageContent.tsx renders it as JSX text nodes, never
 * `dangerouslySetInnerHTML`, so model output (which may echo untrusted document text) can't
 * inject HTML. Revisit if real notes turn out to need LaTeX math (KaTeX would be added as its own
 * lazy-loaded chunk, only paid for by an answer that actually contains math). */

export type InlineToken =
  | { t: "text"; v: string }
  | { t: "strong"; v: string }
  | { t: "code"; v: string }
  | { t: "cite"; n: number }

export type Block =
  | { type: "p" | "h"; inline: InlineToken[] }
  | { type: "ul" | "ol"; items: InlineToken[][] }
  | { type: "pre"; text: string }
  | { type: "table"; head: InlineToken[][] | null; rows: InlineToken[][][] }

const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[\d+(?:\s*[,;]\s*\d+)*\])/g

export function parseInline(text: string): InlineToken[] {
  const out: InlineToken[] = []
  let last = 0
  for (const match of text.matchAll(INLINE)) {
    if (match.index > last) out.push({ t: "text", v: text.slice(last, match.index) })
    const token = match[0]
    if (token.startsWith("**")) out.push({ t: "strong", v: token.slice(2, -2) })
    else if (token.startsWith("`")) out.push({ t: "code", v: token.slice(1, -1) })
    else for (const n of token.slice(1, -1).split(/[,;]/)) out.push({ t: "cite", n: Number(n) })
    last = match.index + token.length
  }
  if (last < text.length) out.push({ t: "text", v: text.slice(last) })
  return out
}

function tableCells(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim())
}

const isSeparator = (line: string) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line)
const isTableRow = (line: string) => /^\s*\|.*\|\s*$/.test(line)

export function parseRich(text: string | null | undefined): Block[] {
  const blocks: Block[] = []
  const lines = String(text ?? "")
    .replace(/\r\n?/g, "\n")
    .split("\n")
  let list: (Block & { type: "ul" | "ol" }) | null = null
  let i = 0

  while (i < lines.length) {
    const line = lines[i]

    if (line.trim().startsWith("```")) {
      const code: string[] = []
      i += 1
      while (i < lines.length && !lines[i].trim().startsWith("```")) code.push(lines[i++])
      i += 1
      blocks.push({ type: "pre", text: code.join("\n") })
      list = null
      continue
    }

    if (isTableRow(line)) {
      const rows: string[] = []
      while (i < lines.length && isTableRow(lines[i])) rows.push(lines[i++])
      const hasHead = rows.length > 1 && isSeparator(rows[1])
      const body = rows.filter((r, idx) => !(hasHead && idx === 1) && !isSeparator(r))
      const cells = body.map((r) => tableCells(r).map(parseInline))
      blocks.push({
        type: "table",
        head: hasHead ? cells[0] : null,
        rows: hasHead ? cells.slice(1) : cells,
      })
      list = null
      continue
    }

    const bullet = line.match(/^\s*[-*•]\s+(.*)$/)
    const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/)
    if (bullet || numbered) {
      const type = bullet ? "ul" : "ol"
      if (!list || list.type !== type) {
        list = { type, items: [] }
        blocks.push(list)
      }
      list.items.push(parseInline((bullet || numbered)![1]))
      i += 1
      continue
    }

    list = null
    i += 1
    if (!line.trim()) continue
    const heading = line.match(/^#{1,4}\s+(.*)$/)
    blocks.push({ type: heading ? "h" : "p", inline: parseInline(heading ? heading[1] : line) })
  }
  return blocks
}

// ---- reading answers aloud -------------------------------------------------------------------

const CITATION = /\[\d+(?:\s*[,;]\s*\d+)*\]/g

/** What a voice should say for a piece of answer text: no citation markers, code, URLs or
 * Markdown symbols. Returns '' if nothing speakable is left. */
export function speakable(text: string | null | undefined): string {
  const cleaned = String(text ?? "")
    .replace(/```[\s\S]*?(```|$)/g, " ")
    .replace(CITATION, " ")
    .replace(/https?:\/\/\S+/g, " ")
    .replace(/`([^`]*)`/g, "$1")
    .replace(/\*\*([^*]*)\*\*/g, "$1")
    .replace(/^\s*(?:#{1,4}\s+|[-*•]\s+|\d+[.)]\s+)/gm, "")
    .replace(/[|*_#`>]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
  return /[A-Za-z0-9]/.test(cleaned) ? cleaned : ""
}

/** Splits streamed text into finished sentences plus the unfinished remainder, so speech can
 * start before the whole answer has arrived. A sentence ends at . ! ? followed by whitespace, or
 * at a newline. */
export function splitSentences(buffer: string): [string[], string] {
  const sentences: string[] = []
  let start = 0
  const end = /[.!?]+(?=\s)|\n/g
  for (let match = end.exec(buffer); match; match = end.exec(buffer)) {
    const stop = match.index + match[0].length
    sentences.push(buffer.slice(start, stop))
    start = stop
  }
  return [sentences, buffer.slice(start)]
}
