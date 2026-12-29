import React, { useEffect, useState } from 'react'
import { Download, RefreshCw } from 'lucide-react'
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
      await loadCandidates()
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Failed to reject candidate')
    }
  }

  const handleDuplicate = async (rcId: number, decision: 'merge' | 'different') => {
    try {
      await vendorsService.resolveDuplicate(rcId, decision)
      showToast(`Duplicate marked as ${decision}.`)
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

        {/* Parsed Vendor Candidates for Review */}
        {reviewCandidates.length > 0 && (
          <div className="bg-white rounded-2xl border border-gray-200/80 p-6 shadow-xs space-y-3">
            <h3 className="text-sm font-bold text-gray-900">
              Parsed Vendor Candidates ({reviewCandidates.length})
            </h3>
            <div className="space-y-3">
              {reviewCandidates.map((c) => (
                <div key={c.id} className="border border-gray-200 rounded-xl p-4 space-y-2 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="font-bold text-gray-900 text-sm">{c.full_name}</span>
                      <span className="ml-2 px-2 py-0.5 rounded-full bg-purple-50 text-[#6B3BF6] text-[10px] font-bold border border-purple-200">
                        {c.source_label || 'Vendor'}
                      </span>
                      {c.jd_match_score != null && (
                        <span className="ml-2 px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 text-[10px] font-bold border border-blue-200">
                          Match: {c.jd_match_score}%
                        </span>
                      )}
                      <span className="ml-2 px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 text-[10px] font-bold">
                        {c.review_status}
                      </span>
                    </div>
                  </div>
                  <div className="text-gray-600">
                    {[c.email, c.phone, c.current_company, c.location].filter(Boolean).join(' • ') || '—'}
                  </div>
                  <div className="text-gray-600">
                    Exp: <strong>{c.total_experience_years ?? '—'} yrs</strong> • CTC:{' '}
                    <strong>{c.current_ctc || '—'} → {c.expected_ctc || '—'}</strong> • Notice:{' '}
                    <strong>{c.notice_period_days ?? '—'} days</strong>
                  </div>
                  {Array.isArray(c.flags) && c.flags.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {c.flags.map((fl: string) => (
                        <span
                          key={fl}
                          className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 text-[10px] font-bold"
                        >
                          {fl}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {c.review_status !== 'confirmed' && c.review_status !== 'submitted' && (
                      <button
                        type="button"
                        onClick={() => handleConfirm(c.id)}
                        className="px-3 py-1 rounded-lg bg-emerald-600 text-white font-bold hover:bg-emerald-700 cursor-pointer"
                      >
                        Confirm
                      </button>
                    )}
                    {c.duplicate_status === 'possible_duplicate' && (
                      <>
                        <button
                          type="button"
                          onClick={() => handleDuplicate(c.id, 'merge')}
                          className="px-3 py-1 rounded-lg bg-blue-600 text-white font-bold hover:bg-blue-700 cursor-pointer"
                        >
                          Merge Duplicate
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDuplicate(c.id, 'different')}
                          className="px-3 py-1 rounded-lg border border-slate-200 text-slate-700 font-bold hover:bg-slate-50 cursor-pointer"
                        >
                          Keep Separate
                        </button>
                      </>
                    )}
                    {c.review_status !== 'rejected' && c.review_status !== 'submitted' && (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="text"
                          placeholder="Rejection reason"
                          value={rejectReasonById[c.id] || ''}
                          onChange={(e) =>
                            setRejectReasonById((p) => ({ ...p, [c.id]: e.target.value }))
                          }
                          className="h-7 px-2 rounded-lg border border-slate-200 text-xs"
                        />
                        <button
                          type="button"
                          onClick={() => handleReject(c.id)}
                          className="px-3 py-1 rounded-lg bg-rose-600 text-white font-bold hover:bg-rose-700 cursor-pointer"
                        >
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              ))}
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
