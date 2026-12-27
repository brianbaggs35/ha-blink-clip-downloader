import { describe, expect, it } from 'vitest'
import type { AiStatus, CameraConfig, FaceEnrollment } from '../../api/types'
import { aiSummary, enrolledPeople, initials, listed, setupSteps } from './insightsFigures'

const camera = (name: string, extra: Partial<CameraConfig> = {}): CameraConfig => ({
  camera: name,
  description: '',
  custom_prompt: '',
  is_car_camera: false,
  car_zone: null,
  ...extra,
})

const status = (extra: Partial<AiStatus>) => extra as AiStatus

describe('enrolledPeople', () => {
  it('counts everyone once, however many photos they have', () => {
    const faces = [{ name: 'Riley' }, { name: 'Amy' }, { name: 'Riley' }] as FaceEnrollment[]
    expect(enrolledPeople(faces)).toEqual(['Amy', 'Riley'])
  })
})

describe('initials', () => {
  it('takes the first and last word, or the first two letters', () => {
    expect(initials('Amy Jane Ross')).toBe('AR')
    expect(initials(' riley ')).toBe('RI')
  })
})

describe('setupSteps', () => {
  const done = (input: Partial<Parameters<typeof setupSteps>[0]>) =>
    setupSteps({ status: null, configs: [], carDescription: '', people: [], ...input })
      .filter((step) => step.done)
      .map((step) => step.key)

  it('has nothing done on a new install', () => {
    expect(done({})).toEqual([])
  })

  it('needs the AI to be reachable, not only set up', () => {
    expect(done({ status: status({ enabled: true, ai_online: false }) })).toEqual([])
    expect(done({ status: status({ enabled: true, ai_online: true }) })).toEqual(['ai'])
  })

  it('needs a description on every camera the AI looks at, and no other', () => {
    const described = camera('Front', { description: 'The porch' })
    expect(done({ configs: [described, camera('Yard')] })).toEqual([])
    expect(done({ configs: [described, camera('Yard', { auto_analyze: false })] })).toEqual(['cameras'])
  })

  it('needs both a described car and a marked place for it', () => {
    const zoned = camera('Drive', { auto_analyze: false, car_zone: { x: 0, y: 0, w: 1, h: 1 } as never })
    expect(done({ configs: [zoned] })).toEqual([])
    expect(done({ configs: [zoned], carDescription: 'Silver sedan' })).toEqual(['car'])
  })

  it('counts faces once somebody is enrolled, and leaves the step out where it cannot run', () => {
    expect(done({ people: ['Amy'] })).toEqual(['faces'])
    expect(setupSteps({ status: null, configs: [], carDescription: '', people: null })).toHaveLength(3)
  })
})

describe('aiSummary', () => {
  it('says when there is no AI, and whether it answers', () => {
    expect(aiSummary(null).state).toBe('Off')
    expect(aiSummary(status({ enabled: false })).state).toBe('Off')
    expect(aiSummary(status({ enabled: true, provider: 'openai', model: 'gpt-x', ai_online: true }))).toEqual({
      model: 'OpenAI (GPT) · gpt-x',
      state: 'Online',
      severity: 'success',
    })
    expect(aiSummary(status({ enabled: true, provider: 'moondream_cloud' }))).toEqual({
      model: 'Moondream Cloud',
      state: 'Offline',
      severity: 'danger',
    })
  })
})

describe('listed', () => {
  it('names a few and counts the rest', () => {
    expect(listed(['a', 'b'])).toBe('a, b')
    expect(listed(['a', 'b', 'c', 'd'])).toBe('a, b and 2 more')
  })
})
