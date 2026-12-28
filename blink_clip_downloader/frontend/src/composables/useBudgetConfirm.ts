import { getAiBudget } from '../api/budget'
import { useConfirm } from './useConfirm'

/** Analysis a person asks for still runs once the monthly budget is used up,
 *  but only after they say so. Resolves `true` when it should go ahead, which
 *  includes when the budget cannot be read: a failed check must not take the
 *  button away. */
export function useBudgetConfirm() {
  const confirm = useConfirm()
  return async (): Promise<boolean> => {
    let spent = false
    try {
      const budget = await getAiBudget()
      spent = budget.paused === true || budget.escalation_paused === true
    } catch {
      /* go ahead */
    }
    if (!spent) return true
    return confirm(
      "This month's AI budget is used up. Analyzing now costs more than the budget allows. Analyze anyway?",
      'AI budget used up',
    )
  }
}
