'use client'

import React, { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  Headphones,
  PhoneCall,
  PhoneOff,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Search,
  X,
  XCircle,
} from 'lucide-react'
import { Role } from '../../../types'
import {
  CandidatePickerItem,
  ScreeningCallRecord,
  ScreeningCallsListResponse,
  screeningCallsService,
} from '../../../services/screeningCalls.service'
import { apiErrorMessage } from '../../../services/candidatePayload'

interface ScreeningCallsPageProps {
  role: Role
}

function formatDateTime(value?: string | null): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return String(value)
  return d.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function formatDuration(sec?: number | null): string {
  if (sec === null || sec === undefined) return '—'
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return m > 0 ? `${m}m ${s}s` : `${s}s`
}

function StatusBadge({ status }: { status: string }) {
  const s = (status || '').toLowerCase()
  if (s === 'completed') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
        <CheckCircle2 className="h-3.5 w-3.5" />
        Completed
      </span>
    )
  }
  if (s === 'queued') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
        <Clock className="h-3.5 w-3.5" />
        Queued
      </span>
    )
  }
  if (s === 'dialing' || s === 'ringing' || s === 'answered') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-semibold text-blue-700">
        <PhoneCall className="h-3.5 w-3.5" />
        {s.charAt(0).toUpperCase() + s.slice(1)}
      </span>
    )
  }
  if (s === 'no-answer' || s === 'busy') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
        <PhoneOff className="h-3.5 w-3.5" />
        {s === 'no-answer' ? 'No Answer' : 'Busy'}
      </span>
    )
  }
  if (s === 'cancelled' || s === 'opted-out') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-600">
        <XCircle className="h-3.5 w-3.5" />
        {s === 'opted-out' ? 'Opted Out' : 'Cancelled'}
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-red-700">
      <AlertCircle className="h-3.5 w-3.5" />
      Failed
    </span>
  )
}

export function ScreeningCallsPage({ role }: ScreeningCallsPageProps) {
  const [data, setData] = useState<ScreeningCallsListResponse>({
    items: [],
    total: 0,
    page: 1,
    limit: 25,
    counts: {
      total: 0,
      queued: 0,
      inProgress: 0,
      completed: 0,
      noAnswerOrBusy: 0,
      failed: 0,
    },
    schedulerStatus: {
      enabled: false,
      dryRunMode: true,
      autoQueueExisting: false,
      apiConfigured: false,
      inWindow: false,
      windowReason: '',
    },
  })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

  // Filters
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('ALL')
  const [mode, setMode] = useState('ALL')
  const [page, setPage] = useState(1)
  const limit = 25

  // Tick runner
  const [runningTick, setRunningTick] = useState(false)

  // Queue modal
  const [queueOpen, setQueueOpen] = useState(false)
  const [candSearch, setCandSearch] = useState('')
  const [candResults, setCandResults] = useState<CandidatePickerItem[]>([])
  const [candLoading, setCandLoading] = useState(false)
  const [selectedCandId, setSelectedCandId] = useState('')
  const [roleTitleInput, setRoleTitleInput] = useState('')
  const [queuing, setQueuing] = useState(false)

  // Detail modal
  const [selectedCall, setSelectedCall] = useState<ScreeningCallRecord | null>(null)
  const [recruiterNotes, setRecruiterNotes] = useState('')
  const [summaryNotes, setSummaryNotes] = useState('')
  const [savingNotes, setSavingNotes] = useState(false)

  const showToast = useCallback((type: 'success' | 'error', text: string) => {
    setToast({ type, text })
    window.setTimeout(() => setToast(null), 3500)
  }, [])

  const loadCalls = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await screeningCallsService.list({ search, status, mode, page, limit })
      setData(res)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to load screening calls.')
    } finally {
      setLoading(false)
    }
  }, [search, status, mode, page])

  useEffect(() => {
    if (role === 'superadmin' || role === 'recruiter_manager') {
      loadCalls()
    } else {
      setLoading(false)
    }
  }, [loadCalls, role])

  const loadCandidates = useCallback(async (q: string) => {
    setCandLoading(true)
    try {
      const res = await screeningCallsService.searchCandidates(q)
      setCandResults(res.items || [])
    } catch {
      setCandResults([])
    } finally {
      setCandLoading(false)
    }
  }, [])

  useEffect(() => {
    if (!queueOpen) return
    const t = window.setTimeout(() => {
      void loadCandidates(candSearch)
    }, 200)
    return () => window.clearTimeout(t)
  }, [candSearch, queueOpen, loadCandidates])

  const handleRunTick = async () => {
    setRunningTick(true)
    try {
      const res = await screeningCallsService.runTick()
      if (res.processed > 0) {
        showToast('success', 'Processed 1 screening call from queue.')
      } else {
        showToast('error', res.skippedReason || 'No call processed.')
      }
      await loadCalls()
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to run scheduler tick.')
    } finally {
      setRunningTick(false)
    }
  }

  const handleQueueCandidate = async () => {
    if (!selectedCandId) return
    setQueuing(true)
    try {
      await screeningCallsService.queueCall({
        candidateId: selectedCandId,
        roleTitle: roleTitleInput.trim() || undefined,
      })
      setQueueOpen(false)
      setSelectedCandId('')
      setRoleTitleInput('')
      showToast('success', 'Candidate added to screening call queue.')
      await loadCalls()
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to queue candidate call.')
    } finally {
      setQueuing(false)
    }
  }

  const openDetail = (call: ScreeningCallRecord) => {
    setSelectedCall(call)
    setRecruiterNotes(call.recruiterNotes || '')
    setSummaryNotes(call.summaryNotes || '')
  }

  const handleSaveNotes = async () => {
    if (!selectedCall) return
    setSavingNotes(true)
    try {
      const updated = await screeningCallsService.updateNotes(selectedCall._id, {
        recruiterNotes,
        summaryNotes,
      })
      setSelectedCall(updated)
      showToast('success', 'Screening notes saved.')
      await loadCalls()
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to save notes.')
    } finally {
      setSavingNotes(false)
    }
  }

  const handleCancel = async (id: string) => {
    try {
      await screeningCallsService.cancelCall(id)
      showToast('success', 'Queued call cancelled.')
      await loadCalls()
      if (selectedCall?._id === id) setSelectedCall(null)
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to cancel call.')
    }
  }

  const handleRetry = async (id: string) => {
    try {
      await screeningCallsService.retryCall(id)
      showToast('success', 'Call re-queued for retry.')
      await loadCalls()
      if (selectedCall?._id === id) setSelectedCall(null)
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to retry call.')
    }
  }

  if (role !== 'superadmin' && role !== 'recruiter_manager') {
    return (
      <div className="p-6">
        <div className="rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
          Screening Calls is restricted to Super Admin and Recruiter Manager.
        </div>
      </div>
    )
  }

  const sched = data.schedulerStatus
  const totalPages = Math.max(1, Math.ceil(data.total / limit))

  return (
    <div className="w-full space-y-6 pb-12 font-sans">
      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-5 right-5 z-50 flex items-center gap-2 rounded-xl border px-4 py-3 text-sm font-medium shadow-lg ${
            toast.type === 'success'
              ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
              : 'border-red-200 bg-red-50 text-red-800'
          }`}
        >
          {toast.type === 'success' ? (
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
          ) : (
            <AlertCircle className="h-4 w-4 text-red-600" />
          )}
          {toast.text}
        </div>
      )}

      {/* Header */}
      <div className="flex flex-col gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm lg:flex-row lg:items-center lg:justify-between">
        <div className="flex items-start gap-3">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-teal-600 to-indigo-600 text-white shadow-sm">
            <Headphones className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-slate-900">Screening Calls</h1>
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                  sched.inWindow
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                    : 'border-slate-200 bg-slate-100 text-slate-600'
                }`}
              >
                {sched.inWindow ? 'Window Open' : 'Window Closed / Paused'}
              </span>
              {sched.dryRunMode || !sched.apiConfigured ? (
                <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
                  Dry-Run Mode
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-xs font-semibold text-blue-700">
                  Live Calling
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {sched.windowReason || 'Automated sequential outbound screening queue, recordings, and 5-question notes.'}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={loadCalls}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
          <button
            type="button"
            onClick={handleRunTick}
            disabled={runningTick}
            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-sm font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
          >
            <Play className="h-4 w-4" />
            {runningTick ? 'Running...' : 'Run Next Call Now'}
          </button>
          <button
            type="button"
            onClick={() => setQueueOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            <Plus className="h-4 w-4" />
            Queue Candidate
          </button>
        </div>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {[
          { label: 'Total Calls', value: data.counts.total, cls: 'text-slate-900' },
          { label: 'Queued', value: data.counts.queued, cls: 'text-indigo-700' },
          { label: 'In Progress', value: data.counts.inProgress, cls: 'text-blue-700' },
          { label: 'Completed', value: data.counts.completed, cls: 'text-emerald-700' },
          { label: 'No Answer / Busy', value: data.counts.noAnswerOrBusy, cls: 'text-amber-700' },
          { label: 'Failed', value: data.counts.failed, cls: 'text-red-700' },
        ].map((k) => (
          <div key={k.label} className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              {k.label}
            </div>
            <div className={`mt-1 text-2xl font-bold ${k.cls}`}>{k.value}</div>
          </div>
        ))}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="relative min-w-[220px] flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
          <input
            type="text"
            value={search}
            onChange={(e) => {
              setPage(1)
              setSearch(e.target.value)
            }}
            placeholder="Search candidate, phone, email, or role..."
            className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-800 outline-none focus:border-indigo-500"
          />
        </div>
        <select
          value={status}
          onChange={(e) => {
            setPage(1)
            setStatus(e.target.value)
          }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 outline-none focus:border-indigo-500"
        >
          <option value="ALL">All Statuses</option>
          <option value="queued">Queued</option>
          <option value="dialing">Dialing</option>
          <option value="ringing">Ringing</option>
          <option value="answered">Answered</option>
          <option value="completed">Completed</option>
          <option value="no-answer">No Answer</option>
          <option value="busy">Busy</option>
          <option value="failed">Failed</option>
          <option value="cancelled">Cancelled</option>
        </select>
        <select
          value={mode}
          onChange={(e) => {
            setPage(1)
            setMode(e.target.value)
          }}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 outline-none focus:border-indigo-500"
        >
          <option value="ALL">All Modes</option>
          <option value="live">Live</option>
          <option value="dry_run">Dry Run</option>
        </select>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}

      {/* Table */}
      <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">Candidate</th>
                <th className="px-4 py-3">Phone</th>
                <th className="px-4 py-3">Mode</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Attempts</th>
                <th className="px-4 py-3">Duration</th>
                <th className="px-4 py-3">Updated</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-slate-500">
                    Loading screening calls...
                  </td>
                </tr>
              ) : data.items.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-4 py-10 text-center text-slate-500">
                    No screening calls yet. Enable auto-calling in <strong>Bonvoice Settings</strong> or click <strong>Queue Candidate</strong>.
                  </td>
                </tr>
              ) : (
                data.items.map((c) => (
                  <tr key={c._id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <div className="font-semibold text-slate-900">{c.candidateName}</div>
                      <div className="text-xs text-slate-500">
                        {c.candidateRef || c.candidateEmail || '—'}
                        {c.roleTitle ? ` · ${c.roleTitle}` : ''}
                      </div>
                    </td>
                    <td className="px-4 py-3 font-mono text-xs text-slate-700">{c.phone}</td>
                    <td className="px-4 py-3">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                          c.mode === 'live'
                            ? 'bg-blue-50 text-blue-700'
                            : 'bg-amber-50 text-amber-700'
                        }`}
                      >
                        {c.mode === 'live' ? 'Live' : 'Dry Run'}
                      </span>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={c.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">
                      {c.attemptNumber}/{c.maxRetries + 1}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-600">
                      {formatDuration(c.durationSec)}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-500">
                      {formatDateTime(c.endedAt || c.startedAt || c.createdAt)}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => openDetail(c)}
                          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          <Eye className="h-3.5 w-3.5" />
                          Details
                        </button>
                        {c.status === 'queued' && (
                          <button
                            type="button"
                            onClick={() => handleCancel(c._id)}
                            className="rounded-lg border border-red-200 bg-white px-2.5 py-1 text-xs font-semibold text-red-600 hover:bg-red-50"
                          >
                            Cancel
                          </button>
                        )}
                        {['no-answer', 'busy', 'failed', 'cancelled'].includes(c.status) && (
                          <button
                            type="button"
                            onClick={() => handleRetry(c._id)}
                            className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
                          >
                            <RotateCcw className="h-3 w-3" />
                            Retry
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {data.total > limit && (
          <div className="flex items-center justify-between border-t border-slate-100 px-4 py-3 text-xs text-slate-600">
            <span>
              Page {page} of {totalPages} ({data.total} total)
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => p - 1)}
                className="rounded border border-slate-200 px-3 py-1 disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
                className="rounded border border-slate-200 px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Queue Candidate Modal */}
      {queueOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h2 className="text-base font-bold text-slate-900">Queue Screening Call</h2>
              <button
                type="button"
                onClick={() => setQueueOpen(false)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="mt-4 space-y-3">
              <input
                type="text"
                value={candSearch}
                onChange={(e) => setCandSearch(e.target.value)}
                placeholder="Search candidate by name, phone, or email..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />
              <input
                type="text"
                value={roleTitleInput}
                onChange={(e) => setRoleTitleInput(e.target.value)}
                placeholder="Role title for script placeholder (optional, e.g. Senior Scrum Master)"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              />

              <div className="max-h-60 overflow-y-auto rounded-xl border border-slate-200 divide-y divide-slate-100">
                {candLoading ? (
                  <div className="p-4 text-center text-xs text-slate-500">Searching...</div>
                ) : candResults.length === 0 ? (
                  <div className="p-4 text-center text-xs text-slate-500">
                    No candidates with phone numbers found.
                  </div>
                ) : (
                  candResults.map((cand) => {
                    const active = selectedCandId === cand._id
                    return (
                      <button
                        key={cand._id}
                        type="button"
                        onClick={() => setSelectedCandId(cand._id)}
                        className={`flex w-full items-center justify-between px-3.5 py-2.5 text-left text-xs transition ${
                          active ? 'bg-indigo-50 text-indigo-900' : 'hover:bg-slate-50 text-slate-700'
                        }`}
                      >
                        <div>
                          <div className="font-semibold">{cand.name}</div>
                          <div className="text-[11px] text-slate-500">
                            {cand.candidateId} · {cand.email}
                          </div>
                        </div>
                        <span className="font-mono text-[11px]">{cand.phone}</span>
                      </button>
                    )
                  })
                )}
              </div>
            </div>

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setQueueOpen(false)}
                className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!selectedCandId || queuing}
                onClick={handleQueueCandidate}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {queuing ? 'Queuing...' : 'Add to Queue'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Call Detail Modal */}
      {selectedCall && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="flex max-h-[90vh] w-full max-w-3xl flex-col rounded-2xl bg-white shadow-xl">
            <div className="flex items-start justify-between border-b border-slate-100 p-5">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-lg font-bold text-slate-900">{selectedCall.candidateName}</h2>
                  <StatusBadge status={selectedCall.status} />
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                    {selectedCall.mode === 'live' ? 'Live' : 'Dry Run'}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  {selectedCall.phone} · Duration: {formatDuration(selectedCall.durationSec)} · Attempt {selectedCall.attemptNumber}/{selectedCall.maxRetries + 1}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedCall(null)}
                className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex-1 space-y-5 overflow-y-auto p-5">
              {/* Error banner */}
              {selectedCall.errorReason && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-900">
                  {selectedCall.errorReason}
                </div>
              )}

              {/* Recording Player */}
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
                <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
                  Call Recording
                </div>
                {selectedCall.recordingPath ? (
                  <audio
                    controls
                    className="w-full"
                    src={screeningCallsService.recordingUrl(selectedCall._id)}
                  />
                ) : (
                  <p className="text-xs text-slate-500">
                    No saved audio file yet (dry-run simulation or awaiting Bonvoice webhook).
                  </p>
                )}
              </div>

              {/* Extracted Pills */}
              {selectedCall.extracted && (
                <div className="flex flex-wrap gap-2">
                  {selectedCall.extracted.available && (
                    <span className="rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
                      Available: {selectedCall.extracted.available}
                    </span>
                  )}
                  {selectedCall.extracted.noticePeriodDays !== null &&
                    selectedCall.extracted.noticePeriodDays !== undefined && (
                      <span className="rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-xs font-semibold text-blue-800">
                        Notice: {selectedCall.extracted.noticePeriodDays} days
                      </span>
                    )}
                  {selectedCall.extracted.currentCtc && (
                    <span className="rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-800">
                      Current CTC: {selectedCall.extracted.currentCtc}
                    </span>
                  )}
                  {selectedCall.extracted.expectedCtc && (
                    <span className="rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-800">
                      Expected CTC: {selectedCall.extracted.expectedCtc}
                    </span>
                  )}
                  {selectedCall.extracted.preferredLocation && (
                    <span className="rounded-full border border-purple-200 bg-purple-50 px-3 py-1 text-xs font-semibold text-purple-800">
                      Location: {selectedCall.extracted.preferredLocation}
                    </span>
                  )}
                </div>
              )}

              {/* 5 Screening Questions & Answers */}
              {selectedCall.answers?.length > 0 && (
                <div>
                  <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Screening Questions & Captured Answers
                  </h3>
                  <div className="space-y-2">
                    {selectedCall.answers.map((a) => (
                      <div key={a.questionId} className="rounded-xl border border-slate-200 p-3">
                        <div className="text-xs font-semibold text-indigo-700">
                          Q{a.order}: {a.label}
                        </div>
                        <div className="mt-0.5 text-xs text-slate-500">{a.prompt}</div>
                        <div className="mt-1.5 text-sm font-medium text-slate-900">
                          {a.answer || 'Not answered'}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Transcript */}
              {selectedCall.transcript && (
                <div>
                  <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Call Transcript
                  </h3>
                  <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-3 font-sans text-xs leading-relaxed text-slate-700">
                    {selectedCall.transcript}
                  </pre>
                </div>
              )}

              {/* Editable Notes */}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    AI Summary Notes
                  </label>
                  <textarea
                    rows={3}
                    value={summaryNotes}
                    onChange={(e) => setSummaryNotes(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 p-2.5 text-xs text-slate-800 outline-none focus:border-indigo-500"
                  />
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Recruiter Notes
                  </label>
                  <textarea
                    rows={3}
                    value={recruiterNotes}
                    onChange={(e) => setRecruiterNotes(e.target.value)}
                    placeholder="Add follow-up notes..."
                    className="w-full rounded-xl border border-slate-300 p-2.5 text-xs text-slate-800 outline-none focus:border-indigo-500"
                  />
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between border-t border-slate-100 p-4">
              <button
                type="button"
                onClick={() => setSelectedCall(null)}
                className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Close
              </button>
              <button
                type="button"
                disabled={savingNotes}
                onClick={handleSaveNotes}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {savingNotes ? 'Saving...' : 'Save Notes'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
