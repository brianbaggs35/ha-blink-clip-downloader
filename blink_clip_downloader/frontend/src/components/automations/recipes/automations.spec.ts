import { describe, expect, it } from 'vitest'
import { load } from 'js-yaml'
import { AUTOMATION_RECIPES } from './automations'
import { type Recipe, type RecipeValues, defaultValues } from './types'

function recipe(id: string): Recipe {
  const found = AUTOMATION_RECIPES.find((r) => r.id === id)
  if (!found) throw new Error(`no recipe ${id}`)
  return found
}

function build(id: string, overrides: RecipeValues = {}): string {
  const r = recipe(id)
  return r.build({ ...defaultValues(r), ...overrides })
}

/** Flip every field away from its default, which is what walks the other
 * side of each build()'s optional blocks. */
function flipped(r: Recipe): RecipeValues {
  const values = defaultValues(r)
  for (const field of r.fields) {
    if (field.type === 'toggle') values[field.key] = !field.default
    else if (field.type === 'number') values[field.key] = 0
    else if (field.type === 'multiselect')
      values[field.key] = field.source === 'cameras' ? ['Front Door', 'Back Yard'] : ['pir']
    else if (field.type === 'select') values[field.key] = field.options?.[field.options.length - 1]?.value ?? ''
    else if (field.type === 'time') values[field.key] = '23:30'
    else values[field.key] = field.key === 'pause_entity' ? 'input_boolean.paused' : ''
  }
  return values
}

describe('every automation recipe', () => {
  it.each(AUTOMATION_RECIPES.map((r) => [r.id, r] as const))(
    '%s produces YAML Home Assistant can parse, with defaults and with everything flipped',
    (_id, r) => {
      for (const values of [defaultValues(r), flipped(r)]) {
        const yaml = r.build(values)
        const parsed = load(yaml) as Record<string, unknown>
        expect(parsed).toBeTypeOf('object')
        // Modern HA syntax, which is what the UI editor writes back.
        expect(parsed).toHaveProperty('triggers')
        expect(parsed).toHaveProperty('actions')
        expect(parsed.alias).toBeTypeOf('string')
        expect(yaml).not.toContain('undefined')
        expect(yaml).not.toContain('[object Object]')
      }
    },
  )

  it('has a unique id, filename and non-empty field list for each entry', () => {
    const ids = AUTOMATION_RECIPES.map((r) => r.id)
    expect(new Set(ids).size).toBe(ids.length)
    const files = AUTOMATION_RECIPES.map((r) => r.filename)
    expect(new Set(files).size).toBe(files.length)
    for (const r of AUTOMATION_RECIPES) expect(r.fields.length).toBeGreaterThan(0)
  })
})

describe('cast when a clip arrives', () => {
  it('casts the view given and takes the screen back after the delay', () => {
    const parsed = load(build('cast-on-new-clip', { stop_after: 4, view_path: 'cams' })) as {
      triggers: { event_type?: string }[]
      actions: Record<string, unknown>[]
    }
    expect(parsed.triggers[0]).toMatchObject({ event_type: 'blink_clip_downloaded' })
    expect(parsed.actions[0]).toMatchObject({
      action: 'cast.show_lovelace_view',
      data: { view_path: 'cams' },
    })
    expect(parsed.actions[1]).toEqual({ delay: '00:04:00' })
    expect(parsed.actions[2]).toMatchObject({ action: 'media_player.turn_off' })
  })

  it('leaves the feed up when no stop time is set', () => {
    const parsed = load(build('cast-on-new-clip', { stop_after: 0 })) as { actions: unknown[] }
    expect(parsed.actions).toHaveLength(1)
  })

  it('defaults to the two sources that mean something is happening now', () => {
    // Every source would put the screen up for a Sync Module backfill, which
    // is not something anyone wants to look at.
    expect(build('cast-on-new-clip')).toContain('"pir", "button_press"')
  })

  it('drops the time window entirely when both ends are cleared', () => {
    expect(build('cast-on-new-clip', { after: '', before: '' })).not.toContain('condition: time')
  })
})

describe('alert only when nobody is home', () => {
  it('counts an empty zone numerically and a person by state', () => {
    // A zone's state is how many people are in it; a person's is a string.
    const zone = load(build('suspicious-when-away')) as { conditions: Record<string, unknown>[] }
    expect(zone.conditions).toContainEqual({
      condition: 'numeric_state',
      entity_id: 'zone.home',
      below: 1,
    })

    const person = load(build('suspicious-when-away', { presence_entity: 'person.alex' })) as {
      conditions: Record<string, unknown>[]
    }
    expect(person.conditions).toContainEqual({
      condition: 'state',
      entity_id: 'person.alex',
      state: 'not_home',
    })
  })

  it('still requires the suspicious flag, so presence only narrows it', () => {
    const parsed = load(build('suspicious-when-away')) as {
      conditions: { value_template?: string }[]
    }
    expect(parsed.conditions[0].value_template).toContain('is_suspicious')
  })
})

describe('cloud backup stopped working', () => {
  it('watches the connected attribute, and the pause only when asked', () => {
    const both = load(build('cloud-backup-disconnected')) as {
      triggers: { attribute?: string; to?: unknown }[]
    }
    expect(both.triggers).toHaveLength(2)
    expect(both.triggers[0]).toMatchObject({ attribute: 'connected', to: false })
    expect(both.triggers[1]).toMatchObject({ attribute: 'uploads_paused', to: true })

    const one = load(build('cloud-backup-disconnected', { watch_paused: false })) as {
      triggers: unknown[]
    }
    expect(one.triggers).toHaveLength(1)
  })

  it('does nothing on an install that never connected a cloud account', () => {
    // `connected` is false forever there, so without this the first Home
    // Assistant restart would notify every such user.
    const parsed = load(build('cloud-backup-disconnected')) as {
      conditions: { value_template?: string }[]
    }
    expect(parsed.conditions[0].value_template).toContain("'configured'")
  })

  it('holds off for the chosen settling time, or not at all', () => {
    expect(build('cloud-backup-disconnected', { sustained: 25 })).toContain('for: "00:25:00"')
    expect(build('cloud-backup-disconnected', { sustained: 0 })).not.toContain('for:')
  })
})

describe('cloud storage threshold', () => {
  it('triggers on the percentage the user chose, not a baked-in one', () => {
    const parsed = load(build('cloud-storage-threshold', { threshold: 42 })) as {
      triggers: { entity_id?: string; above?: number }[]
    }
    expect(parsed.triggers[0]).toMatchObject({
      entity_id: 'sensor.blink_cloud_storage',
      above: 42,
    })
  })

  it('pairs the daily reminder trigger with a condition, so it only fires while still full', () => {
    const on = load(build('cloud-storage-threshold', { remind_daily: true, remind_at: '09:30' })) as {
      triggers: { at?: string }[]
      conditions: unknown[]
    }
    expect(on.triggers).toHaveLength(2)
    expect(on.triggers[1].at).toBe('09:30:00')
    expect(on.conditions).toHaveLength(1)

    const off = load(build('cloud-storage-threshold', { remind_daily: false })) as {
      triggers: unknown[]
      conditions: unknown[]
    }
    expect(off.triggers).toHaveLength(1)
    expect(off.conditions).toEqual([])
  })

  it('drops the sustained-for clause when it is set to zero', () => {
    expect(build('cloud-storage-threshold', { sustained: 0 })).not.toContain('for:')
    expect(build('cloud-storage-threshold', { sustained: 30 })).toContain('for: "00:30:00"')
  })
})

describe('local storage threshold', () => {
  it('names the basis so "80% full" is not ambiguous', () => {
    expect(build('local-storage-threshold')).toContain("'basis'")
  })
})

describe('upload backlog', () => {
  it('watches the pending_uploads attribute rather than the state', () => {
    const parsed = load(build('cloud-upload-backlog', { pending: 5 })) as {
      triggers: { attribute?: string; above?: number }[]
    }
    expect(parsed.triggers[0]).toMatchObject({ attribute: 'pending_uploads', above: 5 })
  })
})

describe('suspicious clip alert', () => {
  it('requires the suspicious flag and both numeric floors', () => {
    const yaml = build('suspicious-clip-alert', { min_confidence: 0.8, min_risk: 40 })
    expect(yaml).toContain('{{ trigger.event.data.is_suspicious }}')
    expect(yaml).toContain('(trigger.event.data.confidence | float(0)) >= 0.8')
    expect(yaml).toContain('(trigger.event.data.risk_score | float(0)) >= 40')
  })

  it('drops the risk floor at zero rather than emitting a condition that is always true', () => {
    expect(build('suspicious-clip-alert', { min_risk: 0 })).not.toContain('risk_score | float(0)) >=')
  })

  it('limits to the chosen cameras', () => {
    expect(build('suspicious-clip-alert', { cameras: ['Front Door'] })).toContain(
      'trigger.event.data.camera in ["Front Door"]',
    )
  })

  it('queues rather than dropping a second clip that arrives mid-run', () => {
    const parsed = load(build('suspicious-clip-alert')) as { mode: string; max: number }
    expect(parsed.mode).toBe('queued')
    expect(parsed.max).toBe(10)
  })
})

describe('security lights', () => {
  it('brightens lights, switches switches, and turns everything off again', () => {
    // homeassistant.turn_on forwards its data to the domain's own service,
    // so a switch called with brightness_pct is rejected outright — lights
    // and everything else have to be separate actions.
    const parsed = load(build('security-lights', { lights: 'light.a, switch.b', auto_off: 5 })) as {
      actions: { action: string; target?: { entity_id: string[] }; data?: Record<string, number> }[]
    }
    expect(parsed.actions[0]).toMatchObject({ action: 'light.turn_on' })
    expect(parsed.actions[0].target?.entity_id).toEqual(['light.a'])
    expect(parsed.actions[0].data).toMatchObject({ brightness_pct: 100 })
    expect(parsed.actions[1]).toMatchObject({ action: 'homeassistant.turn_on' })
    expect(parsed.actions[1].target?.entity_id).toEqual(['switch.b'])
    expect(parsed.actions.at(-1)).toMatchObject({ action: 'homeassistant.turn_off' })
    expect(parsed.actions.at(-1)?.target?.entity_id).toEqual(['light.a', 'switch.b'])
  })

  it('emits no brightness action at all when only switches are listed', () => {
    const parsed = load(build('security-lights', { lights: 'switch.b', auto_off: 0 })) as {
      actions: { action: string }[]
    }
    expect(parsed.actions.map((a) => a.action)).toEqual(['homeassistant.turn_on'])
  })

  it('leaves the lights on when the auto-off delay is zero', () => {
    const parsed = load(build('security-lights', { auto_off: 0 })) as { actions: unknown[] }
    expect(parsed.actions).toHaveLength(1)
  })

  it('uses a sun condition rather than fixed times when only-after-dark is on', () => {
    expect(build('security-lights', { after_dark: true })).toContain('condition: sun')
    expect(build('security-lights', { after_dark: false })).not.toContain('condition: sun')
  })
})

describe('cast the feed', () => {
  it('casts the chosen view and stops again', () => {
    const parsed = load(build('cast-security-feed', { media_player: 'media_player.hub', stop_after: 2 })) as {
      actions: { action: string; data?: Record<string, string>; delay?: string }[]
    }
    expect(parsed.actions[0]).toMatchObject({ action: 'cast.show_lovelace_view' })
    expect(parsed.actions[0].data).toMatchObject({ entity_id: 'media_player.hub' })
    expect(parsed.actions[1].delay).toBe('00:02:00')
    expect(parsed.actions[2]).toMatchObject({ action: 'media_player.turn_off' })
  })

  it('leaves the feed up when the stop delay is zero', () => {
    const parsed = load(build('cast-security-feed', { stop_after: 0 })) as { actions: unknown[] }
    expect(parsed.actions).toHaveLength(1)
  })
})

describe('announce a clip', () => {
  it('listens to the analysis event when only suspicious clips should be announced', () => {
    const suspicious = load(build('announce-clip', { suspicious_only: true })) as {
      triggers: { event_type: string }[]
    }
    expect(suspicious.triggers[0].event_type).toBe('blink_clip_analyzed')

    const all = load(build('announce-clip', { suspicious_only: false })) as {
      triggers: { event_type: string }[]
    }
    expect(all.triggers[0].event_type).toBe('blink_clip_downloaded')
  })

  it('speaks through the chosen tts entity onto the chosen speaker', () => {
    const parsed = load(build('announce-clip', { tts_entity: 'tts.piper', media_player: 'media_player.office' })) as {
      actions: { action: string; target: { entity_id: string }; data: Record<string, string> }[]
    }
    expect(parsed.actions[0].action).toBe('tts.speak')
    expect(parsed.actions[0].target.entity_id).toBe('tts.piper')
    expect(parsed.actions[0].data.media_player_entity_id).toBe('media_player.office')
  })
})

describe('new clip notification', () => {
  it('has no time condition until a time is actually given', () => {
    expect(build('new-clip-notify')).not.toContain('condition: time')
    expect(build('new-clip-notify', { after: '07:00' })).toContain('after: "07:00:00"')
  })

  it('does not invent a window from a half-typed time', () => {
    // InputMask hands over "0_:__" mid-edit; inventing 08:00 from that would
    // silently drop every notification outside it.
    expect(build('new-clip-notify', { after: '0_:__' })).not.toContain('condition: time')
  })

  it('filters by source when sources are chosen', () => {
    expect(build('new-clip-notify', { sources: ['pir', 'liveview'] })).toContain('["pir", "liveview"]')
  })
})

describe('long clip', () => {
  it('compares against the chosen duration', () => {
    expect(build('long-motion-clip', { seconds: 45 })).toContain('(trigger.event.data.duration | float(0)) > 45')
  })
})

describe('battery low', () => {
  it('gives the voltage in volts, from the hundredths the event carries', () => {
    expect(build('camera-battery-low')).toContain('({{ (trigger.event.data.battery_voltage / 100) | round(2) }} V)')
  })

  it('optionally leaves a persistent notification with a stable id per camera', () => {
    const withIt = load(build('camera-battery-low', { persistent: true })) as { actions: unknown[] }
    expect(withIt.actions).toHaveLength(2)
    expect(build('camera-battery-low', { persistent: true })).toContain('notification_id:')

    const without = load(build('camera-battery-low', { persistent: false })) as { actions: unknown[] }
    expect(without.actions).toHaveLength(1)
  })
})

describe('stalled downloader', () => {
  it('converts the chosen hours into the template threshold', () => {
    expect(build('downloader-stalled', { hours: 3 })).toContain('> 10800')
  })

  it('guards against a sensor that has never recorded a download', () => {
    expect(build('downloader-stalled')).toContain('is not none')
  })
})

describe('daily summary', () => {
  it('fires at the chosen time and reports both storage sensors', () => {
    const yaml = build('daily-summary', { at: '06:45' })
    expect(yaml).toContain('at: "06:45:00"')
    expect(yaml).toContain('sensor.blink_local_storage')
    expect(yaml).toContain('sensor.blink_cloud_storage')
  })
})

describe('creating automations in Home Assistant', () => {
  it('offers direct creation for every automation, with a unique stable id', () => {
    const ids = AUTOMATION_RECIPES.map((r) => r.create?.objectId)
    expect(ids.every((id) => typeof id === 'string' && id.startsWith('blink_'))).toBe(true)
    expect(new Set(ids).size).toBe(ids.length)
    expect(AUTOMATION_RECIPES.every((r) => r.create?.kind === 'automation')).toBe(true)
  })
})

describe('entity fields a user can mistype', () => {
  // These used to be interpolated unquoted, right beside a yamlString()'d
  // title. A colon instead of a dot ("notify: mobile_app_x") or a Jinja
  // template — both things people really type — made the whole recipe
  // unparseable YAML rather than something Home Assistant could reject
  // with a useful message.
  const awkward = [
    'notify: mobile_app_x',
    '{{ my_target }}',
    'notify.a#b',
    '*alias',
    '@thing',
    // An apostrophe used to be interpolated straight into
    // states('<entity>'), which closed the Jinja literal early; a carriage
    // return ended the folded YAML scalar and took the whole document with
    // it. Both reach here through jinjaString() now.
    "it's",
    'has\rcarriage',
  ]

  it.each(awkward)('still generates parseable YAML for a service of %o', (value) => {
    for (const r of AUTOMATION_RECIPES) {
      const keys = r.fields.filter((f) => f.type === 'text').map((f) => f.key)
      for (const key of keys) {
        const yaml = r.build({ ...defaultValues(r), [key]: value })
        expect(() => load(yaml), `${r.id}.${key}`).not.toThrow()
      }
    }
  })

  it('keeps an apostrophe inside the alarm template instead of closing it', () => {
    // The only user value the tab interpolates into a Jinja expression
    // rather than a YAML scalar, so it is the only one yamlString() does
    // not already cover.
    // armed_state 'any' is the one branch that puts the entity inside a
    // template; the others pass it through yamlString as a plain scalar.
    const yaml = build('siren-on-suspicious', {
      alarm_entity: "alarm_control_panel.brian's",
      armed_state: 'any',
    })
    const doc = load(yaml) as { conditions: { value_template: string }[] }
    const template = doc.conditions.map((c) => c.value_template).join('\n')
    expect(template).toContain(String.raw`states("alarm_control_panel.brian's")`)
  })
})

describe('activity at a marked asset', () => {
  type Parsed = {
    triggers: { event_type: string }[]
    conditions: { value_template: string }[]
    actions: { data: { title: string; message: string } }[]
  }
  const parse = (overrides: RecipeValues = {}) => load(build('asset-activity-alert', overrides)) as Parsed

  it('listens for analyzed clips about any marked asset by default, noteworthy and up', () => {
    const parsed = parse()
    expect(parsed.triggers[0].event_type).toBe('blink_clip_analyzed')
    const templates = parsed.conditions.map((c) => c.value_template)
    expect(templates[0]).toBe('{{ (trigger.event.data.assets | default([])) | count > 0 }}')
    expect(templates[1]).toBe('{{ trigger.event.data.severity in ["noteworthy", "suspicious", "critical"] }}')
    expect(templates).toHaveLength(2)
  })

  it('narrows to the chosen assets, by the names they were given', () => {
    const [assets] = parse({ assets: ['Mailbox', "Kids' bikes"] }).conditions
    expect(assets.value_template).toBe(
      `{{ (trigger.event.data.assets | default([])) | select('in', ["Mailbox", "Kids' bikes"]) | list | count > 0 }}`,
    )
  })

  it('drops the severity floor for anything at all, and can require a suspicious verdict', () => {
    const everything = parse({ min_severity: 'routine' }).conditions.map((c) => c.value_template)
    expect(everything.some((t) => t.includes('severity'))).toBe(false)
    const critical = parse({ min_severity: 'critical', only_suspicious: true }).conditions.map((c) => c.value_template)
    expect(critical).toContain('{{ trigger.event.data.severity in ["critical"] }}')
    expect(critical).toContain('{{ trigger.event.data.is_suspicious }}')
  })

  it('names the assets in the notification', () => {
    const { data } = parse().actions[0]
    expect(data.title).toBe("🛡️ Blink: {{ trigger.event.data.assets | default([]) | join(', ') }}")
    expect(data.message).toContain('{{ trigger.event.data.summary }}')
  })
})

describe('lights while a camera is flagged', () => {
  interface Parsed {
    triggers: { entity_id: string[]; to: string }[]
    conditions: Record<string, unknown>[]
    actions: { action?: string; wait_template?: string; target?: { entity_id: string[] } }[]
  }
  const parse = (values: RecipeValues = {}) => load(build('lights-while-flagged', values)) as Parsed

  it('follows the chosen cameras and waits for all of them to clear', () => {
    const parsed = parse({ cameras: ['Front Door', 'Back Yard'], lights: 'light.a, switch.b' })

    expect(parsed.triggers[0]).toMatchObject({
      entity_id: ['binary_sensor.blink_front_door_suspicious', 'binary_sensor.blink_back_yard_suspicious'],
      to: 'on',
    })
    expect(parsed.actions.map((a) => a.action)).toEqual(['homeassistant.turn_on', undefined, 'homeassistant.turn_off'])
    expect(parsed.actions[1]?.wait_template).toContain('binary_sensor.blink_back_yard_suspicious')
    expect(parsed.actions[2]?.target?.entity_id).toEqual(['light.a', 'switch.b'])
  })

  it('names every camera when none is picked, and an example before any is known', () => {
    expect(parse({ all_cameras: ['Garage'] }).triggers[0]?.entity_id).toEqual(['binary_sensor.blink_garage_suspicious'])
    expect(parse().triggers[0]?.entity_id).toEqual(['binary_sensor.blink_front_door_suspicious'])
  })

  it('can be limited to the dark hours', () => {
    expect(parse().conditions).toEqual([])
    expect(parse({ after_dark: true }).conditions).toEqual([{ condition: 'sun', after: 'sunset', before: 'sunrise' }])
  })
})

describe('connection and analysis alerts', () => {
  interface Parsed {
    triggers: { entity_id: string; to?: string[]; for?: string; above?: number }[]
  }

  it('waits out a short outage before reporting it', () => {
    const [trigger] = (load(build('blink-disconnected', { sustained: 20 })) as Parsed).triggers

    expect(trigger).toMatchObject({
      entity_id: 'binary_sensor.blink_downloader_connected',
      to: ['off', 'unavailable'],
      for: '00:20:00',
    })
    expect(build('blink-disconnected', { sustained: 0 })).not.toContain('for:')
  })

  it('watches the failed analyses count', () => {
    const [trigger] = (load(build('analysis-failures', { above: 3 })) as Parsed).triggers

    expect(trigger).toMatchObject({ entity_id: 'sensor.blink_downloader_failed_analyses', above: 3 })
  })
})
