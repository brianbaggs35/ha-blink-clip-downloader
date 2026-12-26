// Pure helpers for editing the alert rules.
import type { AlertRule, AlertRuleSet } from '../../api/types'

const CLOCK_TIME = /^([01]\d|2[0-3]):[0-5]\d$/

export function copyRules(rules: AlertRuleSet): AlertRuleSet {
  return {
    default: { ...rules.default },
    cameras: Object.fromEntries(Object.entries(rules.cameras).map(([name, rule]) => [name, { ...rule }])),
    people: [...rules.people],
  }
}

/** The name *camera*'s own rule is filed under, whatever its capitals. */
export function ruleKey(rules: AlertRuleSet, camera: string): string | undefined {
  const wanted = camera.toLowerCase()
  return Object.keys(rules.cameras).find((name) => name.toLowerCase() === wanted)
}

/** Quiet hours that are off still need times the add-on accepts, so a field
 *  left empty before they were turned off cannot stop the save. */
function withUsableTimes(rule: AlertRule): AlertRule {
  if (rule.quiet_enabled) return rule
  return {
    ...rule,
    quiet_start: CLOCK_TIME.test(rule.quiet_start) ? rule.quiet_start : '22:00',
    quiet_end: CLOCK_TIME.test(rule.quiet_end) ? rule.quiet_end : '07:00',
  }
}

export function rulesToSave(rules: AlertRuleSet): AlertRuleSet {
  return {
    default: withUsableTimes(rules.default),
    cameras: Object.fromEntries(Object.entries(rules.cameras).map(([name, rule]) => [name, withUsableTimes(rule)])),
    people: rules.people,
  }
}
