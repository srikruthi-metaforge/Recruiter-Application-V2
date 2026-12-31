import React, { useEffect, useState } from 'react'
import { Download, RefreshCw, X } from 'lucide-react'
import { RequirementDetailVm } from './useRequirementDetailOverview'
import { vendorsService } from '../../../services/vendors.service'
import { apiErrorMessage } from '../../../services/candidatePayload'

const VENDOR_FLAG_LABELS: Record<string, string> = {
  experience_not_in_resume: 'Experience not found in resume',
  ambiguous_email_body_candidate_match: 'Email details may match multiple candidates',
  invalid_email: 'Invalid email address',
  invalid_phone: 'Invalid phone number',
  current_ctc_conflict: 'Current CTC differs between email and resume',
  expected_ctc_conflict: 'Expected CTC differs between email and resume',
  notice_period_conflict: 'Notice period differs between email and resume',
  expected_ctc_above_vendor_budget: 'Expected CTC is above vendor budget',
}

function formatVendorFlag(raw: string): string {
  const flag = String(raw || '').trim()
  if (!flag) return ''
  if (VENDOR_FLAG_LABELS[flag]) return VENDOR_FLAG_LABELS[flag]
  const colonIdx = flag.indexOf(':')
  if (colonIdx > 0) {
    const prefix = flag.slice(0, colonIdx).replace(/_/g, ' ')
    const rest = flag.slice(colonIdx + 1).replace(/_/g, ' ')
    const prettyPrefix = prefix.replace(/\bctc\b/gi, 'CTC')
    return `${prettyPrefix.charAt(0).toUpperCase()}${prettyPrefix.slice(1)}: ${rest}`
  }
  const spaced = flag.replace(/_/g, ' ')
  return `${spaced.charAt(0).toUpperCase()}${spaced.slice(1)}`
}

export function ReqDetailVendorTabs({ vm }: { vm: RequirementDetailVm }) {
  const {
    activeTab,
    vendorSummary,
    reloadVendorSummary,
    showToast,
    canVendorDispatch,
    canVendorReview,
    vendorReqKey,
  } = vm

  const [retryingId, setRetryingId] = useState<number | null>(null)
  const [syncing, setSyncing] = useState(false)
  const [candidatesData, setCandidatesData] = useState<{ candidates: any[]; unparsed_resumes: any[] }>({
    candidates: [],
    unparsed_resumes: [],
  })
  const [rejectReasonById, setRejectReasonById] = useState<Record<number, string>>({})
  const [reviewingCandidate, setReviewingCandidate] = useState<any | null>(null)
  const [savingEdits, setSavingEdits] = useState(false)
  const [editForm, setEditForm] = useState<Record<string, any>>({})
  const [manualOpenId, setManualOpenId] = useState<number | null>(null)
  const [manualForm, setManualForm] = useState({ full_name: '', email: '', phone: '', skills: '' })

  const openReviewModal = (c: any) => {
    setReviewingCandidate(c)
    const skillsArr: string[] = Array.isArray(c.skills_list)
      ? c.skills_list
      : typeof c.skills === 'string'
        ? (() => {
            try {
              const p = JSON.parse(c.skills)
              return Array.isArray(p) ? p : []
            } catch {
              return c.skills.split(',').map((s: string) => s.trim()).filter(Boolean)
            }
          })()
        : []
    setEditForm({
      full_name: c.full_name || '',
      email: c.email || '',
      phone: c.phone || '',
      education: c.education || '',
      current_company: c.current_company || '',
      skills: skillsArr.join(', '),
      total_experience_years: c.total_experience_years != null ? String(c.total_experience_years) : '',
      relevant_experience_years: c.relevant_experience_years != null ? String(c.relevant_experience_years) : '',
      current_ctc: c.current_ctc != null ? String(c.current_ctc) : '',
      expected_ctc: c.expected_ctc != null ? String(c.expected_ctc) : '',
      notice_period_days: c.notice_period_days != null ? String(c.notice_period_days) : '',
      location: c.location || '',
      notes: c.notes || '',
    })
  }

  const handleSaveEdits = async () => {
    if (!reviewingCandidate) return
    setSavingEdits(true)
    try {
      const updates: Record<string, any> = {
        full_name: editForm.full_name,
        email: editForm.email,
        phone: editForm.phone,
        education: editForm.education,
        current_company: editForm.current_company,
        skills: editForm.skills,
        total_experience_years: editForm.total_experience_years,
        relevant_experience_years: editForm.relevant_experience_years,
        current_ctc: editForm.current_ctc,
        expected_ctc: editForm.expected_ctc,
        notice_period_days: editForm.notice_period_days,
        location: editForm.location,
        notes: editForm.notes,
      }
      await vendorsService.editCandidate(reviewingCandidate.id, updates)
      showToast('Candidate edits saved.')
      await loadCandidates()
      setReviewingCandidate((prev: any) =>
        prev
          ? {
              ...prev,
              ...updates,
              skills_list: String(editForm.skills || '')
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean),
            }
          : null,
      )
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to save edits')
    } finally {
      setSavingEdits(false)
    }
  }

  const loadCandidates = async () => {
    if (!canVendorReview || !vendorReqKey) return
    try {
      const data = await vendorsService.listCandidates(vendorReqKey)
      setCandidatesData({
        candidates: Array.isArray(data?.candidates) ? data.candidates : [],
        unparsed_resumes: Array.isArray(data?.unparsed_resumes) ? data.unparsed_resumes : [],
      })
    } catch {
      // Sidecar may not be running yet; replies summary from MongoDB still renders.
    }
  }

  useEffect(() => {
    if (activeTab === 'Vendor Replies') {
      void loadCandidates()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, vendorReqKey])

  const handleRetry = async (commLogId: number) => {
    setRetryingId(commLogId)
    try {
      const res = await vendorsService.retryDispatch(commLogId)
      showToast(res.status === 'SENT' ? 'Email resent successfully.' : `Retry failed: ${res.error_reason || 'error'}`)
      await reloadVendorSummary()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Retry failed')
    } finally {
      setRetryingId(null)
    }
  }

  const handleSyncReplies = async () => {
    setSyncing(true)
    try {
      await vendorsService.syncReplies()
      showToast('Vendor replies synced.')
      await reloadVendorSummary()
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to sync vendor replies')
    } finally {
      setSyncing(false)
    }
  }

  const handleConfirm = async (rcId: number) => {
    try {
      await vendorsService.confirmCandidate(rcId)
      showToast('Candidate confirmed.')
      setReviewingCandidate(null)
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to confirm candidate')
    }
  }

  const handleReject = async (rcId: number) => {
    const reason = (rejectReasonById[rcId] || '').trim()
    if (!reason) {
      showToast('Enter a rejection reason first.')
      return
    }
    try {
      await vendorsService.rejectCandidate(rcId, reason)
      showToast('Candidate rejected.')
      setReviewingCandidate(null)
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to reject candidate')
    }
  }

  const handleDuplicate = async (rcId: number, decision: 'merge' | 'different') => {
    try {
      await vendorsService.resolveDuplicate(rcId, decision)
      showToast(`Duplicate marked as ${decision}.`)
      setReviewingCandidate(null)
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to resolve duplicate')
    }
  }

  const handleManualEntry = async (resumeId: number) => {
    if (!manualForm.full_name.trim()) {
      showToast('Full name is required.')
      return
    }
    try {
      await vendorsService.manualEntry(resumeId, manualForm)
      setManualOpenId(null)
      setManualForm({ full_name: '', email: '', phone: '', skills: '' })
      showToast('Candidate saved from manual entry.')
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Manual entry failed')
    }
  }

  if (activeTab === 'Sent to vendors') {
    const rows = vendorSummary?.dispatches || []
    return (
      <div className="bg-white rounded-2xl border border-gray-200/80 p-6 shadow-xs space-y-4">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-bold text-gray-900">Sent to vendors ({rows.length})</h3>
        </div>
        {rows.length === 0 ? (
          <div className="text-xs text-gray-500 py-8 text-center">
            This requirement has not been shared with any vendors yet.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left text-[10px] font-bold uppercase tracking-wider text-gray-400 border-b border-gray-100">
                  <th className="py-2 pr-3">Vendor</th>
                  <th className="py-2 pr-3">To / CC</th>
                  <th className="py-2 pr-3">Subject</th>
                  <th className="py-2 pr-3">Vendor Budget</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Sent At</th>
                  <th className="py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {rows.map((d) => (
                  <tr key={d.id}>
                    <td className="py-3 pr-3 font-bold text-gray-900">{d.company_name}</td>
                    <td className="py-3 pr-3 text-gray-600">
                      <div>{(d.to_emails || []).join(', ') || '—'}</div>
                      {d.cc_emails?.length > 0 && (
                        <div className="text-[11px] text-gray-400">CC: {d.cc_emails.join(', ')}</div>
                      )}
                      {d.bcc_emails && d.bcc_emails.length > 0 && (
                        <div className="text-[11px] text-gray-400">BCC: {d.bcc_emails.join(', ')}</div>
                      )}
                    </td>
                    <td className="py-3 pr-3 text-gray-700">{d.subject || '—'}</td>
                    <td className="py-3 pr-3 text-gray-700">{d.vendor_budget_snapshot || '—'}</td>
                    <td className="py-3 pr-3">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                          d.status === 'SENT'
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                            : d.status === 'FAILED'
                              ? 'bg-rose-50 text-rose-700 border border-rose-200'
                              : 'bg-amber-50 text-amber-700 border border-amber-200'
                        }`}
                      >
                        {d.status}
                      </span>
                      {d.error_reason && (
                        <div className="text-[10px] text-rose-600 mt-1">{d.error_reason}</div>
                      )}
                    </td>
                    <td className="py-3 pr-3 text-gray-500">
                      {d.sent_at ? new Date(d.sent_at).toLocaleString() : '—'}
                    </td>
                    <td className="py-3">
                      {d.status === 'FAILED' && canVendorDispatch && (
                        <button
                          type="button"
                          disabled={retryingId === d.comm_log_id}
                          onClick={() => handleRetry(d.comm_log_id)}
                          className="px-2.5 py-1 rounded-lg bg-teal-700 text-white text-[11px] font-bold hover:bg-teal-800 disabled:opacity-50 cursor-pointer"
                        >
                          {retryingId === d.comm_log_id ? 'Retrying...' : 'Retry'}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    )
  }

  if (activeTab === 'Vendor Replies') {
    const replies = vendorSummary?.replies || []
    const reviewCandidates = candidatesData.candidates.filter((c) => c.source_type === 'vendor')
    const unparsed = candidatesData.unparsed_resumes

    return (
      <div className="space-y-4">
        <div className="bg-white rounded-2xl border border-gray-200/80 p-6 shadow-xs space-y-4">
          <div className="flex items-center justify-between gap-2">
            <h3 className="text-sm font-bold text-gray-900">Vendor Replies ({replies.length})</h3>
            <div className="flex items-center gap-2.5">
              <span className="text-[11px] text-gray-400">Auto-syncs every 2 min</span>
              <button
                type="button"
                disabled={syncing}
                onClick={handleSyncReplies}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
              >
                <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
                <span>{syncing ? 'Syncing...' : 'Sync Now'}</span>
              </button>
            </div>
          </div>

          {replies.length === 0 ? (
            <div className="text-xs text-gray-500 py-6 text-center">
              No vendor replies matched to this requirement yet.
            </div>
          ) : (
            <div className="space-y-3">
              {replies.map((r) => (
                <div key={r.id} className="border border-gray-200 rounded-xl p-4 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="font-bold text-gray-900">{r.company_name}</span>
                      <span className="text-gray-400 mx-1.5">•</span>
                      <span className="text-gray-600">{r.from_email}</span>
                    </div>
                    <div className="text-[11px] text-gray-400">
                      {r.received_at ? new Date(r.received_at).toLocaleString() : '—'}
                    </div>
                  </div>
                  <div className="font-semibold text-gray-800">{r.subject}</div>
                  {r.attachments?.length > 0 && (
                    <div className="flex flex-wrap gap-2 pt-1">
                      {r.attachments.map((att) => (
                        <a
                          key={att.id}
                          href={vendorsService.resumeDownloadUrl(att.id)}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-50 border border-slate-200 text-slate-700 hover:bg-slate-100"
                        >
                          <Download className="w-3 h-3" />
                          <span>{att.original_filename}</span>
                          {att.parse_status && (
                            <span className="text-[10px] font-bold text-indigo-600">
                              ({att.parse_status})
                            </span>
                          )}
                        </a>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Vendor candidates table (exact format) */}
        {reviewCandidates.length > 0 && (
          <div className="bg-white rounded-2xl border border-gray-200/80 p-6 shadow-xs space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h3 className="text-base font-bold text-slate-900">Vendor candidates</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  Track, review, and confirm vendor &amp; internal profiles through each stage.
                </p>
              </div>
              <span className="text-xs font-medium text-slate-500">
                {reviewCandidates.length} {reviewCandidates.length === 1 ? 'record' : 'records'}
              </span>
            </div>

            <div className="overflow-x-auto rounded-xl border border-gray-200/80">
              <table className="min-w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-gray-200/80 bg-slate-50/70 text-[11px] font-bold uppercase tracking-wide text-slate-400">
                    <th className="py-3 px-4">Candidate</th>
                    <th className="py-3 px-4">Experience / Company</th>
                    <th className="py-3 px-4">Notice</th>
                    <th className="py-3 px-4">Received (Outlook)</th>
                    <th className="py-3 px-4">Match %</th>
                    <th className="py-3 px-4">Status</th>
                    <th className="py-3 px-4">Next Step</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-gray-100 text-xs">
                  {reviewCandidates.map((c) => {
                    const vendorName =
                      c.source_label || c.sources?.[0]?.vendor_name || 'Vendor'
                    const candCode = `CAND-${c.candidate_id ?? c.id}`
                    const expText =
                      c.total_experience_years != null
                        ? `${Number(c.total_experience_years).toFixed(1)} years`
                        : '—'
                    const noticeText =
                      c.notice_period_days != null ? `${c.notice_period_days} days` : '—'
                    const receivedText =
                      c.received_display ||
                      (c.received_at
                        ? new Date(c.received_at).toLocaleString('en-US', {
                            month: 'short',
                            day: 'numeric',
                            year: 'numeric',
                            hour: 'numeric',
                            minute: '2-digit',
                          })
                        : '—')
                    const coverageVal =
                      c.match_details?.coverage_pct ??
                      c.match_details?.coverage_percent ??
                      c.match_details?.coverage
                    const flagsArr: string[] = Array.isArray(c.flags) ? c.flags : []
                    const missingArr: string[] = Array.isArray(c.missing_fields)
                      ? c.missing_fields
                      : []
                    const primaryAttId = c.sources?.[0]?.attachment_id
                    const st = String(c.review_status || 'pending_confirmation').toLowerCase()
                    const statusLabel =
                      st === 'pending_confirmation'
                        ? 'Pending confirmation'
                        : st === 'confirmed'
                          ? 'Confirmed'
                          : st === 'rejected'
                            ? 'Rejected'
                            : st === 'submitted'
                              ? 'Submitted'
                              : c.review_status
                    const statusClass =
                      st === 'confirmed'
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                        : st === 'rejected'
                          ? 'bg-rose-50 text-rose-700 border-rose-200'
                          : st === 'submitted'
                            ? 'bg-blue-50 text-blue-700 border-blue-200'
                            : 'bg-amber-50 text-amber-800 border-amber-200'

                    return (
                      <tr key={c.id} className="align-middle hover:bg-slate-50/40">
                        <td className="py-4 px-4 align-middle">
                          <div className="font-bold text-slate-900">{c.full_name || '—'}</div>
                          <div className="text-[11px] text-slate-400 mt-0.5 leading-tight">
                            <div>{vendorName} •</div>
                            <div>{candCode}</div>
                          </div>
                        </td>
                        <td className="py-4 px-4 align-middle">
                          <div className="font-semibold text-slate-900">{expText}</div>
                          <div className="text-[11px] text-slate-500 mt-0.5 max-w-[160px] leading-snug">
                            {c.current_company || '—'}
                          </div>
                        </td>
                        <td className="py-4 px-4 align-middle whitespace-nowrap font-semibold text-slate-800">
                          {noticeText}
                        </td>
                        <td className="py-4 px-4 align-middle whitespace-nowrap text-slate-800">
                          {receivedText}
                        </td>
                        <td className="py-4 px-4 align-middle whitespace-nowrap">
                          {c.jd_match_score != null ? (
                            <>
                              <div className="font-bold text-slate-900">
                                {Number(c.jd_match_score).toFixed(1)}%
                              </div>
                              <div className="text-[11px] text-slate-400 leading-tight mt-0.5">
                                Final-ATS{coverageVal != null ? ' •' : ''}
                                {coverageVal != null && (
                                  <div>{Number(coverageVal).toFixed(1)}% cov</div>
                                )}
                              </div>
                            </>
                          ) : (
                            <span className="text-slate-400">—</span>
                          )}
                        </td>
                        <td className="py-4 px-4 align-middle max-w-[420px]">
                          <span
                            className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${statusClass}`}
                          >
                            {statusLabel}
                          </span>
                          {flagsArr.length > 0 && (
                            <div className="text-[11px] text-amber-700 mt-1.5 leading-snug">
                              {flagsArr.map(formatVendorFlag).filter(Boolean).join(', ')}
                            </div>
                          )}
                          {flagsArr.length === 0 && missingArr.length > 0 && (
                            <div className="text-[11px] text-slate-500 mt-1.5">
                              {missingArr.length} missing {missingArr.length === 1 ? 'field' : 'fields'}
                            </div>
                          )}
                        </td>
                        <td className="py-4 px-4 align-middle">
                          <div className="flex flex-col items-start gap-1.5">
                            <button
                              type="button"
                              onClick={() => openReviewModal(c)}
                              className="px-4 py-1.5 rounded-lg bg-[#523DF6] hover:bg-[#4330DB] text-white text-xs font-bold shadow-xs cursor-pointer transition-colors"
                            >
                              Review
                            </button>
                            {primaryAttId && (
                              <a
                                href={vendorsService.resumeDownloadUrl(primaryAttId)}
                                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold whitespace-nowrap transition-colors"
                              >
                                <Download className="w-3.5 h-3.5" />
                                <span>Download Resume</span>
                              </a>
                            )}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {/* Review Modal (exact 3-column workspace design) */}
        {reviewingCandidate && (() => {
          const rc = reviewingCandidate
          const vendorName = rc.source_label || rc.sources?.[0]?.vendor_name || 'Vendor'
          const candCode = `CAND-${rc.candidate_id ?? rc.id}`
          const scoreText = rc.jd_match_score != null ? `${Number(rc.jd_match_score).toFixed(1)}%` : null
          const explanation = rc.match_details?.explanation || ''
          const skillChips = String(editForm.skills || '')
            .split(',')
            .map((s) => s.trim())
            .filter(Boolean)
          const eb = rc.email_body_values || {}
          const ebCurr = eb.current_ctc_raw || '—'
          const ebExp = eb.expected_ctc_raw || '—'
          const ebNp = eb.notice_period_days != null ? `${eb.notice_period_days}d` : '—'
          const receivedText =
            rc.received_display ||
            (rc.received_at
              ? new Date(rc.received_at).toLocaleString('en-US', {
                  month: 'short',
                  day: 'numeric',
                  year: 'numeric',
                  hour: 'numeric',
                  minute: '2-digit',
                })
              : '—')
          const sources: any[] = Array.isArray(rc.sources) ? rc.sources : []

          return (
            <div
              className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
              onClick={() => setReviewingCandidate(null)}
            >
              <div
                className="w-full max-w-[1160px] rounded-2xl bg-white shadow-2xl overflow-hidden flex flex-col max-h-[92vh]"
                onClick={(e) => e.stopPropagation()}
              >
                {/* Header */}
                <div className="px-7 pt-6 pb-4 space-y-3">
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <div className="text-[11px] font-bold uppercase tracking-wider text-[#5B45F6]">
                        Your Recruitment Workspace
                      </div>
                      <h3 className="text-2xl font-bold text-slate-900 mt-0.5">
                        {rc.full_name || 'Candidate'}
                      </h3>
                    </div>
                    <button
                      type="button"
                      onClick={() => setReviewingCandidate(null)}
                      className="rounded-lg border border-slate-200 p-1.5 text-slate-500 hover:bg-slate-100 hover:text-slate-800 cursor-pointer"
                    >
                      <X className="w-4 h-4" />
                    </button>
                  </div>

                  {(scoreText || explanation) && (
                    <div className="rounded-xl border border-slate-200 bg-slate-50/70 px-4 py-2.5 text-xs text-slate-700">
                      <span className="font-bold text-slate-900">
                        Final-ATS{scoreText ? ` (${scoreText})` : ''}:
                      </span>{' '}
                      {explanation || 'Review candidate details before confirming.'}
                    </div>
                  )}
                </div>

                {/* Scrollable Body */}
                <div className="flex-1 overflow-y-auto px-7 pb-4 space-y-4">
                  {/* Top 3-Column Grid */}
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                    {/* Card 1: Contact & basic information */}
                    <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-3.5">
                      <h4 className="text-sm font-bold text-slate-900">Contact &amp; basic information</h4>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Reference</div>
                          <div className="font-semibold text-slate-800 mt-1">{candCode}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Email</div>
                          <input
                            type="text"
                            value={editForm.email || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, email: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Phone</div>
                          <input
                            type="text"
                            value={editForm.phone || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, phone: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Source</div>
                          <div className="font-semibold text-slate-800 mt-1.5 uppercase">{vendorName}</div>
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Highest Qualification
                          </div>
                          <input
                            type="text"
                            value={editForm.education || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, education: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Current Company
                          </div>
                          <input
                            type="text"
                            value={editForm.current_company || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, current_company: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Current Designation
                          </div>
                          <div className="text-slate-800 mt-1 leading-snug">
                            {rc.current_designation || '—'}
                          </div>
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Profile Date
                          </div>
                          <div className="text-slate-800 mt-1">{rc.profile_date || '—'}</div>
                        </div>
                      </div>

                      <div className="text-xs">
                        <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Full Name</div>
                        <input
                          type="text"
                          value={editForm.full_name || ''}
                          onChange={(e) => setEditForm((p) => ({ ...p, full_name: e.target.value }))}
                          className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                        />
                      </div>
                    </div>

                    {/* Card 2: Skills & experience */}
                    <div className="rounded-2xl border border-slate-200 bg-white p-5 flex flex-col gap-3.5">
                      <h4 className="text-sm font-bold text-slate-900">Skills &amp; experience</h4>

                      <div className="text-xs">
                        <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Primary Skill</div>
                        <div className="font-semibold text-slate-900 mt-0.5">{rc.primary_skill || '—'}</div>
                      </div>

                      <div className="text-xs flex-1 flex flex-col gap-2">
                        <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Skills</div>
                        <div className="max-h-[155px] overflow-y-auto pr-1 flex flex-wrap gap-1.5 content-start">
                          {skillChips.length > 0 ? (
                            skillChips.map((sk, idx) => (
                              <span
                                key={`${sk}-${idx}`}
                                className="inline-flex items-center rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700"
                              >
                                {sk}
                              </span>
                            ))
                          ) : (
                            <span className="text-slate-400 text-[11px]">No skills listed</span>
                          )}
                        </div>
                        <input
                          type="text"
                          value={editForm.skills || ''}
                          onChange={(e) => setEditForm((p) => ({ ...p, skills: e.target.value }))}
                          placeholder="Comma-separated skills"
                          className="w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                        />
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Total Experience - Years
                          </div>
                          <input
                            type="text"
                            value={editForm.total_experience_years || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, total_experience_years: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Relevant Experience - Years
                          </div>
                          <input
                            type="text"
                            value={editForm.relevant_experience_years || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, relevant_experience_years: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                      </div>
                    </div>

                    {/* Card 3: Compensation & availability */}
                    <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-3.5">
                      <h4 className="text-sm font-bold text-slate-900">Compensation &amp; availability</h4>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Current Annual CTC
                          </div>
                          <input
                            type="text"
                            placeholder="Not provided"
                            value={editForm.current_ctc || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, current_ctc: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 placeholder:text-slate-400 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Expected Annual CTC
                          </div>
                          <input
                            type="text"
                            placeholder="Not provided"
                            value={editForm.expected_ctc || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, expected_ctc: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 placeholder:text-slate-400 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Currency</div>
                          <div className="font-semibold text-slate-900 mt-1.5">{rc.ctc_currency || 'INR'}</div>
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Notice Period - Days
                          </div>
                          <input
                            type="text"
                            value={editForm.notice_period_days || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, notice_period_days: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-2 gap-3 text-xs">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Current Location
                          </div>
                          <input
                            type="text"
                            value={editForm.location || ''}
                            onChange={(e) => setEditForm((p) => ({ ...p, location: e.target.value }))}
                            className="mt-1 w-full h-8 rounded-lg border border-slate-200 px-2.5 text-xs text-slate-900 outline-none focus:border-[#523DF6]"
                          />
                        </div>
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">
                            Received (Outlook)
                          </div>
                          <div className="text-slate-800 mt-1 leading-snug">{receivedText}</div>
                        </div>
                      </div>

                      <div className="pt-1 text-[11px] text-slate-600">
                        <span className="font-bold text-slate-800">Email body:</span> Curr: {ebCurr} | Exp: {ebExp} | NP:{' '}
                        {ebNp}
                      </div>
                    </div>
                  </div>

                  {/* Bottom 2-Column Grid: Notes & Resume versions */}
                  <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                    <div className="lg:col-span-2 rounded-2xl border border-slate-200 bg-white p-5 space-y-2">
                      <h4 className="text-sm font-bold text-slate-900">Notes</h4>
                      <div className="text-[10px] font-bold uppercase tracking-wide text-slate-400">Candidate Notes</div>
                      <textarea
                        rows={3}
                        value={editForm.notes || ''}
                        onChange={(e) => setEditForm((p) => ({ ...p, notes: e.target.value }))}
                        className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-800 leading-relaxed outline-none focus:border-[#523DF6]"
                        placeholder="Add candidate notes..."
                      />
                    </div>

                    <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-2.5">
                      <h4 className="text-sm font-bold text-slate-900">Resume versions</h4>
                      {sources.length > 0 ? (
                        <div className="space-y-2.5">
                          {sources.map((src, idx) => (
                            <div key={src.attachment_id ?? idx} className="text-xs">
                              <a
                                href={vendorsService.resumeDownloadUrl(src.attachment_id)}
                                className="font-semibold text-[#523DF6] underline hover:text-[#4330DB] break-all"
                              >
                                {src.original_filename || `Resume #${src.attachment_id}`}
                              </a>
                              <div className="text-[11px] text-slate-500 mt-0.5">
                                Version {idx + 1}
                                {idx === 0 ? ' · Current' : ''} • {src.vendor_name || vendorName}
                              </div>
                            </div>
                          ))}
                        </div>
                      ) : (
                        <div className="text-xs text-slate-400">No resume attachments recorded.</div>
                      )}
                    </div>
                  </div>

                  {Array.isArray(rc.flags) && rc.flags.length > 0 && (
                    <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-2.5 text-xs text-amber-800">
                      <span className="font-bold">Needs confirmation: </span>
                      {rc.flags.map(formatVendorFlag).filter(Boolean).join(' • ')}
                    </div>
                  )}
                </div>

                {/* Footer Actions */}
                <div className="flex flex-wrap items-center gap-2.5 border-t border-slate-200 bg-white px-7 py-4">
                  {rc.review_status !== 'submitted' && (
                    <button
                      type="button"
                      disabled={savingEdits}
                      onClick={() => void handleSaveEdits()}
                      className="px-4 py-2 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-800 text-xs font-bold cursor-pointer disabled:opacity-50"
                    >
                      {savingEdits ? 'Saving...' : 'Save Edits'}
                    </button>
                  )}
                  {rc.review_status !== 'confirmed' && rc.review_status !== 'submitted' && (
                    <button
                      type="button"
                      onClick={() => handleConfirm(rc.id)}
                      className="px-5 py-2 rounded-lg bg-[#523DF6] hover:bg-[#4330DB] text-white text-xs font-bold cursor-pointer"
                    >
                      Confirm
                    </button>
                  )}
                  {rc.duplicate_status === 'possible_duplicate' && (
                    <>
                      <button
                        type="button"
                        onClick={() => handleDuplicate(rc.id, 'merge')}
                        className="px-3.5 py-2 rounded-lg bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 cursor-pointer"
                      >
                        Merge Duplicate
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDuplicate(rc.id, 'different')}
                        className="px-3.5 py-2 rounded-lg border border-slate-200 bg-white text-slate-700 text-xs font-bold hover:bg-slate-100 cursor-pointer"
                      >
                        Keep Separate
                      </button>
                    </>
                  )}
                  {rc.review_status !== 'rejected' && rc.review_status !== 'submitted' && (
                    <>
                      <input
                        type="text"
                        placeholder="Rejection reason..."
                        value={rejectReasonById[rc.id] || ''}
                        onChange={(e) =>
                          setRejectReasonById((p) => ({ ...p, [rc.id]: e.target.value }))
                        }
                        className="h-9 min-w-[220px] flex-1 max-w-[300px] rounded-lg border border-slate-200 px-3 text-xs outline-none focus:border-rose-400"
                      />
                      <button
                        type="button"
                        onClick={() => handleReject(rc.id)}
                        className="px-4 py-2 rounded-lg border border-rose-300 bg-white hover:bg-rose-50 text-rose-700 text-xs font-bold cursor-pointer"
                      >
                        Reject
                      </button>
                    </>
                  )}
                </div>
              </div>
            </div>
          )
        })()}

        {/* Unparsed / Failed Resumes */}
        {unparsed.length > 0 && (
          <div className="bg-white rounded-2xl border border-amber-200 p-6 shadow-xs space-y-3">
            <h3 className="text-sm font-bold text-amber-900">
              Unparsed / Failed Resumes ({unparsed.length})
            </h3>
            {unparsed.map((u) => (
              <div key={u.id} className="border border-amber-200 rounded-xl p-3 text-xs space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <strong>{u.original_filename}</strong> — {u.error_reason || u.parse_status}
                  </div>
                  <div className="flex gap-2">
                    <a
                      href={vendorsService.resumeDownloadUrl(u.id)}
                      className="px-2.5 py-1 rounded-lg border border-slate-200 text-slate-700 hover:bg-slate-50"
                    >
                      Download
                    </a>
                    <button
                      type="button"
                      onClick={() => setManualOpenId(manualOpenId === u.id ? null : u.id)}
                      className="px-2.5 py-1 rounded-lg bg-amber-600 text-white font-bold cursor-pointer"
                    >
                      Manual Entry
                    </button>
                  </div>
                </div>
                {manualOpenId === u.id && (
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 pt-2">
                    <input
                      placeholder="Full name *"
                      value={manualForm.full_name}
                      onChange={(e) => setManualForm((p) => ({ ...p, full_name: e.target.value }))}
                      className="h-8 px-2 rounded-lg border border-slate-200"
                    />
                    <input
                      placeholder="Email"
                      value={manualForm.email}
                      onChange={(e) => setManualForm((p) => ({ ...p, email: e.target.value }))}
                      className="h-8 px-2 rounded-lg border border-slate-200"
                    />
                    <input
                      placeholder="Phone"
                      value={manualForm.phone}
                      onChange={(e) => setManualForm((p) => ({ ...p, phone: e.target.value }))}
                      className="h-8 px-2 rounded-lg border border-slate-200"
                    />
                    <input
                      placeholder="Skills (comma-sep)"
                      value={manualForm.skills}
                      onChange={(e) => setManualForm((p) => ({ ...p, skills: e.target.value }))}
                      className="h-8 px-2 rounded-lg border border-slate-200"
                    />
                    <button
                      type="button"
                      onClick={() => handleManualEntry(u.id)}
                      className="px-3 py-1.5 rounded-lg bg-teal-700 text-white font-bold cursor-pointer"
                    >
                      Save Candidate
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    )
  }

  return null
}
