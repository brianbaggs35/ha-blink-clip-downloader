import { useToastStore } from '../stores/toast'

/** Copy *text* to the clipboard and say so in a toast.
 *
 *  The Clipboard API is missing or refused on a plain-http page and in some
 *  embedded webviews, so a failure puts the text itself in the (error) toast
 *  where it can still be read, the same fallback the Library's path button
 *  uses. Returns whether the copy worked.
 */
export async function copyText(text: string, successMessage: string): Promise<boolean> {
  const toast = useToastStore()
  try {
    await navigator.clipboard.writeText(text)
    toast.show(successMessage)
    return true
  } catch {
    toast.show(text, true)
    return false
  }
}
