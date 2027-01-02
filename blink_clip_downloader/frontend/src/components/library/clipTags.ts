/** The stored form of a typed tag: lower case, dashes for spaces, and nothing
 *  but letters, digits, `_` and `-`. '' when nothing of it is left. */
export function normalizeTag(raw: string): string {
  return raw
    .trim()
    .toLowerCase()
    .replace(/\s+/g, '-')
    .replace(/[^a-z0-9_-]/g, '')
}
