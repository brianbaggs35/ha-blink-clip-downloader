/// <reference types="node" />
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The text colours in base.css against the surfaces they are drawn on: WCAG
// AA asks 4.5:1. Read from the stylesheet itself, so changing a token there
// is what this checks.
const css = readFileSync(resolve(__dirname, 'assets/styles/base.css'), 'utf8')

function tokens(selector: string): Record<string, string> {
  const start = css.indexOf(`\n${selector} {`)
  const block = css.slice(start, css.indexOf('\n}', start))
  return Object.fromEntries([...block.matchAll(/(--[\w-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1], m[2]]))
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

const SURFACES = ['--bg', '--surface', '--card', '--card2', '--card-hover']
const TEXT = ['--text', '--text-dim', '--muted', '--accent-text', '--success', '--warn']

describe.each([':root', 'body.dark', 'body.light'])('%s text colours', (selector) => {
  const theme = tokens(selector)

  it.each(TEXT)('%s is readable on every surface', (name) => {
    for (const surface of SURFACES) {
      expect(contrast(theme[name], theme[surface]), `${name} on ${surface}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('has a readable danger colour on the page and card surfaces', () => {
    for (const surface of ['--bg', '--surface', '--card']) {
      expect(contrast(theme['--danger'], theme[surface]), `--danger on ${surface}`).toBeGreaterThanOrEqual(4.5)
    }
  })

  it('has readable white text on the accent bubble colour', () => {
    expect(contrast('#ffffff', theme['--accent2'] ?? theme['--accent'])).toBeGreaterThanOrEqual(4.5)
  })
})
