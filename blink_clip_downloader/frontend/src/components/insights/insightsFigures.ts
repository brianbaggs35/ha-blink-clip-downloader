import { providerLabel } from '../../api/constants'
import type { AiStatus, CameraConfig, FaceEnrollment } from '../../api/types'
import type { TabName } from '../layout/tabs'

/** The people enrolled for face recognition: every photo sharing a name is one. */
export function enrolledPeople(faces: FaceEnrollment[]): string[] {
  return [...new Set(faces.map((face) => face.name))].sort((a, b) => a.localeCompare(b))
}

export function initials(name: string): string {
  const words = name.trim().split(/\s+/)
  const letters = words.length > 1 ? words[0]![0]! + words.at(-1)![0]! : name.trim().slice(0, 2)
  return letters.toUpperCase()
}

export interface SetupStep {
  key: string
  title: string
  tab: TabName
  done: boolean
}

interface SetupInput {
  status: AiStatus | null
  configs: CameraConfig[]
  carDescription: string
  /** Null when face recognition cannot run here, which leaves the step out. */
  people: string[] | null
}

export function setupSteps({ status, configs, carDescription, people }: SetupInput): SetupStep[] {
  // Only the cameras the AI looks at need describing.
  const analyzed = configs.filter((config) => config.auto_analyze !== false)
  const steps: SetupStep[] = [
    {
      key: 'ai',
      title: 'Connect AI',
      tab: 'ai',
      done: Boolean(status?.enabled && status.ai_online),
    },
    {
      key: 'cameras',
      title: 'Describe cameras',
      tab: 'ai',
      done: analyzed.length > 0 && analyzed.every((config) => config.description.trim()),
    },
    {
      key: 'car',
      title: 'Mark your car',
      tab: 'vehicles',
      done: Boolean(carDescription.trim()) && configs.some((config) => config.car_zone),
    },
  ]
  if (people) steps.push({ key: 'faces', title: 'Add faces', tab: 'biometrics', done: people.length > 0 })
  return steps
}

export interface AiSummary {
  model: string
  state: 'Online' | 'Offline' | 'Off'
  severity: 'success' | 'danger' | 'secondary'
}

export function aiSummary(status: AiStatus | null): AiSummary {
  if (!status?.enabled) return { model: 'AI analysis is not set up', state: 'Off', severity: 'secondary' }
  const model = [providerLabel(status.provider), status.model].filter(Boolean).join(' · ')
  return status.ai_online
    ? { model, state: 'Online', severity: 'success' }
    : { model, state: 'Offline', severity: 'danger' }
}

/** "a, b and 2 more", so a card's one line stays one line. */
export function listed(names: string[], shown = 2): string {
  if (names.length <= shown) return names.join(', ')
  return `${names.slice(0, shown).join(', ')} and ${names.length - shown} more`
}
