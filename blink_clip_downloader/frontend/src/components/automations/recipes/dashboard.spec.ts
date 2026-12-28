import { describe, expect, it } from 'vitest'
import { load } from 'js-yaml'
import {
  type DashboardOptions,
  DEFAULT_DASHBOARD_OPTIONS,
  cameraEntityId,
  cameraSetupSheet,
  castScriptYaml,
  dashboardFilename,
  dashboardPath,
  dashboardRegistrationYaml,
  dashboardYaml,
  kioskUrl,
  snapshotUrl,
} from './dashboard'

function options(overrides: Partial<DashboardOptions> = {}): DashboardOptions {
  return { ...DEFAULT_DASHBOARD_OPTIONS, cameras: ['Front Door', 'Back Yard'], ...overrides }
}

describe('urls', () => {
  it('encodes a camera name with spaces into the snapshot url', () => {
    expect(snapshotUrl('http://ha.local:8099', 'Front Door')).toBe(
      'http://ha.local:8099/api/security-feed/snapshot/Front%20Door',
    )
  })

  it('tolerates a trailing slash and an empty url', () => {
    expect(snapshotUrl('http://ha.local:8099///', 'A')).toBe('http://ha.local:8099/api/security-feed/snapshot/A')
    expect(snapshotUrl('', 'A')).toContain('homeassistant.local:8099')
  })

  it('carries the access token, encoded, when there is one', () => {
    expect(snapshotUrl('http://ha.local:8099', 'A', 'a+b/c')).toBe(
      'http://ha.local:8099/api/security-feed/snapshot/A?token=a%2Bb%2Fc',
    )
  })

  it('puts the token into every camera of the setup sheet', () => {
    const sheet = cameraSetupSheet(options({ accessToken: 'tok' }))
    expect(sheet).toContain('/snapshot/Front%20Door?token=tok')
    expect(sheet).toContain('/snapshot/Back%20Yard?token=tok')
  })

  it('builds the kiosk url the iframe card embeds', () => {
    expect(kioskUrl('http://ha.local:8099')).toBe('http://ha.local:8099/?kiosk=1&tab=securityfeed')
  })

  it('predicts the entity id Home Assistant will create', () => {
    expect(cameraEntityId('Front Door')).toBe('camera.blink_front_door')
  })
})

describe('camera setup sheet', () => {
  it('lists a name, url and resulting entity per camera', () => {
    const sheet = cameraSetupSheet(options())
    expect(sheet).toContain('Name:             Blink Front Door')
    expect(sheet).toContain('/api/security-feed/snapshot/Back%20Yard')
    expect(sheet).toContain('camera.blink_back_yard')
  })

  it('says so rather than rendering an empty sheet with no cameras', () => {
    expect(cameraSetupSheet(options({ cameras: [] }))).toContain('<no cameras found>')
  })
})

describe('dashboard yaml', () => {
  it('is a valid lovelace view with one picture-entity per camera', () => {
    const parsed = load(dashboardYaml(options({ columns: 3 }))) as {
      views: { path: string; cards: { type: string; columns?: number; cards?: { entity: string }[] }[] }[]
    }
    const view = parsed.views[0]
    expect(view.path).toBe('security-feed')
    expect(view.cards[0].type).toBe('grid')
    expect(view.cards[0].columns).toBe(3)
    expect(view.cards[0].cards?.map((c) => c.entity)).toEqual(['camera.blink_front_door', 'camera.blink_back_yard'])
  })

  it('embeds this tab instead when iframe mode is chosen', () => {
    const parsed = load(dashboardYaml(options({ mode: 'iframe' }))) as {
      views: { cards: { type: string; url?: string }[] }[]
    }
    expect(parsed.views[0].cards[0]).toMatchObject({
      type: 'iframe',
      url: 'http://homeassistant.local:8099/?kiosk=1&tab=securityfeed',
    })
  })

  it('drops the storage and status cards when they are switched off', () => {
    const full = load(dashboardYaml(options())) as { views: { cards: unknown[] }[] }
    expect(full.views[0].cards).toHaveLength(3)

    const bare = load(dashboardYaml(options({ includeStorage: false, includeStatus: false }))) as {
      views: { cards: unknown[] }[]
    }
    expect(bare.views[0].cards).toHaveLength(1)
  })

  it('falls back to a placeholder camera rather than an empty grid', () => {
    expect(dashboardYaml(options({ cameras: [] }))).toContain('camera.blink_front_door')
  })

  it('falls back to the default title and path when they are cleared', () => {
    const parsed = load(dashboardYaml(options({ viewTitle: '', viewPath: '' }))) as {
      views: { title: string; path: string }[]
    }
    expect(parsed.views[0]).toMatchObject({ title: 'Blink Security', path: 'security-feed' })
  })
})

describe('cast script', () => {
  it('targets the given display and the view just generated', () => {
    const parsed = load(castScriptYaml(options({ viewPath: 'cams' }), 'media_player.hub')) as {
      blink_cast_cameras: { sequence: { data: Record<string, string> }[] }
    }
    expect(parsed.blink_cast_cameras.sequence[0].data).toMatchObject({
      entity_id: 'media_player.hub',
      view_path: 'cams',
    })
  })

  it('falls back to a placeholder display and the default view path', () => {
    const parsed = load(castScriptYaml(options({ viewPath: '' }), '')) as {
      blink_cast_cameras: { sequence: { data: Record<string, string> }[] }
    }
    expect(parsed.blink_cast_cameras.sequence[0].data).toMatchObject({
      entity_id: 'media_player.nest_hub',
      view_path: 'security-feed',
    })
  })
})

describe('a YAML dashboard of its own', () => {
  it('registers the dashboard and names the file it loads', () => {
    const yaml = dashboardRegistrationYaml(options({ dashboardPath: 'blink-cams' }))
    const parsed = load(yaml) as {
      lovelace: { dashboards: Record<string, Record<string, unknown>> }
    }
    expect(parsed.lovelace.dashboards['blink-cams']).toEqual({
      mode: 'yaml',
      filename: 'blink-cams.yaml',
      title: 'Blink Security',
      icon: 'mdi:cctv',
      show_in_sidebar: true,
    })
  })

  it('falls back to the default sidebar title when it is cleared', () => {
    const parsed = load(dashboardRegistrationYaml(options({ viewTitle: '' }))) as {
      lovelace: { dashboards: Record<string, { title: string }> }
    }
    expect(Object.values(parsed.lovelace.dashboards)[0].title).toBe('Blink Security')
  })

  it('forces a hyphen into the path, which Home Assistant requires', () => {
    // Without one, Home Assistant refuses to register the dashboard at all.
    expect(dashboardPath(options({ dashboardPath: 'blink' }))).toBe('blink-dashboard')
    expect(dashboardFilename(options({ dashboardPath: 'blink' }))).toBe('blink-dashboard.yaml')
    expect(dashboardPath(options({ dashboardPath: '' }))).toBe('blink-cameras')
  })

  it('casts the dashboard it just generated, not a hardcoded guess', () => {
    const parsed = load(
      castScriptYaml(options({ dashboardPath: 'blink-cams', viewPath: 'feed' }), 'media_player.x'),
    ) as { blink_cast_cameras: { sequence: { data: Record<string, string> }[] } }
    expect(parsed.blink_cast_cameras.sequence[0].data).toMatchObject({
      dashboard_path: 'blink-cams',
      view_path: 'feed',
    })
  })
})

describe('names that are not YAML-safe', () => {
  // A camera called "Cam #2" used to lose everything from the # onward,
  // because the interpolation was unquoted and YAML read it as a comment —
  // valid YAML, silently the wrong card title. "Garage: Side" did not parse
  // at all, and "Off"/"123" came back as a boolean/integer.
  const awkward = ['Cam #2', 'Garage: Side', "Brian's Office", 'Off', 'Yes', '123', '- dash', '@Gate']

  it.each(awkward)('keeps a camera named %o intact in the view', (name) => {
    const parsed = load(dashboardYaml(options({ cameras: [name] }))) as {
      views: { cards: { cards?: { name?: string }[] }[] }[]
    }
    const card = parsed.views[0].cards.flatMap((c) => c.cards ?? []).find((c) => 'name' in c)
    expect(card?.name).toBe(name)
  })

  it.each(awkward)('keeps a view title of %o intact', (title) => {
    const parsed = load(dashboardYaml(options({ viewTitle: title }))) as { views: { title: string }[] }
    expect(parsed.views[0].title).toBe(title)

    const registered = load(dashboardRegistrationYaml(options({ viewTitle: title }))) as {
      lovelace: { dashboards: Record<string, { title: string }> }
    }
    expect(Object.values(registered.lovelace.dashboards)[0].title).toBe(title)
  })
})

describe('suspicious activity cards', () => {
  interface Card {
    type: string
    title?: string
    entities?: { entity: string }[]
    conditions?: { entity: string; state_not: string }[]
    card?: { entity: string }
  }
  const cards = (overrides: Partial<DashboardOptions> = {}) =>
    (load(dashboardYaml(options({ includeAlerts: true, ...overrides }))) as { views: { cards: Card[] }[] }).views[0]!
      .cards
  const entities = (all: Card[]) => all.flatMap((card) => (card.entities ?? []).map((row) => row.entity))

  it('are left out unless asked for', () => {
    expect(dashboardYaml(options())).not.toContain('_suspicious')
  })

  it('shows each camera and the analysis counts', () => {
    const all = cards()

    expect(entities(all)).toEqual(
      expect.arrayContaining([
        'binary_sensor.blink_front_door_suspicious',
        'sensor.blink_front_door_last_verdict',
        'binary_sensor.blink_back_yard_suspicious',
        'binary_sensor.blink_downloader_connected',
        'sensor.blink_downloader_pending_analyses',
        'sensor.blink_downloader_failed_analyses',
      ]),
    )
    const pictures = all.filter((card) => card.type === 'conditional')
    expect(pictures.map((card) => card.card?.entity)).toEqual([
      'image.blink_front_door_last_frame',
      'image.blink_back_yard_last_frame',
    ])
    // Hidden where Home Assistant has no MQTT and so no image entity.
    expect(pictures[0]?.conditions?.[0]?.state_not).toBe('unavailable')
  })

  it('still shows an example camera before any is known', () => {
    expect(entities(cards({ cameras: [] }))).toContain('binary_sensor.blink_front_door_suspicious')
  })
})
