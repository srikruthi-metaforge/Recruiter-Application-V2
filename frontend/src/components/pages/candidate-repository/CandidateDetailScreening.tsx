import React, { useEffect, useState } from 'react'
import { Headphones } from 'lucide-react'
import { getSessionUser } from '../../../store/session'
import {
  ScreeningCallRecord,
  screeningCallsService,
} from '../../../services/screeningCalls.service'
import { CandidateScreeningBadge } from './CandidateScreeningBadge'

const ALLOWED_VIEWER_ROLES = new Set(['superadmin', 'recruiter_manager', 'lead', 'recruiter'])

function formatDuration(sec?: number | null): string {
  if (sec === null || sec === undefined) return '—'
  const m = Math.floor(sec / 60)
  const s = sec % 60
  return m > 0 ? `${m}m ${s}s` : `${s}s`
}

export function CandidateDetailScreening({ candidateId }: { candidateId: string }) {
  const [call, setCall] = useState<ScreeningCallRecord | null>(null)

  useEffect(() => {
    const role = String(getSessionUser()?.role || '').toLowerCase()
    if (!ALLOWED_VIEWER_ROLES.has(role) || !candidateId) {
      setCall(null)
      return
    }
    let active = true
    screeningCallsService
      .getLatestForCandidate(candidateId)
      .then((res) => {
        if (active) setCall(res.call || null)
      })
      .catch(() => {
        if (active) setCall(null)
      })
    return () => {
      active = false
    }
  }, [candidateId])

  if (!call) return null

  return (
    <div className="bg-slate-50/70 border border-slate-200/80 rounded-2xl p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
          <Headphones className="w-3.5 h-3.5 text-emerald-600" />
          Automated Screening Call
        </h3>
        <div className="flex items-center gap-2">
          <CandidateScreeningBadge
            summary={{
              _id: call._id,
              status: call.status,
              mode: call.mode,
              durationSec: call.durationSec,
              endedAt: call.endedAt,
              createdAt: call.createdAt || null,
              hasRecording: Boolean(call.recordingPath),
            }}
          />
          {call.durationSec !== null && (
            <span className="text-[11px] font-medium text-slate-500">
              {formatDuration(call.durationSec)}
            </span>
          )}
        </div>
      </div>

      {call.recordingPath && (
        <audio
          controls
          className="w-full h-9"
          src={screeningCallsService.recordingUrl(call._id)}
        />
      )}

      {call.extracted && (
        <div className="flex flex-wrap gap-1.5">
          {call.extracted.available && (
            <span className="rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-800">
              Available: {call.extracted.available}
            </span>
          )}
          {call.extracted.noticePeriodDays !== null &&
            call.extracted.noticePeriodDays !== undefined && (
              <span className="rounded-full border border-blue-200 bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-blue-800">
                Notice: {call.extracted.noticePeriodDays} days
              </span>
            )}
          {call.extracted.currentCtc && (
            <span className="rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-semibold text-slate-700">
              Current CTC: {call.extracted.currentCtc}
            </span>
          )}
          {call.extracted.expectedCtc && (
            <span className="rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-[11px] font-semibold text-indigo-800">
              Expected CTC: {call.extracted.expectedCtc}
            </span>
          )}
          {call.extracted.preferredLocation && (
            <span className="rounded-full border border-purple-200 bg-purple-50 px-2.5 py-0.5 text-[11px] font-semibold text-purple-800">
              Location: {call.extracted.preferredLocation}
            </span>
          )}
        </div>
      )}

      {call.answers?.length > 0 && (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
          {call.answers.map((a) => (
            <div key={a.questionId} className="rounded-xl border border-slate-200/80 bg-white px-3 py-2 text-xs">
              <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                Q{a.order}: {a.label}
              </div>
              <div className="mt-0.5 font-semibold text-slate-800 break-words">
                {a.answer || 'Not answered'}
              </div>
            </div>
          ))}
        </div>
      )}

      {(call.summaryNotes || call.recruiterNotes) && (
        <div className="rounded-xl border border-slate-200/80 bg-white px-3 py-2 text-xs text-slate-700 space-y-1">
          {call.summaryNotes && (
            <p>
              <strong className="text-slate-900">Summary:</strong> {call.summaryNotes}
            </p>
          )}
          {call.recruiterNotes && (
            <p>
              <strong className="text-slate-900">Recruiter Notes:</strong> {call.recruiterNotes}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
