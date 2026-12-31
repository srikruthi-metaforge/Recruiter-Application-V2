import React from 'react'
import { CheckCircle2, Clock, PhoneCall, PhoneOff, XCircle } from 'lucide-react'
import { CandidateScreeningSummary } from '../../../services/screeningCalls.service'

export function CandidateScreeningBadge({ summary }: { summary?: CandidateScreeningSummary | null }) {
  if (!summary) return null

  const s = (summary.status || '').toLowerCase()
  const isDry = summary.mode === 'dry_run'
  const suffix = isDry ? ' (Dry Run)' : ''

  if (s === 'completed') {
    return (
      <span
        className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-bold text-emerald-700 shrink-0"
        title={`Automated screening call completed${suffix}`}
      >
        <CheckCircle2 className="h-3 w-3 text-emerald-600" />
        <span>Call Completed{suffix}</span>
      </span>
    )
  }

  if (s === 'queued') {
    return (
      <span
        className="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 px-2 py-0.5 text-[10px] font-bold text-indigo-700 shrink-0"
        title="Queued for automated screening call"
      >
        <Clock className="h-3 w-3 text-indigo-600" />
        <span>Call Queued</span>
      </span>
    )
  }

  if (s === 'dialing' || s === 'ringing' || s === 'answered') {
    return (
      <span
        className="inline-flex items-center gap-1 rounded-full border border-blue-200 bg-blue-50 px-2 py-0.5 text-[10px] font-bold text-blue-700 shrink-0"
        title="Automated screening call in progress"
      >
        <PhoneCall className="h-3 w-3 text-blue-600" />
        <span>Calling</span>
      </span>
    )
  }

  if (s === 'no-answer' || s === 'busy') {
    return (
      <span
        className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2 py-0.5 text-[10px] font-bold text-amber-700 shrink-0"
        title={s === 'no-answer' ? 'Candidate did not answer screening call' : 'Line busy'}
      >
        <PhoneOff className="h-3 w-3 text-amber-600" />
        <span>{s === 'no-answer' ? 'No Answer' : 'Busy'}</span>
      </span>
    )
  }

  if (s === 'cancelled' || s === 'opted-out') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-100 px-2 py-0.5 text-[10px] font-bold text-slate-600 shrink-0">
        <XCircle className="h-3 w-3 text-slate-500" />
        <span>{s === 'opted-out' ? 'Opted Out' : 'Cancelled'}</span>
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2 py-0.5 text-[10px] font-bold text-red-700 shrink-0">
      <PhoneOff className="h-3 w-3 text-red-600" />
      <span>Call Failed</span>
    </span>
  )
}
