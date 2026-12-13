import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import type { Page, Route } from '@playwright/test'

// Real media for the player specs, made by ffmpeg on the machine running
// Playwright. The Chromium Playwright ships cannot decode H.264, so everything
// here is VP9, which plays in any Chromium: what these specs prove is that the
// page hands the right bytes to the right player and that the player's controls
// drive it, not which codec the add-on's cameras produce.

/** A short VP9 MP4 clip (320x180, 15 fps) and nothing else. */
export function makeClip(seconds: number): Buffer {
  const file = join(mkdtempSync(join(tmpdir(), 'media-clip-')), 'clip.mp4')
  execFileSync('ffmpeg', [
    ...['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', `testsrc=duration=${seconds}:size=320x180:rate=15`],
    ...['-c:v', 'libvpx-vp9', '-b:v', '150k', file],
  ])
  return readFileSync(file)
}

/** Answers a media request the way the add-on's file route does: 200 with
 *  `Accept-Ranges`, or 206 with `Content-Range` for a `Range` header. Every
 *  request is passed to *seen* first. */
export async function fulfillWithRange(route: Route, body: Buffer, seen?: (range: string | null) => void) {
  const header = route.request().headers()['range'] ?? null
  seen?.(header)
  const range = /bytes=(\d+)-(\d*)/.exec(header ?? '')
  const start = range ? Number(range[1]) : 0
  const end = range?.[2] ? Math.min(Number(range[2]), body.length - 1) : body.length - 1
  await route.fulfill({
    status: range ? 206 : 200,
    headers: {
      'content-type': 'video/mp4',
      'accept-ranges': 'bytes',
      ...(range ? { 'content-range': `bytes ${start}-${end}/${body.length}` } : {}),
    },
    body: body.subarray(start, end + 1),
  })
}

/** Serves *body* for every clip's stream, counting the requests per clip id. */
export function serveClips(page: Page, body: Buffer, requests: Record<string, string[]> = {}) {
  return page.route('**/api/clips/*/stream*', (route) => {
    const id = /\/api\/clips\/([^/]+)\/stream/.exec(route.request().url())?.[1] ?? '?'
    return fulfillWithRange(route, body, (range) => (requests[id] ??= []).push(range ?? 'all'))
  })
}

export interface HlsFiles {
  /** init.mp4 and seg0.m4s ... segN.m4s, by file name. */
  files: Map<string, { type: string; body: Buffer }>
  /** How many segments there are. */
  segments: number
  /** The playlist's own target duration in seconds (every segment is this long). */
  segmentSeconds: number
}

/** A VP9 fragmented-MP4 HLS stream: *segments* segments of 2 s each. */
export function makeHls(segments: number): HlsFiles {
  const dir = mkdtempSync(join(tmpdir(), 'media-hls-'))
  execFileSync('ffmpeg', [
    ...['-y', '-loglevel', 'error', '-f', 'lavfi', '-i', `testsrc=duration=${segments * 2}:size=320x180:rate=15`],
    ...['-c:v', 'libvpx-vp9', '-b:v', '150k', '-g', '30', '-f', 'hls', '-hls_time', '2'],
    ...['-hls_playlist_type', 'vod', '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', 'init.mp4'],
    ...['-hls_segment_filename', join(dir, 'seg%d.m4s'), join(dir, 'index.m3u8')],
  ])
  const files = new Map<string, { type: string; body: Buffer }>([
    ['init.mp4', { type: 'video/mp4', body: readFileSync(join(dir, 'init.mp4')) }],
  ])
  for (let n = 0; n < segments; n++) {
    files.set(`seg${n}.m4s`, { type: 'video/iso.segment', body: readFileSync(join(dir, `seg${n}.m4s`)) })
  }
  return { files, segments, segmentSeconds: 2 }
}

/** The playlist of a stream that is still being written: the first *count*
 *  segments and no end marker, which is what live_view.py's session looks like
 *  while ffmpeg is running. */
export function livePlaylist(hls: HlsFiles, count: number): string {
  const shown = Math.min(count, hls.segments)
  const lines = [
    '#EXTM3U',
    '#EXT-X-VERSION:7',
    `#EXT-X-TARGETDURATION:${hls.segmentSeconds}`,
    '#EXT-X-MEDIA-SEQUENCE:0',
    '#EXT-X-MAP:URI="init.mp4"',
  ]
  for (let n = 0; n < shown; n++) lines.push(`#EXTINF:${hls.segmentSeconds}.000000,`, `seg${n}.m4s`)
  return lines.join('\n') + '\n'
}
