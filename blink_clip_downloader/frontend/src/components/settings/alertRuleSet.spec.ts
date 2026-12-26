import { describe, expect, it } from 'vitest'
import { copyRules, ruleKey, rulesToSave } from './alertRuleSet'
import { rule } from './testing'

describe('alert rule set helpers', () => {
  it('copies every level, so editing the copy leaves the original alone', () => {
    const original = { default: rule(), cameras: { Porch: rule() }, people: ['person.sam'] }

    const copy = copyRules(original)
    copy.default.away_only = true
    copy.cameras.Porch.away_only = true
    copy.people.push('person.ann')

    expect(original).toEqual({ default: rule(), cameras: { Porch: rule() }, people: ['person.sam'] })
  })

  it('finds a camera rule whatever its capitals', () => {
    const rules = { default: rule(), cameras: { 'Front door': rule() }, people: [] }

    expect(ruleKey(rules, 'Front Door')).toBe('Front door')
    expect(ruleKey(rules, 'Garage')).toBeUndefined()
  })

  it('fills in times left empty on quiet hours that are off, and only then', () => {
    const empty = { quiet_start: '', quiet_end: '' }

    const saved = rulesToSave({
      default: rule(empty),
      cameras: {
        On: rule({ ...empty, quiet_enabled: true }),
        Off: rule({ quiet_start: '01:00', quiet_end: '02:00' }),
      },
      people: [],
    })

    expect(saved.default).toEqual(rule())
    expect(saved.cameras.On.quiet_start).toBe('')
    expect(saved.cameras.Off).toEqual(rule({ quiet_start: '01:00', quiet_end: '02:00' }))
  })
})
