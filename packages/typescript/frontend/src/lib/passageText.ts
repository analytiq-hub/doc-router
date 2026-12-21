/** A search result's text for reading at a glance: blank lines squeezed, the query's words found, and
 * the stretch around the first of them. Display only: the passage itself (and what is searched) is
 * unchanged, and the passages dialog shows it exactly as stored. */

/** Runs of blank lines as one blank line, trailing spaces gone (OCR text puts blank lines between most
 * lines, which made a card mostly empty). */
export function squeezeBlankLines(text: string): string {
  return text
    .replace(/\r\n?/g, '\n')
    .replace(/[ \t]+$/gm, '')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

// Words too common to be worth marking.
const STOP_WORDS = new Set(
  'a an and are as at be by can do does for from has have how i if in is it its of on or that the their there this to was what when where which who why will with you your'.split(
    ' ',
  ),
)

/** The query's words worth marking, cut as the search's tokenizer (Unicode word rules) cuts them:
 * a number keeps its separators (7,299 and 3.5 are one word), a hyphen splits (CLM-20931 is clm and
 * 20931). Words of one letter and common words are left out; a number of any length stays. */
export function queryTerms(query: string): string[] {
  const words = query.toLowerCase().match(/\p{N}+(?:[.,]\p{N}+)*|[\p{L}\p{N}]+/gu) ?? []
  return [...new Set(words.filter((w) => (/^\p{N}/u.test(w) || w.length >= 2) && !STOP_WORDS.has(w)))]
}

const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

/** A pattern for the terms as whole words, whatever the case, as the word search matches them (no
 * stemming): "299" is not marked inside 7,624,299, nor "claim" inside "claims". Null for none. */
export function termPattern(terms: string[]): RegExp | null {
  if (!terms.length) return null
  const longestFirst = [...terms].sort((a, b) => b.length - a.length).map(escape)
  // Not inside a word, and not inside a number (a digit with a separator before or after).
  const before = '(?<![\\p{L}\\p{N}])(?<!\\p{N}[.,])'
  const after = '(?![\\p{L}\\p{N}])(?![.,]\\p{N})'
  return new RegExp(`${before}(?:${longestFirst.join('|')})${after}`, 'giu')
}

export type Segment = { text: string; marked: boolean }

/** The text cut into marked and unmarked stretches. */
export function segments(text: string, pattern: RegExp | null): Segment[] {
  if (!pattern) return [{ text, marked: false }]
  const out: Segment[] = []
  let last = 0
  for (const m of text.matchAll(new RegExp(pattern.source, pattern.flags))) {
    const start = m.index ?? 0
    if (start > last) out.push({ text: text.slice(last, start), marked: false })
    out.push({ text: m[0], marked: true })
    last = start + m[0].length
  }
  if (last < text.length) out.push({ text: text.slice(last), marked: false })
  return out
}

export const SNIPPET_LINES = 8
export const SNIPPET_CHARS = 900
const LINES_BEFORE = 2

/** The stretch worth showing at a glance: from two lines before the first marked word (else from the
 * start), at most `lines` lines and about `chars` characters, whole lines kept; a single line longer
 * than that is cut around the word. `before` and `after` say whether text was left out. */
export function snippet(
  text: string,
  pattern: RegExp | null,
  lines = SNIPPET_LINES,
  chars = SNIPPET_CHARS,
): { text: string; before: boolean; after: boolean; found: boolean } {
  const all = text.split('\n')
  const test = pattern ? new RegExp(pattern.source, pattern.flags.replace('g', '')) : null
  const first = test ? all.findIndex((line) => test.test(line)) : -1
  if (all.length <= lines && text.length <= chars) return { text, before: false, after: false, found: first >= 0 }
  let start = first > LINES_BEFORE ? first - LINES_BEFORE : 0
  while (start < first && !all[start].trim()) start += 1 // not starting on a blank line
  // The lines from there, while they fit (the marked line always does).
  let end = start
  let size = 0
  while (end < all.length && end - start < lines && (end === start || end <= first || size + all[end].length <= chars)) {
    size += all[end].length + 1
    end += 1
  }
  // Near the end, fill the window back towards the start.
  while (start > 0 && end - start < lines && size + all[start - 1].length <= chars) {
    start -= 1
    size += all[start].length + 1
  }
  let shown = all.slice(start, end).join('\n')
  let before = start > 0
  let after = end < all.length
  if (shown.length > chars) {
    // One very long line (or the marked line far down): cut around the word.
    const at = test ? Math.max(0, shown.search(test)) : 0
    const from = Math.max(0, Math.min(at - Math.floor(chars / 4), shown.length - chars))
    before = before || from > 0
    after = after || from + chars < shown.length
    shown = shown.slice(from, from + chars)
  }
  return { text: shown, before, after, found: first >= 0 }
}
