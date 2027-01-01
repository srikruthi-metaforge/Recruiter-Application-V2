'use client'

import React, { useCallback, useEffect, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Eye,
  Mail,
  RefreshCw,
  Search,
  Send,
  X,
} from 'lucide-react'
import { Role } from '../../../types'
import { SentMailRecord, SentMailsResponse, vendorsService } from '../../../services/vendors.service'
import { apiErrorMessage } from '../../../services/candidatePayload'

interface SentMailsPageProps {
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

function StatusBadge({ status }: { status: string }) {
  const s = (status || 'PENDING').toUpperCase()
  if (s === 'SENT') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
        <CheckCircle2 className="h-3.5 w-3.5" />
        Sent
      </span>
    )
  }
  if (s === 'FAILED') {
    return (
      <span className="inline-flex items-center gap-1 rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-red-700">
        <AlertCircle className="h-3.5 w-3.5" />
        Failed
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
      <Clock className="h-3.5 w-3.5" />
      Pending
    </span>
  )
}

export function SentMailsPage({ role }: SentMailsPageProps) {
  const isSuperAdmin = role === 'superadmin' || role === 'recruiter_manager'

  const [data, setData] = useState<SentMailsResponse>({
    items: [],
    total: 0,
    page: 1,
    limit: 25,
    counts: { total: 0, sent: 0, failed: 0, pending: 0 },
    senders: [],
    vendors: [],
    isSuperAdmin,
  })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [toast, setToast] = useState<string | null>(null)

  // Filters
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('ALL')
  const [vendorId, setVendorId] = useState('')
  const [fromEmail, setFromEmail] = useState('')
  const [dateFrom, setDateFrom] = useState('')
  const [dateTo, setDateTo] = useState('')
  const [page, setPage] = useState(1)
  const limit = 25

  // Details modal & retry
  const [selected, setSelected] = useState<SentMailRecord | null>(null)
  const [retryingId, setRetryingId] = useState<number | null>(null)

  const showToast = (msg: string) => {
    setToast(msg)
    window.setTimeout(() => setToast(null), 3500)
  }

  const loadMails = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await vendorsService.listDispatches({
        search,
        status,
        vendorId: vendorId || undefined,
        fromEmail: isSuperAdmin && fromEmail ? fromEmail : undefined,
        dateFrom: dateFrom || undefined,
        dateTo: dateTo || undefined,
        page,
        limit,
      })
      setData(res)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to load sent mails.')
    } finally {
      setLoading(false)
    }
  }, [search, status, vendorId, fromEmail, dateFrom, dateTo, page, isSuperAdmin])

  useEffect(() => {
    const t = window.setTimeout(() => {
      void loadMails()
    }, 180)
    return () => window.clearTimeout(t)
  }, [loadMails])

  const handleRetry = async (commLogId: number) => {
    setRetryingId(commLogId)
    try {
      const res = await vendorsService.retryDispatch(commLogId)
      showToast(res.status === 'SENT' ? 'Mail resent successfully.' : `Retry failed: ${res.error_reason || 'error'}`)
      await loadMails()
      if (selected?.comm_log_id === commLogId) {
        setSelected(prev =>
          prev
            ? {
                ...prev,
                status: res.status || prev.status,
                error_reason: res.error_reason || null,
              }
            : null,
        )
      }
    } catch (err) {
      showToast(apiErrorMessage(err) || 'Retry failed')
    } finally {
      setRetryingId(null)
    }
  }

  const totalPages = Math.max(1, Math.ceil((data.total || 0) / limit))

  const resetFilters = () => {
    setSearch('')
    setStatus('ALL')
    setVendorId('')
    setFromEmail('')
    setDateFrom('')
    setDateTo('')
    setPage(1)
  }

  return (
    <div className="w-full space-y-5 p-4 md:p-6">
      {toast && (
        <div className="fixed bottom-5 right-5 z-50 rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white shadow-lg">
          {toast}
        </div>
      )}

      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-slate-900">
            <Mail className="h-6 w-6 text-indigo-600" />
            Sent Mails
          </h1>
          <p className="mt-0.5 text-sm text-slate-500">
            {isSuperAdmin
              ? 'All vendor sourcing emails sent by every Recruiter Manager.'
              : 'Vendor sourcing emails sent from your account.'}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void loadMails()}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-200 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-60"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Total Mails</div>
          <div className="mt-1 text-2xl font-bold text-slate-900">{data.counts.total}</div>
        </div>
        <div className="rounded-xl border border-emerald-200 bg-emerald-50/50 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-emerald-700">Sent</div>
          <div className="mt-1 text-2xl font-bold text-emerald-700">{data.counts.sent}</div>
        </div>
        <div className="rounded-xl border border-red-200 bg-red-50/50 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-red-700">Failed</div>
          <div className="mt-1 text-2xl font-bold text-red-700">{data.counts.failed}</div>
        </div>
        <div className="rounded-xl border border-amber-200 bg-amber-50/50 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-amber-700">Pending</div>
          <div className="mt-1 text-2xl font-bold text-amber-700">{data.counts.pending}</div>
        </div>
      </div>

      {/* Filters */}
      <div className="w-full rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="space-y-3">
          <div className="relative w-full">
            <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={e => {
                setSearch(e.target.value)
                setPage(1)
              }}
              placeholder="Search req ID, job title, vendor, subject, email..."
              className="w-full rounded-lg border border-slate-200 py-2 pl-9 pr-3 text-sm outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-100"
            />
          </div>

          <div
            className={`grid w-full grid-cols-1 gap-3 sm:grid-cols-2 ${
              isSuperAdmin ? 'lg:grid-cols-5' : 'lg:grid-cols-4'
            }`}
          >
            <select
              value={status}
              onChange={e => {
                setStatus(e.target.value)
                setPage(1)
              }}
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500"
            >
              <option value="ALL">All Statuses</option>
              <option value="SENT">Sent</option>
              <option value="FAILED">Failed</option>
              <option value="PENDING">Pending</option>
            </select>

            <select
              value={vendorId}
              onChange={e => {
                setVendorId(e.target.value)
                setPage(1)
              }}
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500"
            >
              <option value="">All Vendors</option>
              {data.vendors.map(v => (
                <option key={v.id} value={v.id}>
                  {v.company_name}
                </option>
              ))}
            </select>

            {isSuperAdmin && (
              <select
                value={fromEmail}
                onChange={e => {
                  setFromEmail(e.target.value)
                  setPage(1)
                }}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-indigo-500"
              >
                <option value="">All Senders</option>
                {data.senders.map(s => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            )}

            <input
              type="date"
              value={dateFrom}
              onChange={e => {
                setDateFrom(e.target.value)
                setPage(1)
              }}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              title="From date"
            />
            <input
              type="date"
              value={dateTo}
              onChange={e => {
                setDateTo(e.target.value)
                setPage(1)
              }}
              className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm outline-none focus:border-indigo-500"
              title="To date"
            />
          </div>
        </div>

        {(search || status !== 'ALL' || vendorId || fromEmail || dateFrom || dateTo) && (
          <div className="mt-3 flex items-center justify-between text-xs text-slate-500">
            <span>Showing {data.total} matching mail(s)</span>
            <button
              type="button"
              onClick={resetFilters}
              className="font-semibold text-indigo-600 hover:text-indigo-800"
            >
              Clear filters
            </button>
          </div>
        )}
      </div>

      {/* Table */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {error && (
          <div className="border-b border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            {error}
          </div>
        )}

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-3">Date & Time</th>
                <th className="px-4 py-3">Requirement</th>
                <th className="px-4 py-3">Vendor</th>
                <th className="px-4 py-3">Sent By</th>
                {isSuperAdmin && <th className="px-4 py-3">From (Sender)</th>}
                <th className="px-4 py-3">To</th>
                <th className="px-4 py-3">Subject</th>
                <th className="px-4 py-3">Vendor Budget</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3 text-center">Replies</th>
                <th className="px-4 py-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading && data.items.length === 0 ? (
                <tr>
                  <td colSpan={isSuperAdmin ? 11 : 10} className="px-4 py-12 text-center text-slate-500">
                    Loading sent mails…
                  </td>
                </tr>
              ) : data.items.length === 0 ? (
                <tr>
                  <td colSpan={isSuperAdmin ? 11 : 10} className="px-4 py-12 text-center text-slate-500">
                    No sent mails found.
                  </td>
                </tr>
              ) : (
                data.items.map(item => (
                  <tr
                    key={item.comm_log_id}
                    className="cursor-pointer transition-colors hover:bg-slate-50"
                    onClick={() => setSelected(item)}
                  >
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-slate-600">
                      {formatDateTime(item.sent_at || item.created_at)}
                    </td>
                    <td className="px-4 py-3">
                      <div className="font-mono text-xs font-semibold text-indigo-700">{item.req_code || '—'}</div>
                      <div className="max-w-[200px] truncate text-xs text-slate-600" title={item.job_title}>
                        {item.job_title || '—'}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-medium text-slate-900">
                      {item.company_name}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <div className="text-xs font-semibold text-slate-900">
                        {item.sent_by_name || (item.sent_by ? item.sent_by.split('@')[0] : '—')}
                      </div>
                      {item.sent_by_role && (
                        <div className="text-[10px] font-medium text-slate-500">
                          {item.sent_by_role}
                        </div>
                      )}
                    </td>
                    {isSuperAdmin && (
                      <td className="max-w-[180px] truncate px-4 py-3 text-xs text-slate-600" title={item.from_email}>
                        {item.from_email || '—'}
                      </td>
                    )}
                    <td
                      className="max-w-[180px] truncate px-4 py-3 text-xs text-slate-600"
                      title={item.to_emails.join(', ')}
                    >
                      {item.to_emails.join(', ') || '—'}
                    </td>
                    <td className="max-w-[240px] truncate px-4 py-3 text-xs text-slate-800" title={item.subject}>
                      {item.subject || '—'}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs font-medium text-slate-700">
                      {item.vendor_budget_snapshot || '—'}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <StatusBadge status={item.status} />
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-center">
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-xs font-semibold ${
                          item.replies_count > 0
                            ? 'bg-indigo-100 text-indigo-700'
                            : 'bg-slate-100 text-slate-500'
                        }`}
                      >
                        {item.replies_count}
                      </span>
                    </td>
                    <td
                      className="whitespace-nowrap px-4 py-3 text-right"
                      onClick={e => e.stopPropagation()}
                    >
                      <div className="inline-flex items-center gap-2">
                        <button
                          type="button"
                          onClick={() => setSelected(item)}
                          className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                        >
                          <Eye className="h-3.5 w-3.5" />
                          View
                        </button>
                        {item.status === 'FAILED' && (
                          <button
                            type="button"
                            disabled={retryingId === item.comm_log_id}
                            onClick={() => void handleRetry(item.comm_log_id)}
                            className="inline-flex items-center gap-1 rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-semibold text-red-700 hover:bg-red-100 disabled:opacity-50"
                          >
                            <Send className="h-3 w-3" />
                            {retryingId === item.comm_log_id ? 'Retrying…' : 'Retry'}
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
          <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600">
            <span>
              Page {page} of {totalPages} ({data.total} total)
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage(p => Math.max(1, p - 1))}
                className="rounded-md border border-slate-200 bg-white px-3 py-1 font-medium hover:bg-slate-100 disabled:opacity-40"
              >
                Previous
              </button>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage(p => Math.min(totalPages, p + 1))}
                className="rounded-md border border-slate-200 bg-white px-3 py-1 font-medium hover:bg-slate-100 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>

      {/* Mail Details Modal */}
      {selected && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-[1px]"
          onClick={() => setSelected(null)}
        >
          <div
            className="flex max-h-[90vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
            onClick={e => e.stopPropagation()}
          >
            {/* Modal Header */}
            <div className="flex items-start justify-between gap-4 border-b border-slate-200 bg-slate-50 px-6 py-4">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={selected.status} />
                  {selected.req_code && (
                    <span className="rounded bg-indigo-100 px-2 py-0.5 font-mono text-xs font-semibold text-indigo-700">
                      {selected.req_code}
                    </span>
                  )}
                  <span className="text-xs font-medium text-slate-500">
                    {formatDateTime(selected.sent_at || selected.created_at)}
                  </span>
                </div>
                <h2 className="mt-1.5 truncate text-lg font-bold text-slate-900">
                  {selected.subject || selected.job_title || 'Sent Mail Details'}
                </h2>
                <p className="text-xs text-slate-500">
                  Vendor: <strong className="text-slate-800">{selected.company_name}</strong>
                  {selected.vendor_budget_snapshot && (
                    <>
                      {' '}
                      • <strong className="text-emerald-700">{selected.vendor_budget_snapshot}</strong>
                    </>
                  )}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setSelected(null)}
                className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {/* Modal Body */}
            <div className="flex-1 space-y-4 overflow-y-auto p-6">
              {selected.error_reason && (
                <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                  <div className="font-semibold">Error Reason</div>
                  <div className="mt-0.5 break-words text-xs">{selected.error_reason}</div>
                </div>
              )}

              {/* Headers */}
              <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs sm:grid-cols-2">
                <div>
                  <span className="font-semibold uppercase text-slate-500">From</span>
                  <div className="mt-0.5 break-all font-medium text-slate-900">{selected.from_email || '—'}</div>
                </div>
                <div>
                  <span className="font-semibold uppercase text-slate-500">To</span>
                  <div className="mt-0.5 break-all font-medium text-slate-900">
                    {selected.to_emails.join(', ') || '—'}
                  </div>
                </div>
                <div>
                  <span className="font-semibold uppercase text-slate-500">CC</span>
                  <div className="mt-0.5 break-all font-medium text-slate-900">
                    {selected.cc_emails.join(', ') || '—'}
                  </div>
                </div>
                <div>
                  <span className="font-semibold uppercase text-slate-500">BCC</span>
                  <div className="mt-0.5 break-all font-medium text-slate-900">
                    {selected.bcc_emails.join(', ') || '—'}
                  </div>
                </div>
              </div>

              {/* Snapshot summary */}
              {selected.jd_snapshot && (
                <div className="rounded-xl border border-slate-200 bg-white p-4 text-xs">
                  <div className="mb-2 font-semibold uppercase tracking-wide text-slate-500">
                    Requirement Snapshot Sent
                  </div>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-2 md:grid-cols-4">
                    <div>
                      <span className="text-slate-400">Title:</span>{' '}
                      <span className="font-medium text-slate-800">{selected.jd_snapshot.job_title || '—'}</span>
                    </div>
                    <div>
                      <span className="text-slate-400">Location:</span>{' '}
                      <span className="font-medium text-slate-800">{selected.jd_snapshot.location || '—'}</span>
                    </div>
                    <div>
                      <span className="text-slate-400">Work Mode:</span>{' '}
                      <span className="font-medium text-slate-800">{selected.jd_snapshot.work_mode || '—'}</span>
                    </div>
                    <div>
                      <span className="text-slate-400">Experience:</span>{' '}
                      <span className="font-medium text-slate-800">
                        {selected.jd_snapshot.overall_experience || '—'}
                      </span>
                    </div>
                  </div>
                </div>
              )}

              {/* Sandboxed email body preview */}
              <div className="overflow-hidden rounded-xl border border-slate-200">
                <div className="border-b border-slate-200 bg-slate-50 px-4 py-2 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Sent Email Body
                </div>
                {selected.body_html ? (
                  <iframe
                    title="Sent Email Body Preview"
                    sandbox=""
                    srcDoc={selected.body_html}
                    className="h-[360px] w-full bg-white"
                  />
                ) : (
                  <div className="p-6 text-center text-sm text-slate-400">No HTML body recorded.</div>
                )}
              </div>
            </div>

            {/* Modal Footer */}
            <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50 px-6 py-3">
              <div className="text-xs text-slate-500">
                Log ID: <span className="font-mono font-semibold text-slate-700">#{selected.comm_log_id}</span>
                {selected.replies_count > 0 && (
                  <span className="ml-3 font-semibold text-indigo-700">
                    {selected.replies_count} reply(ies) received
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2">
                {selected.status === 'FAILED' && (
                  <button
                    type="button"
                    disabled={retryingId === selected.comm_log_id}
                    onClick={() => void handleRetry(selected.comm_log_id)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-red-700 disabled:opacity-50"
                  >
                    <Send className="h-3.5 w-3.5" />
                    {retryingId === selected.comm_log_id ? 'Retrying…' : 'Retry Send'}
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setSelected(null)}
                  className="rounded-lg border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
