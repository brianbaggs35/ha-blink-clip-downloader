// Fails when what the page has to download before it can show anything has
// grown past its budget. Run after `npm run build`.
//
// The first load is whatever index.html names: the entry script, the chunks it
// preloads and its stylesheets. Everything fetched on demand (a tab's code,
// the video player) is left out, which is the point: a static import that
// pulls one of those back into the first load shows up here.

import { gzipSync } from 'node:zlib'
import { readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import process from 'node:process'

const BUDGET_BYTES = 300_000

const HERE = dirname(fileURLToPath(import.meta.url))
const STATIC = resolve(HERE, '..', '..', 'blink_downloader', 'static')

const html = readFileSync(join(STATIC, 'index.html'), 'utf8')
const files = [...html.matchAll(/(?:src|href)="\.\/(assets\/[^"]+\.(?:js|css))"/g)].map((match) => match[1])

let total = 0
for (const file of files) {
  const size = gzipSync(readFileSync(join(STATIC, file)), { level: 9 }).length
  total += size
  console.log(`  ${file}: ${(size / 1000).toFixed(1)} kB`)
}
console.log(`First load: ${(total / 1000).toFixed(1)} kB gzipped (budget ${BUDGET_BYTES / 1000} kB)`)

// An index.html that names no script would pass any budget.
if (!files.some((file) => file.endsWith('.js'))) {
  console.error('check-first-load: index.html names no script; this check needs updating')
  process.exit(1)
}
if (total > BUDGET_BYTES) {
  console.error('check-first-load: over budget. Load what was added on demand (see components/layout/lazy.ts).')
  process.exit(1)
}
