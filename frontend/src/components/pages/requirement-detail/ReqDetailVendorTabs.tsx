import React, { useEffect, useState } from 'react'
import { Download, RefreshCw, X } from 'lucide-react'
import { RequirementDetailVm } from './useRequirementDetailOverview'
import { vendorsService } from '../../../services/vendors.service'
import { apiErrorMessage } from '../../../services/candidatePayload'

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
  const [manualOpenId, setManualOpenId] = useState<number | null>(null)
  const [manualForm, setManualForm] = useState({ full_name: '', email: '', phone: '', skills: '' })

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
            <button
              type="button"
              disabled={syncing}
              onClick={handleSyncReplies}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-xs font-bold cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
              <span>{syncing ? 'Syncing...' : 'Sync Replies'}</span>
            </button>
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
                                AI suggestion{coverageVal != null ? ' •' : ''}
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
                              {flagsArr.join(', ')}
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
                              onClick={() => setReviewingCandidate(c)}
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

        {/* Review Modal */}
        {reviewingCandidate && (
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
            onClick={() => setReviewingCandidate(null)}
          >
            <div
              className="w-full max-w-2xl rounded-2xl bg-white shadow-2xl overflow-hidden flex flex-col max-h-[90vh]"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-start justify-between gap-4 border-b border-gray-200 bg-slate-50 px-6 py-4">
                <div>
                  <h3 className="text-base font-bold text-slate-900">
                    Review — {reviewingCandidate.full_name || 'Candidate'}
                  </h3>
                  <p className="text-xs text-slate-500 mt-0.5">
                    {reviewingCandidate.source_label || reviewingCandidate.sources?.[0]?.vendor_name || 'Vendor'} • CAND-
                    {reviewingCandidate.candidate_id ?? reviewingCandidate.id}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setReviewingCandidate(null)}
                  className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700 cursor-pointer"
                >
                  <X className="w-5 h-5" />
                </button>
              </div>

              <div className="flex-1 overflow-y-auto p-6 space-y-4 text-xs">
                <div className="grid grid-cols-2 gap-3 rounded-xl border border-gray-200 bg-slate-50/60 p-4">
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Email</span>
                    <div className="font-medium text-slate-900 mt-0.5 break-all">{reviewingCandidate.email || '—'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Phone</span>
                    <div className="font-medium text-slate-900 mt-0.5">{reviewingCandidate.phone || '—'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Company</span>
                    <div className="font-medium text-slate-900 mt-0.5">{reviewingCandidate.current_company || '—'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Location</span>
                    <div className="font-medium text-slate-900 mt-0.5">{reviewingCandidate.location || '—'}</div>
                  </div>
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Experience</span>
                    <div className="font-medium text-slate-900 mt-0.5">
                      {reviewingCandidate.total_experience_years != null
                        ? `${Number(reviewingCandidate.total_experience_years).toFixed(1)} years`
                        : '—'}
                      {reviewingCandidate.relevant_experience_years != null &&
                        ` (${Number(reviewingCandidate.relevant_experience_years).toFixed(1)} yrs rel.)`}
                    </div>
                  </div>
                  <div>
                    <span className="text-slate-400 font-semibold uppercase text-[10px]">Notice / CTC</span>
                    <div className="font-medium text-slate-900 mt-0.5">
                      {reviewingCandidate.notice_period_days != null ? `${reviewingCandidate.notice_period_days} days` : '—'} •{' '}
                      {reviewingCandidate.current_ctc || '—'} → {reviewingCandidate.expected_ctc || '—'}
                    </div>
                  </div>
                </div>

                {Array.isArray(reviewingCandidate.flags) && reviewingCandidate.flags.length > 0 && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-amber-800 space-y-1">
                    <div className="font-bold text-[11px] uppercase">Needs confirmation</div>
                    {reviewingCandidate.flags.map((fl: string) => (
                      <div key={fl}>• {fl}</div>
                    ))}
                  </div>
                )}

                {Array.isArray(reviewingCandidate.missing_fields) && reviewingCandidate.missing_fields.length > 0 && (
                  <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-slate-700">
                    <span className="font-bold">Missing fields: </span>
                    {reviewingCandidate.missing_fields.join(', ')}
                  </div>
                )}

                {reviewingCandidate.review_status !== 'rejected' && reviewingCandidate.review_status !== 'submitted' && (
                  <div className="space-y-1.5">
                    <label className="text-[11px] font-bold text-slate-600 uppercase">Rejection reason (if rejecting)</label>
                    <input
                      type="text"
                      placeholder="Enter rejection reason"
                      value={rejectReasonById[reviewingCandidate.id] || ''}
                      onChange={(e) =>
                        setRejectReasonById((p) => ({ ...p, [reviewingCandidate.id]: e.target.value }))
                      }
                      className="w-full h-9 px-3 rounded-lg border border-slate-200 text-xs outline-none focus:border-indigo-500"
                    />
                  </div>
                )}
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-gray-200 bg-slate-50 px-6 py-3.5">
                <div>
                  {reviewingCandidate.sources?.[0]?.attachment_id && (
                    <a
                      href={vendorsService.resumeDownloadUrl(reviewingCandidate.sources[0].attachment_id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-100 text-slate-700 text-xs font-semibold"
                    >
                      <Download className="w-3.5 h-3.5" />
                      Download Resume
                    </a>
                  )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {reviewingCandidate.duplicate_status === 'possible_duplicate' && (
                    <>
                      <button
                        type="button"
                        onClick={() => handleDuplicate(reviewingCandidate.id, 'merge')}
                        className="px-3 py-1.5 rounded-lg bg-blue-600 text-white text-xs font-bold hover:bg-blue-700 cursor-pointer"
                      >
                        Merge Duplicate
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDuplicate(reviewingCandidate.id, 'different')}
                        className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 text-xs font-bold hover:bg-slate-100 cursor-pointer"
                      >
                        Keep Separate
                      </button>
                    </>
                  )}
                  {reviewingCandidate.review_status !== 'rejected' && reviewingCandidate.review_status !== 'submitted' && (
                    <button
                      type="button"
                      onClick={() => handleReject(reviewingCandidate.id)}
                      className="px-3.5 py-1.5 rounded-lg bg-rose-600 text-white text-xs font-bold hover:bg-rose-700 cursor-pointer"
                    >
                      Reject
                    </button>
                  )}
                  {reviewingCandidate.review_status !== 'confirmed' && reviewingCandidate.review_status !== 'submitted' && (
                    <button
                      type="button"
                      onClick={() => handleConfirm(reviewingCandidate.id)}
                      className="px-4 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-bold hover:bg-emerald-700 cursor-pointer"
                    >
                      Confirm
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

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
