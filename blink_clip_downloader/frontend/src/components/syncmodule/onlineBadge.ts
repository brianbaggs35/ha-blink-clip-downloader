/**
 * The Online/Offline tag for a sync module or camera. `null` means Blink does
 * not say, which is not the same as offline.
 */
export function onlineBadge(online: boolean | null): { severity: 'success' | 'secondary'; value: string } {
  if (online === null) return { severity: 'secondary', value: 'Status unknown' }
  return online ? { severity: 'success', value: 'Online' } : { severity: 'secondary', value: 'Offline' }
}
