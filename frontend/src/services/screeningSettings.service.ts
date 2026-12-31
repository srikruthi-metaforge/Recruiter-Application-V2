import { api } from '../lib/api'

export type WeekdayKey = 'mon' | 'tue' | 'wed' | 'thu' | 'fri' | 'sat' | 'sun'

export interface ScreeningQuestionConfig {
  id: string
  order: number
  label: string
  fieldKey: string
  prompt: string
  enabled: boolean
}

export interface ScreeningSettingsEnvStatus {
  envEnabled: boolean
  apiConfigured: boolean
  webhookSecretConfigured: boolean
}

export interface ScreeningSettingsResponse {
  scopeKey: string
  orgId: string | null
  enabled: boolean
  fromDate: string | null
  toDate: string | null
  fromTime: string
  toTime: string
  timezone: string
  workingDays: WeekdayKey[]
  excludedDates: string[]
  maxRetries: number
  retryIntervalMinutes: number
  dryRunMode: boolean
  autoQueueExisting: boolean
  eligibleFromDate: string | null
  dailyCallLimit: number
  callGapSeconds: number
  openingScript: string
  closingScript: string
  questions: ScreeningQuestionConfig[]
  updatedBy: string | null
  updatedByEmail: string | null
  updatedAt: string | null
  isSaved: boolean
  envStatus: ScreeningSettingsEnvStatus
}

export interface UpdateScreeningSettingsPayload {
  enabled: boolean
  fromDate: string | null
  toDate: string | null
  fromTime: string
  toTime: string
  timezone: string
  workingDays: WeekdayKey[]
  excludedDates: string[]
  maxRetries: number
  retryIntervalMinutes: number
  dryRunMode?: boolean
  autoQueueExisting?: boolean
  eligibleFromDate?: string | null
  dailyCallLimit?: number
  callGapSeconds?: number
  openingScript: string
  closingScript: string
  questions: ScreeningQuestionConfig[]
}

export interface DefaultScriptResponse {
  openingScript: string
  closingScript: string
  questions: ScreeningQuestionConfig[]
}

export const screeningSettingsService = {
  getSettings(): Promise<ScreeningSettingsResponse> {
    return api.get<ScreeningSettingsResponse>('/screening-settings')
  },
  updateSettings(payload: UpdateScreeningSettingsPayload): Promise<ScreeningSettingsResponse> {
    return api.put<ScreeningSettingsResponse>('/screening-settings', payload)
  },
  resetScriptDefaults(): Promise<DefaultScriptResponse> {
    return api.post<DefaultScriptResponse>('/screening-settings/reset-defaults', {})
  },
}
