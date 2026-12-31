'use client'

import React, { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertCircle,
  ArrowDown,
  ArrowUp,
  Calendar,
  CheckCircle2,
  Clock,
  Info,
  MessageSquare,
  PhoneCall,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Trash2,
  X,
} from 'lucide-react'
import { Role } from '../../../types'
import {
  ScreeningQuestionConfig,
  ScreeningSettingsEnvStatus,
  WeekdayKey,
  screeningSettingsService,
} from '../../../services/screeningSettings.service'
import { apiErrorMessage } from '../../../services/candidatePayload'

interface BonvoiceSettingsPageProps {
  role: Role
}

const WEEKDAYS: Array<{ key: WeekdayKey; short: string; full: string }> = [
  { key: 'mon', short: 'Mon', full: 'Monday' },
  { key: 'tue', short: 'Tue', full: 'Tuesday' },
  { key: 'wed', short: 'Wed', full: 'Wednesday' },
  { key: 'thu', short: 'Thu', full: 'Thursday' },
  { key: 'fri', short: 'Fri', full: 'Friday' },
  { key: 'sat', short: 'Sat', full: 'Saturday' },
  { key: 'sun', short: 'Sun', full: 'Sunday' },
]

const TIMEZONES = [
  'Asia/Kolkata',
  'UTC',
  'Asia/Dubai',
  'Asia/Singapore',
  'Europe/London',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
]

const FIELD_KEY_OPTIONS = [
  { value: 'available', label: 'Availability / Interest' },
  { value: 'noticePeriodDays', label: 'Notice Period' },
  { value: 'currentCtc', label: 'Current CTC' },
  { value: 'expectedCtc', label: 'Expected CTC' },
  { value: 'preferredLocation', label: 'Preferred Location' },
  { value: 'workModeOk', label: 'Work Mode Comfort' },
  { value: 'callbackTime', label: 'Callback Time' },
  { value: 'custom', label: 'Custom Note' },
]

const PLACEHOLDERS = ['{candidateName}', '{roleTitle}', '{companyName}']

function applySamplePlaceholders(text: string): string {
  return (text || '')
    .replace(/\{candidateName\}/g, 'Arun Kumar')
    .replace(/\{roleTitle\}/g, 'Senior Scrum Master')
    .replace(/\{companyName\}/g, 'Metaforge')
}

function formatDateLabel(dateStr: string): string {
  const d = new Date(`${dateStr}T00:00:00Z`)
  if (Number.isNaN(d.getTime())) return dateStr
  return d.toLocaleDateString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

function formatUpdatedAt(value?: string | null): string {
  if (!value) return 'Not saved yet (showing defaults)'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return value
  return d.toLocaleString('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function BonvoiceSettingsPage({ role }: BonvoiceSettingsPageProps) {
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

  const [enabled, setEnabled] = useState(false)
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [fromTime, setFromTime] = useState('10:00')
  const [toTime, setToTime] = useState('19:00')
  const [timezone, setTimezone] = useState('Asia/Kolkata')
  const [workingDays, setWorkingDays] = useState<WeekdayKey[]>([
    'mon',
    'tue',
    'wed',
    'thu',
    'fri',
    'sat',
  ])
  const [excludedDates, setExcludedDates] = useState<string[]>([])
  const [newExcludedDate, setNewExcludedDate] = useState('')
  const [maxRetries, setMaxRetries] = useState(2)
  const [retryIntervalMinutes, setRetryIntervalMinutes] = useState(120)
  const [dryRunMode, setDryRunMode] = useState(true)
  const [autoQueueExisting, setAutoQueueExisting] = useState(false)
  const [eligibleFromDate, setEligibleFromDate] = useState('')
  const [dailyCallLimit, setDailyCallLimit] = useState(25)
  const [callGapSeconds, setCallGapSeconds] = useState(30)

  const [openingScript, setOpeningScript] = useState('')
  const [closingScript, setClosingScript] = useState('')
  const [questions, setQuestions] = useState<ScreeningQuestionConfig[]>([])

  const [updatedByEmail, setUpdatedByEmail] = useState<string | null>(null)
  const [updatedAt, setUpdatedAt] = useState<string | null>(null)
  const [isSaved, setIsSaved] = useState(false)
  const [envStatus, setEnvStatus] = useState<ScreeningSettingsEnvStatus>({
    envEnabled: false,
    apiConfigured: false,
    webhookSecretConfigured: false,
  })
  const [showPreview, setShowPreview] = useState(false)

  const showToast = useCallback((type: 'success' | 'error', text: string) => {
    setToast({ type, text })
    window.setTimeout(() => setToast(null), 3500)
  }, [])

  const loadSettings = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const data = await screeningSettingsService.getSettings()
      setEnabled(Boolean(data.enabled))
      setFromDate(data.fromDate || '')
      setToDate(data.toDate || '')
      setFromTime(data.fromTime || '10:00')
      setToTime(data.toTime || '19:00')
      setTimezone(data.timezone || 'Asia/Kolkata')
      setWorkingDays(Array.isArray(data.workingDays) ? data.workingDays : [])
      setExcludedDates(Array.isArray(data.excludedDates) ? data.excludedDates : [])
      setMaxRetries(typeof data.maxRetries === 'number' ? data.maxRetries : 2)
      setRetryIntervalMinutes(
        typeof data.retryIntervalMinutes === 'number' ? data.retryIntervalMinutes : 120,
      )
      setDryRunMode(data.dryRunMode !== false)
      setAutoQueueExisting(Boolean(data.autoQueueExisting))
      setEligibleFromDate(data.eligibleFromDate || '')
      setDailyCallLimit(typeof data.dailyCallLimit === 'number' ? data.dailyCallLimit : 25)
      setCallGapSeconds(typeof data.callGapSeconds === 'number' ? data.callGapSeconds : 30)
      setOpeningScript(data.openingScript || '')
      setClosingScript(data.closingScript || '')
      setQuestions(Array.isArray(data.questions) ? data.questions : [])
      setUpdatedByEmail(data.updatedByEmail || data.updatedBy || null)
      setUpdatedAt(data.updatedAt || null)
      setIsSaved(Boolean(data.isSaved))
      if (data.envStatus) setEnvStatus(data.envStatus)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to load Bonvoice settings.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (role === 'superadmin') {
      loadSettings()
    } else {
      setLoading(false)
    }
  }, [loadSettings, role])

  const toggleDay = (day: WeekdayKey) => {
    setWorkingDays((prev) =>
      prev.includes(day) ? prev.filter((d) => d !== day) : [...prev, day],
    )
  }

  const addExcludedDate = () => {
    const val = newExcludedDate.trim()
    if (!val) return
    if (excludedDates.includes(val)) {
      setNewExcludedDate('')
      return
    }
    setExcludedDates((prev) => [...prev, val].sort())
    setNewExcludedDate('')
  }

  const removeExcludedDate = (dateStr: string) => {
    setExcludedDates((prev) => prev.filter((d) => d !== dateStr))
  }

  const updateQuestion = (index: number, patch: Partial<ScreeningQuestionConfig>) => {
    setQuestions((prev) =>
      prev.map((q, idx) => (idx === index ? { ...q, ...patch } : q)),
    )
  }

  const moveQuestion = (index: number, direction: -1 | 1) => {
    const target = index + direction
    if (target < 0 || target >= questions.length) return
    setQuestions((prev) => {
      const next = [...prev]
      const [item] = next.splice(index, 1)
      next.splice(target, 0, item)
      return next.map((q, idx) => ({ ...q, order: idx + 1 }))
    })
  }

  const removeQuestion = (index: number) => {
    if (questions.length <= 1) return
    setQuestions((prev) =>
      prev.filter((_, idx) => idx !== index).map((q, idx) => ({ ...q, order: idx + 1 })),
    )
  }

  const addQuestion = () => {
    if (questions.length >= 10) return
    const nextNum = questions.length + 1
    setQuestions((prev) => [
      ...prev,
      {
        id: `q-${Date.now()}-${nextNum}`,
        order: nextNum,
        label: `Question ${nextNum}`,
        fieldKey: `custom_q${nextNum}`,
        prompt: '',
        enabled: true,
      },
    ])
  }

  const handleResetDefaults = async () => {
    setResetting(true)
    setError(null)
    try {
      const defaults = await screeningSettingsService.resetScriptDefaults()
      setOpeningScript(defaults.openingScript)
      setClosingScript(defaults.closingScript)
      setQuestions(defaults.questions)
      showToast('success', 'Default 5-question script loaded. Click Save Settings to apply.')
    } catch (err) {
      showToast('error', apiErrorMessage(err) || 'Failed to load default script.')
    } finally {
      setResetting(false)
    }
  }

  const validateForm = (): string | null => {
    if (fromDate && toDate && fromDate > toDate) {
      return 'From Date cannot be after To Date.'
    }
    if (!fromTime || !toTime || fromTime >= toTime) {
      return 'From Time must be earlier than To Time.'
    }
    if (workingDays.length === 0) {
      return 'Select at least one working day.'
    }
    if (maxRetries < 0 || maxRetries > 5) {
      return 'Max Retries must be between 0 and 5.'
    }
    if (retryIntervalMinutes < 15 || retryIntervalMinutes > 1440) {
      return 'Retry interval must be between 15 and 1440 minutes.'
    }
    if (dailyCallLimit < 1 || dailyCallLimit > 500) {
      return 'Daily Call Limit must be between 1 and 500.'
    }
    if (callGapSeconds < 5 || callGapSeconds > 3600) {
      return 'Gap between calls must be between 5 and 3600 seconds.'
    }
    if (!openingScript.trim()) {
      return 'Opening greeting script cannot be empty.'
    }
    if (!closingScript.trim()) {
      return 'Closing script cannot be empty.'
    }
    if (questions.length === 0) {
      return 'At least one screening question is required.'
    }
    const emptyIdx = questions.findIndex((q) => !q.prompt.trim())
    if (emptyIdx !== -1) {
      return `Question ${emptyIdx + 1} prompt cannot be empty.`
    }
    if (!questions.some((q) => q.enabled)) {
      return 'Enable at least one screening question.'
    }
    return null
  }

  const handleSave = async () => {
    const validationErr = validateForm()
    if (validationErr) {
      setError(validationErr)
      showToast('error', validationErr)
      return
    }
    setSaving(true)
    setError(null)
    try {
      const saved = await screeningSettingsService.updateSettings({
        enabled,
        fromDate: fromDate || null,
        toDate: toDate || null,
        fromTime,
        toTime,
        timezone,
        workingDays,
        excludedDates,
        maxRetries: Number(maxRetries),
        retryIntervalMinutes: Number(retryIntervalMinutes),
        dryRunMode,
        autoQueueExisting,
        eligibleFromDate: eligibleFromDate || null,
        dailyCallLimit: Number(dailyCallLimit),
        callGapSeconds: Number(callGapSeconds),
        openingScript: openingScript.trim(),
        closingScript: closingScript.trim(),
        questions: questions.map((q, idx) => ({
          ...q,
          order: idx + 1,
          label: q.label.trim() || `Question ${idx + 1}`,
          fieldKey: q.fieldKey.trim() || `custom_q${idx + 1}`,
          prompt: q.prompt.trim(),
        })),
      })
      setUpdatedByEmail(saved.updatedByEmail || saved.updatedBy || null)
      setUpdatedAt(saved.updatedAt || null)
      setIsSaved(Boolean(saved.isSaved))
      setQuestions(saved.questions)
      setExcludedDates(saved.excludedDates)
      if (saved.envStatus) setEnvStatus(saved.envStatus)
      showToast('success', 'Bonvoice settings saved successfully.')
    } catch (err) {
      const msg = apiErrorMessage(err) || 'Failed to save Bonvoice settings.'
      setError(msg)
      showToast('error', msg)
    } finally {
      setSaving(false)
    }
  }

  const scheduleSummary = useMemo(() => {
    const orderedDays = WEEKDAYS.filter((d) => workingDays.includes(d.key)).map((d) => d.short)
    const dayText = orderedDays.length ? orderedDays.join(', ') : 'No days selected'
    const rangeText =
      fromDate && toDate
        ? `${formatDateLabel(fromDate)} – ${formatDateLabel(toDate)}`
        : fromDate
          ? `Starting ${formatDateLabel(fromDate)}`
          : toDate
            ? `Until ${formatDateLabel(toDate)}`
            : 'No date limit'
    const holidayText = excludedDates.length
      ? `${excludedDates.length} excluded date${excludedDates.length > 1 ? 's' : ''}`
      : 'No excluded dates'
    return `${dayText} · ${fromTime || '--:--'}–${toTime || '--:--'} (${timezone}) · ${rangeText} · ${holidayText}`
  }, [workingDays, fromTime, toTime, timezone, fromDate, toDate, excludedDates.length])

  const enabledQuestionsCount = questions.filter((q) => q.enabled).length

  if (role !== 'superadmin') {
    return (
      <div className="p-6">
        <div className="rounded-xl border border-red-200 bg-red-50 p-6 text-sm text-red-700">
          Bonvoice Settings is restricted to Super Admin only.
        </div>
      </div>
    )
  }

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
      <div className="flex flex-col gap-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-3">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-indigo-600 to-purple-600 text-white shadow-sm">
            <PhoneCall className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-slate-900">Bonvoice Settings</h1>
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                  enabled
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                    : 'border-slate-200 bg-slate-100 text-slate-600'
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    enabled ? 'bg-emerald-500' : 'bg-slate-400'
                  }`}
                />
                {enabled ? 'Calling Enabled' : 'Calling Disabled'}
              </span>
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                  envStatus.apiConfigured
                    ? 'border-blue-200 bg-blue-50 text-blue-700'
                    : 'border-amber-200 bg-amber-50 text-amber-700'
                }`}
              >
                {envStatus.apiConfigured ? 'Bonvoice API Connected' : 'Bonvoice API Pending .env'}
              </span>
            </div>
            <p className="mt-1 text-sm text-slate-500">
              Manage automated screening call schedules, working days, and fixed screening questions (recorded call + AI notes, no live voice agent).
            </p>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <button
            type="button"
            onClick={loadSettings}
            disabled={loading || saving}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
            Reload
          </button>
          <button
            type="button"
            onClick={handleSave}
            disabled={loading || saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white shadow-sm transition hover:bg-indigo-700 disabled:opacity-60"
          >
            <Save className="h-4 w-4" />
            {saving ? 'Saving...' : 'Save Settings'}
          </button>
        </div>
      </div>

      {/* Error banner */}
      {error && (
        <div className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Pending credentials info banner */}
      {!loading && !envStatus.apiConfigured && (
        <div className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50/70 px-4 py-3 text-sm text-amber-900">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <div>
            <span className="font-semibold">Bonvoice credentials not yet added in root <code className="rounded bg-amber-100 px-1 font-mono text-xs">.env</code>.</span>{' '}
            You can configure and save your schedule and 5 screening questions now — they will be stored in MongoDB and used automatically once{' '}
            <code className="rounded bg-amber-100 px-1 font-mono text-xs">BONVOICE_API_BASE_URL</code>,{' '}
            <code className="rounded bg-amber-100 px-1 font-mono text-xs">BONVOICE_API_KEY</code>,{' '}
            <code className="rounded bg-amber-100 px-1 font-mono text-xs">BONVOICE_ACCOUNT_ID</code>, and{' '}
            <code className="rounded bg-amber-100 px-1 font-mono text-xs">BONVOICE_CALLER_ID</code> are connected.
          </div>
        </div>
      )}

      {loading ? (
        <div className="rounded-2xl border border-slate-200 bg-white p-12 text-center text-sm text-slate-500">
          Loading Bonvoice settings...
        </div>
      ) : (
        <>
          {/* Schedule & Working Hours */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-col gap-4 border-b border-slate-100 pb-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-2.5">
                <Clock className="h-5 w-5 text-indigo-600" />
                <div>
                  <h2 className="text-base font-semibold text-slate-900">Calling Schedule & Hours</h2>
                  <p className="text-xs text-slate-500">
                    Outbound screening calls will only be placed within this date range, time window, and working days.
                  </p>
                </div>
              </div>

              <label className="inline-flex cursor-pointer items-center gap-3">
                <span className="text-sm font-medium text-slate-700">
                  Enable Outbound Calling
                </span>
                <button
                  type="button"
                  role="switch"
                  aria-checked={enabled}
                  onClick={() => setEnabled((v) => !v)}
                  className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                    enabled ? 'bg-emerald-600' : 'bg-slate-300'
                  }`}
                >
                  <span
                    className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                      enabled ? 'translate-x-6' : 'translate-x-1'
                    }`}
                  />
                </button>
              </label>
            </div>

            <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-5">
              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                  From Date
                </label>
                <input
                  type="date"
                  value={fromDate}
                  onChange={(e) => setFromDate(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                />
                <p className="mt-1 text-[11px] text-slate-400">Optional start date</p>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                  To Date
                </label>
                <input
                  type="date"
                  value={toDate}
                  onChange={(e) => setToDate(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                />
                <p className="mt-1 text-[11px] text-slate-400">Optional end date</p>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                  From Time
                </label>
                <input
                  type="time"
                  value={fromTime}
                  onChange={(e) => setFromTime(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                />
                <p className="mt-1 text-[11px] text-slate-400">Daily start time</p>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                  To Time
                </label>
                <input
                  type="time"
                  value={toTime}
                  onChange={(e) => setToTime(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                />
                <p className="mt-1 text-[11px] text-slate-400">Daily cutoff time</p>
              </div>

              <div>
                <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Timezone
                </label>
                <select
                  value={timezone}
                  onChange={(e) => setTimezone(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                >
                  {TIMEZONES.map((tz) => (
                    <option key={tz} value={tz}>
                      {tz}
                    </option>
                  ))}
                </select>
                <p className="mt-1 text-[11px] text-slate-400">Applied to all windows</p>
              </div>
            </div>

            {/* Working Days */}
            <div className="mt-5">
              <div className="mb-2 flex items-center justify-between">
                <label className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Working Days
                </label>
                <div className="flex items-center gap-2 text-xs">
                  <button
                    type="button"
                    onClick={() => setWorkingDays(['mon', 'tue', 'wed', 'thu', 'fri'])}
                    className="font-medium text-indigo-600 hover:underline"
                  >
                    Mon–Fri
                  </button>
                  <span className="text-slate-300">|</span>
                  <button
                    type="button"
                    onClick={() => setWorkingDays(['mon', 'tue', 'wed', 'thu', 'fri', 'sat'])}
                    className="font-medium text-indigo-600 hover:underline"
                  >
                    Mon–Sat
                  </button>
                  <span className="text-slate-300">|</span>
                  <button
                    type="button"
                    onClick={() => setWorkingDays(WEEKDAYS.map((d) => d.key))}
                    className="font-medium text-indigo-600 hover:underline"
                  >
                    All Days
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {WEEKDAYS.map((day) => {
                  const active = workingDays.includes(day.key)
                  return (
                    <button
                      key={day.key}
                      type="button"
                      onClick={() => toggleDay(day.key)}
                      title={day.full}
                      className={`rounded-lg border px-4 py-2 text-sm font-semibold transition ${
                        active
                          ? 'border-indigo-600 bg-indigo-600 text-white shadow-sm'
                          : 'border-slate-200 bg-slate-50 text-slate-600 hover:border-slate-300 hover:bg-slate-100'
                      }`}
                    >
                      {day.short}
                    </button>
                  )
                })}
              </div>
            </div>

            {/* Holidays & Retry Rules */}
            <div className="mt-5 grid grid-cols-1 gap-5 lg:grid-cols-2">
              <div>
                <label className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <Calendar className="h-3.5 w-3.5" />
                  Excluded Dates / Holidays
                </label>
                <div className="flex gap-2">
                  <input
                    type="date"
                    value={newExcludedDate}
                    onChange={(e) => setNewExcludedDate(e.target.value)}
                    className="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <button
                    type="button"
                    onClick={addExcludedDate}
                    disabled={!newExcludedDate}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                  >
                    <Plus className="h-4 w-4" />
                    Add Date
                  </button>
                </div>
                {excludedDates.length > 0 ? (
                  <div className="mt-2.5 flex flex-wrap gap-2">
                    {excludedDates.map((d) => (
                      <span
                        key={d}
                        className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700"
                      >
                        {formatDateLabel(d)}
                        <button
                          type="button"
                          onClick={() => removeExcludedDate(d)}
                          className="rounded-full p-0.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                          aria-label={`Remove ${d}`}
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="mt-2 text-xs text-slate-400">No excluded holiday dates added.</p>
                )}
              </div>

              <div className="grid grid-cols-2 gap-4">
                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Max Retries
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={5}
                    value={maxRetries}
                    onChange={(e) => setMaxRetries(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">On no-answer / busy (0–5)</p>
                </div>
                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Retry Gap (Minutes)
                  </label>
                  <input
                    type="number"
                    min={15}
                    max={1440}
                    step={15}
                    value={retryIntervalMinutes}
                    onChange={(e) => setRetryIntervalMinutes(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">Wait before retry (15–1440m)</p>
                </div>
              </div>
            </div>

            {/* Schedule Summary Strip */}
            <div className="mt-5 rounded-xl border border-indigo-100 bg-indigo-50/70 px-4 py-3 text-xs font-medium text-indigo-900">
              <span className="font-semibold">Active window summary:</span> {scheduleSummary}
            </div>

            {/* Auto-Queue & Safety Controls */}
            <div className="mt-6 border-t border-slate-100 pt-5">
              <h3 className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500">
                Sequential Auto-Dialer & Safety Controls
              </h3>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-5">
                <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-2.5 lg:col-span-2">
                  <div>
                    <div className="text-xs font-semibold text-slate-800">Dry-Run Mode (Safe Test)</div>
                    <div className="text-[11px] text-slate-500">Simulate calls without dialing real phones</div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={dryRunMode}
                    onClick={() => setDryRunMode((v) => !v)}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                      dryRunMode ? 'bg-amber-500' : 'bg-emerald-600'
                    }`}
                  >
                    <span
                      className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                        dryRunMode ? 'translate-x-6' : 'translate-x-1'
                      }`}
                    />
                  </button>
                </div>

                <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-2.5 lg:col-span-3">
                  <div>
                    <div className="text-xs font-semibold text-slate-800">
                      Auto-Call Existing Candidates One by One
                    </div>
                    <div className="text-[11px] text-slate-500">
                      Automatically picks eligible uncalled candidates from your database during calling hours
                    </div>
                  </div>
                  <button
                    type="button"
                    role="switch"
                    aria-checked={autoQueueExisting}
                    onClick={() => setAutoQueueExisting((v) => !v)}
                    className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
                      autoQueueExisting ? 'bg-indigo-600' : 'bg-slate-300'
                    }`}
                  >
                    <span
                      className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                        autoQueueExisting ? 'translate-x-6' : 'translate-x-1'
                      }`}
                    />
                  </button>
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Daily Call Limit
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={500}
                    value={dailyCallLimit}
                    onChange={(e) => setDailyCallLimit(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">Max calls per day (1–500)</p>
                </div>

                <div>
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Gap Between Calls (s)
                  </label>
                  <input
                    type="number"
                    min={5}
                    max={3600}
                    value={callGapSeconds}
                    onChange={(e) => setCallGapSeconds(Number(e.target.value))}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">Pause between sequential calls</p>
                </div>

                <div className="lg:col-span-2">
                  <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Eligible Candidates Created On/After
                  </label>
                  <input
                    type="date"
                    value={eligibleFromDate}
                    onChange={(e) => setEligibleFromDate(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                  />
                  <p className="mt-1 text-[11px] text-slate-400">Leave blank to include all eligible uncalled candidates</p>
                </div>
              </div>
            </div>
          </section>

          {/* Screening Questions & Call Script */}
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-col gap-3 border-b border-slate-100 pb-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-2.5">
                <MessageSquare className="h-5 w-5 text-indigo-600" />
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-base font-semibold text-slate-900">
                      Screening Questions & Call Script
                    </h2>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-semibold text-slate-600">
                      {enabledQuestionsCount} of {questions.length} active
                    </span>
                  </div>
                  <p className="text-xs text-slate-500">
                    Fixed prompt playback only (no live voice agent). Recordings are transcribed and mapped to these questions.
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setShowPreview((v) => !v)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  {showPreview ? 'Hide Preview' : 'Preview Full Script'}
                </button>
                <button
                  type="button"
                  onClick={handleResetDefaults}
                  disabled={resetting}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {resetting ? 'Loading...' : 'Reset to Defaults'}
                </button>
              </div>
            </div>

            {/* Placeholders hint */}
            <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span className="font-medium text-slate-600">Supported placeholders:</span>
              {PLACEHOLDERS.map((p) => (
                <code
                  key={p}
                  className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-indigo-700"
                >
                  {p}
                </code>
              ))}
            </div>

            {/* Opening Greeting */}
            <div className="mt-5">
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                Opening Greeting & Recording Consent
              </label>
              <textarea
                rows={3}
                value={openingScript}
                onChange={(e) => setOpeningScript(e.target.value)}
                placeholder="Opening greeting played before question 1..."
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
              />
            </div>

            {/* Questions List */}
            <div className="mt-6 space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Screening Questions ({questions.length}/10)
                </h3>
                <button
                  type="button"
                  onClick={addQuestion}
                  disabled={questions.length >= 10}
                  className="inline-flex items-center gap-1 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-40"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Add Question
                </button>
              </div>

              {questions.map((q, idx) => {
                const isPresetKey = FIELD_KEY_OPTIONS.some(
                  (opt) => opt.value !== 'custom' && opt.value === q.fieldKey,
                )
                return (
                  <div
                    key={q.id}
                    className={`rounded-xl border p-4 transition ${
                      q.enabled
                        ? 'border-slate-200 bg-slate-50/50'
                        : 'border-dashed border-slate-200 bg-slate-50/30 opacity-65'
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-1 flex-wrap items-center gap-2.5 min-w-[240px]">
                        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-xs font-bold text-white">
                          Q{idx + 1}
                        </span>
                        <input
                          type="text"
                          value={q.label}
                          onChange={(e) => updateQuestion(idx, { label: e.target.value })}
                          placeholder="Question label"
                          className="min-w-[180px] flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                        />
                        <select
                          value={isPresetKey ? q.fieldKey : 'custom'}
                          onChange={(e) => {
                            const val = e.target.value
                            updateQuestion(idx, {
                              fieldKey: val === 'custom' ? `custom_q${idx + 1}` : val,
                            })
                          }}
                          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 outline-none focus:border-indigo-500"
                        >
                          {FIELD_KEY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              Maps to: {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="flex items-center gap-1.5">
                        <label className="mr-1 inline-flex cursor-pointer items-center gap-1.5 text-xs font-medium text-slate-600">
                          <input
                            type="checkbox"
                            checked={q.enabled}
                            onChange={(e) => updateQuestion(idx, { enabled: e.target.checked })}
                            className="h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500"
                          />
                          Active
                        </label>
                        <button
                          type="button"
                          onClick={() => moveQuestion(idx, -1)}
                          disabled={idx === 0}
                          title="Move up"
                          className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-600 hover:bg-slate-100 disabled:opacity-30"
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => moveQuestion(idx, 1)}
                          disabled={idx === questions.length - 1}
                          title="Move down"
                          className="rounded-lg border border-slate-200 bg-white p-1.5 text-slate-600 hover:bg-slate-100 disabled:opacity-30"
                        >
                          <ArrowDown className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => removeQuestion(idx)}
                          disabled={questions.length <= 1}
                          title="Remove question"
                          className="rounded-lg border border-red-200 bg-white p-1.5 text-red-600 hover:bg-red-50 disabled:opacity-30"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <textarea
                      rows={2}
                      value={q.prompt}
                      onChange={(e) => updateQuestion(idx, { prompt: e.target.value })}
                      placeholder="Enter the exact question spoken on the screening call..."
                      className="mt-3 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
                    />
                  </div>
                )
              })}
            </div>

            {/* Closing Line */}
            <div className="mt-6">
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-slate-500">
                Closing Script
              </label>
              <textarea
                rows={2}
                value={closingScript}
                onChange={(e) => setClosingScript(e.target.value)}
                placeholder="Closing message played after the last question..."
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-800 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
              />
            </div>

            {/* Full Script Preview */}
            {showPreview && (
              <div className="mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                    Sample Call Preview (Arun Kumar · Senior Scrum Master)
                  </span>
                </div>
                <div className="space-y-2.5 text-sm leading-relaxed text-slate-700">
                  <p>
                    <span className="font-semibold text-indigo-700">Opening:</span>{' '}
                    {applySamplePlaceholders(openingScript)}
                  </p>
                  {questions
                    .filter((q) => q.enabled)
                    .map((q, i) => (
                      <p key={q.id}>
                        <span className="font-semibold text-indigo-700">
                          Q{i + 1} ({q.label}):
                        </span>{' '}
                        {applySamplePlaceholders(q.prompt)}
                      </p>
                    ))}
                  <p>
                    <span className="font-semibold text-indigo-700">Closing:</span>{' '}
                    {applySamplePlaceholders(closingScript)}
                  </p>
                </div>
              </div>
            )}
          </section>

          {/* Footer metadata */}
          <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-slate-500">
            <span>
              {isSaved
                ? `Last saved: ${formatUpdatedAt(updatedAt)}${updatedByEmail ? ` by ${updatedByEmail}` : ''}`
                : 'Showing default configuration — click Save Settings to store in MongoDB.'}
            </span>
            <button
              type="button"
              onClick={handleSave}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-60"
            >
              <Save className="h-3.5 w-3.5" />
              {saving ? 'Saving...' : 'Save Settings'}
            </button>
          </div>
        </>
      )}
    </div>
  )
}
