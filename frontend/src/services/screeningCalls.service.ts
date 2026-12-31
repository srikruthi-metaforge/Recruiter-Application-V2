import { api } from '../lib/api'

export type ScreeningCallStatus =
  | 'queued'
  | 'dialing'
  | 'ringing'
  | 'answered'
  | 'completed'
  | 'no-answer'
  | 'busy'
  | 'failed'
  | 'opted-out'
  | 'cancelled'

export interface ScreeningCallAnswer {
  questionId: string
  order: number
  label: string
  fieldKey: string
  prompt: string
  answer: string
}

export interface ScreeningCallRecord {
  _id: string
  callId: string | null
  candidateId: string
  candidateRef: string | null
  candidateName: string
  candidateEmail: string | null
  phone: string
  requirementId: string | null
  roleTitle: string | null
  triggeredBy: string
  triggeredByEmail: string | null
  mode: 'live' | 'dry_run'
  status: ScreeningCallStatus
  attemptNumber: number
  maxRetries: number
  nextAttemptAt: string | null
  startedAt: string | null
  endedAt: string | null
  durationSec: number | null
  recordingUrl: string | null
  recordingPath: string | null
  transcript: string
  answers: ScreeningCallAnswer[]
  extracted: {
    available?: string | null
    callbackTime?: string | null
    noticePeriodDays?: number | null
    currentCtc?: string | null
    expectedCtc?: string | null
    preferredLocation?: string | null
    workModeOk?: boolean | null
  } | null
  summaryNotes: string
  recruiterNotes: string
  errorReason: string | null
  createdAt?: string
  updatedAt?: string
}

export interface ScreeningCallsListResponse {
  items: ScreeningCallRecord[]
  total: number
  page: number
  limit: number
  counts: {
    total: number
    queued: number
    inProgress: number
    completed: number
    noAnswerOrBusy: number
    failed: number
  }
  schedulerStatus: {
    enabled: boolean
    dryRunMode: boolean
    autoQueueExisting: boolean
    apiConfigured: boolean
    inWindow: boolean
    windowReason: string
  }
}

export interface CandidatePickerItem {
  _id: string
  name: string
  email: string
  phone: string
  candidateId: string
  status: string
}

export interface CandidateScreeningSummary {
  _id: string
  status: ScreeningCallStatus
  mode: 'live' | 'dry_run'
  durationSec: number | null
  endedAt: string | null
  createdAt: string | null
  hasRecording: boolean
}

export const screeningCallsService = {
  list(params: {
    search?: string
    status?: string
    mode?: string
    page?: number
    limit?: number
  }): Promise<ScreeningCallsListResponse> {
    const qs = new URLSearchParams()
    if (params.search?.trim()) qs.set('search', params.search.trim())
    if (params.status && params.status !== 'ALL') qs.set('status', params.status)
    if (params.mode && params.mode !== 'ALL') qs.set('mode', params.mode)
    if (params.page) qs.set('page', String(params.page))
    if (params.limit) qs.set('limit', String(params.limit))
    const query = qs.toString()
    return api.get<ScreeningCallsListResponse>(`/screening-calls${query ? `?${query}` : ''}`)
  },
  searchCandidates(search: string): Promise<{ items: CandidatePickerItem[] }> {
    const qs = search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ''
    return api.get<{ items: CandidatePickerItem[] }>(`/screening-calls/candidates${qs}`)
  },
  queueCall(payload: { candidateId: string; roleTitle?: string }): Promise<ScreeningCallRecord> {
    return api.post<ScreeningCallRecord>('/screening-calls/queue', payload)
  },
  runTick(): Promise<{ processed: number; skippedReason?: string; callId?: string }> {
    return api.post<{ processed: number; skippedReason?: string; callId?: string }>(
      '/screening-calls/run-tick',
      {},
    )
  },
  updateNotes(
    id: string,
    payload: { recruiterNotes?: string; summaryNotes?: string },
  ): Promise<ScreeningCallRecord> {
    return api.patch<ScreeningCallRecord>(`/screening-calls/${id}/notes`, payload)
  },
  cancelCall(id: string): Promise<ScreeningCallRecord> {
    return api.post<ScreeningCallRecord>(`/screening-calls/${id}/cancel`, {})
  },
  retryCall(id: string): Promise<ScreeningCallRecord> {
    return api.post<ScreeningCallRecord>(`/screening-calls/${id}/retry`, {})
  },
  latestByCandidates(ids: string[]): Promise<{ items: Record<string, CandidateScreeningSummary> }> {
    const clean = ids.filter(Boolean).slice(0, 100)
    if (!clean.length) return Promise.resolve({ items: {} })
    return api.get<{ items: Record<string, CandidateScreeningSummary> }>(
      `/screening-calls/latest-by-candidates?ids=${encodeURIComponent(clean.join(','))}`,
    )
  },
  getLatestForCandidate(candidateId: string): Promise<{ call: ScreeningCallRecord | null }> {
    return api.get<{ call: ScreeningCallRecord | null }>(
      `/screening-calls/candidate/${encodeURIComponent(candidateId)}`,
    )
  },
  recordingUrl(id: string): string {
    return `/api/v1/screening-calls/${id}/recording`
  },
}
