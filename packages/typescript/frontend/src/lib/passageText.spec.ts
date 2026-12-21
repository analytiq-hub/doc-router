import { describe, expect, it } from 'vitest'

import { queryTerms, segments, snippet, squeezeBlankLines, termPattern } from './passageText'

describe('passage text', () => {
  it('squeezes runs of blank lines and trailing spaces', () => {
    expect(squeezeBlankLines('Strategic report  \n\n\n\nRisk\r\n\r\n\r\nGovernance\n')).toBe('Strategic report\n\nRisk\n\nGovernance')
  })

  it("takes the query's words worth marking, a code by its parts", () => {
    expect(queryTerms('What is the deductible for water damage?')).toEqual(['deductible', 'water', 'damage'])
    expect(queryTerms('CLM-20931')).toEqual(['clm', '20931'])
    expect(queryTerms('a I')).toEqual([])
  })

  it('keeps a number whole, as the search does', () => {
    expect(queryTerms('7,299')).toEqual(['7,299'])
    expect(queryTerms('rate 3.5 on 7 days')).toEqual(['rate', '3.5', '7', 'days'])
  })

  it('marks the terms as whole words, whatever the case', () => {
    const marks = (text: string, terms: string[]) =>
      segments(text, termPattern(terms))
        .filter((s) => s.marked)
        .map((s) => s.text)
    expect(marks('Claims paid. Reclaim nothing. CLAIM, claim.', ['claim'])).toEqual(['CLAIM', 'claim'])
    // A number inside a longer one is not it.
    expect(marks('Total 7,624,299 and 7,299 and 17,299 and 7,2990 (7,299).', ['7,299'])).toEqual(['7,299', '7,299'])
    expect(marks('7,624,299 or 299.5 or 299', ['299'])).toEqual(['299'])
    expect(segments('plain', null)).toEqual([{ text: 'plain', marked: false }])
    expect(segments('x.y', termPattern(['x.y']))).toEqual([{ text: 'x.y', marked: true }]) // escaped
  })

  it('shows the lines around the first match, else the first lines', () => {
    const lines = Array.from({ length: 30 }, (_, i) => `line ${i}`)
    lines[20] = 'the deductible is 500'
    const text = lines.join('\n')
    const around = snippet(text, termPattern(['deductible']))
    expect(around.text.split('\n')[0]).toBe('line 18')
    expect(around.text).toContain('the deductible is 500')
    expect([around.before, around.after, around.found]).toEqual([true, true, true])
    const none = snippet(text, termPattern(['flood']))
    expect(none.text.split('\n')[0]).toBe('line 0')
    expect([none.before, none.after, none.found]).toEqual([false, true, false])
    const short = snippet('one\ntwo', termPattern(['two']))
    expect([short.text, short.before, short.after, short.found]).toEqual(['one\ntwo', false, false, true])
    // A long paragraph on one line is cut around the word, about 900 characters of it.
    const long = 'Filler words here. '.repeat(200) + 'The deductible applies. ' + 'More filler. '.repeat(100)
    const cut = snippet(long, termPattern(['deductible']))
    expect(cut.text).toContain('The deductible applies.')
    expect(cut.text.length).toBeLessThanOrEqual(900)
    expect([cut.before, cut.after]).toEqual([true, true])
    // Near the end the window stays full.
    expect(snippet(text.replace('line 29', 'last deductible'), termPattern(['last'])).text.split('\n')).toHaveLength(8)
  })
})
