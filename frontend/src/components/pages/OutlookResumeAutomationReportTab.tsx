import React, { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  Briefcase,
  Calendar,
  Clock,
  Download,
  Eye,
  EyeOff,
  FileText,
  Folder,
  Layers,
  MapPin,
  Paperclip,
  RefreshCw,
  User,
  UserPlus,
  Users,
  X,
} from 'lucide-react'
import { api } from '../../lib/api'
import { PaginationFooter } from '../ui/PaginationFooter'
import { maskEmail, maskPhone } from './candidate-repository/masking'

interface RecruiterOption {
  recruiterId: string
  name: string
  email: string
  active: boolean
}

interface RecruiterSummaryRow {
  recruiterId: string
  name: string
  email: string
  inbox: number
  junk: number
  total: number
  parsed: number
  failed: number
  duplicates: number
  pending: number
}

interface ParsedCandidateInfo {
  name: string
  email: string | null
  phone: string | null
  linkedInUrl: string | null
  technology: string | null
  currentCompany: string | null
  totalExperience: string | null
  relevantExperience: string | null
  qualification: string | null
  skills: string | null
  currentLocation: string | null
  parser: string | null
}

interface DetailRow {
  id: number
  recruiterId: string
  recruiterName: string
  fileName: string
  folder: 'Inbox' | 'Junk'
  receivedAt: string | null
  status: 'parsed' | 'failed' | 'duplicate' | 'pending'
  statusLabel: string
  reason: string
  fileHash?: string | null
  mimeType?: string | null
  sizeBytes?: number | null
  hasFile?: boolean
  parsedCandidate?: ParsedCandidateInfo | null
}

interface OutlookReportResponse {
  kpis: {
    total: number
    parsed: number
    failed: number
    duplicates: number
    pending: number
  }
  recruiters: RecruiterSummaryRow[]
  details: DetailRow[]
  recruiterOptions: RecruiterOption[]
}

function formatReceivedDate(iso: string | null): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const day = String(d.getDate()).padStart(2, '0')
  const month = d.toLocaleString('en-US', { month: 'short' })
  const hh = String(d.getHours()).padStart(2, '0')
  const mm = String(d.getMinutes()).padStart(2, '0')
  return `${day} ${month}, ${hh}:${mm}`
}

function formatFileSize(bytes?: number | null): string {
  if (!bytes || bytes <= 0) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function StatusBadge({ status, label }: { status: DetailRow['status']; label: string }) {
  const styles: Record<DetailRow['status'], string> = {
    parsed: 'bg-emerald-50 text-emerald-700 border border-emerald-200/80',
    failed: 'bg-rose-50 text-rose-700 border border-rose-200/80',
    duplicate: 'bg-amber-50 text-amber-700 border border-amber-200/80',
    pending: 'bg-slate-100 text-slate-700 border border-slate-200/80',
  }
  return (
    <span className={`inline-flex items-center whitespace-nowrap px-3 py-1 rounded-full text-xs font-bold ${styles[status]}`}>
      {label}
    </span>
  )
}

function ParsedCandidateDetailModal({
  row,
  onClose,
}: {
  row: DetailRow
  onClose: () => void
}) {
  const [unmasked, setUnmasked] = useState(false)
  const [secondsLeft, setSecondsLeft] = useState(20)
  const [downloadingResume, setDownloadingResume] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)

  const handleDownloadResume = async () => {
    setDownloadingResume(true)
    setDownloadError(null)
    try {
      const resp = await fetch(
        `/api/v1/candidates/outlook-automation-report/attachments/${row.id}/download`,
        { method: 'GET', credentials: 'include' },
      )
      if (!resp.ok) {
        const body = await resp.json().catch(() => null)
        throw new Error(body?.message || `Download failed (${resp.status})`)
      }
      const blob = await resp.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = row.fileName || 'resume.pdf'
      a.click()
      URL.revokeObjectURL(url)
    } catch (err: any) {
      setDownloadError(err?.message || 'Unable to download resume file.')
    } finally {
      setDownloadingResume(false)
    }
  }

  useEffect(() => {
    if (!unmasked) return
    setSecondsLeft(20)
    const interval = setInterval(() => {
      setSecondsLeft(prev => {
        if (prev <= 1) {
          setUnmasked(false)
          return 20
        }
        return prev - 1
      })
    }, 1000)
    return () => clearInterval(interval)
  }, [unmasked])

  const cand = row.parsedCandidate
  const displayName = cand?.name || row.fileName.replace(/\.[^.]+$/, '') || 'Candidate'
  const skillsList = (cand?.skills || '')
    .split(/[,;\n|]/)
    .map(s => s.trim())
    .filter(Boolean)

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 backdrop-blur-xs p-4 animate-in fade-in duration-200"
      onClick={onClose}
    >
      <div
        className="bg-white rounded-3xl shadow-2xl w-full max-w-3xl max-h-[90vh] overflow-hidden border border-slate-100 font-sans flex flex-col"
        onClick={e => e.stopPropagation()}
      >
        {/* Header — matches Candidate Repository CandidateDetailModal */}
        <div className="px-6 py-5 border-b border-slate-100 flex items-center justify-between bg-slate-50/50">
          <div className="flex items-center gap-3">
            <div className="w-12 h-12 rounded-2xl bg-[#6B3BF6]/10 text-[#6B3BF6] flex items-center justify-center font-extrabold text-lg border border-[#6B3BF6]/20 shrink-0">
              {displayName.charAt(0).toUpperCase()}
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-xl font-bold text-slate-900 tracking-tight">{displayName}</h2>
                <StatusBadge status={row.status} label={row.statusLabel} />
              </div>
              <p className="text-xs text-slate-500 mt-0.5">
                Attachment ID: <strong className="font-mono text-slate-700">#{row.id}</strong> • Sourced via{' '}
                <strong className="text-slate-700">{row.folder}</strong> by {row.recruiterName} on{' '}
                {formatReceivedDate(row.receivedAt)}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-600 p-1.5 rounded-xl hover:bg-slate-100 transition-colors cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Scrollable Body */}
        <div className="flex-1 min-h-0 p-6 overflow-y-auto space-y-4">
          {/* Section 1: Contact & Identification */}
          <div className="bg-slate-50/70 border border-slate-200/80 rounded-2xl p-4 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
                <User className="w-3.5 h-3.5 text-[#6B3BF6]" />
                Contact &amp; Identification
              </h3>
              {(cand?.email || cand?.phone) && (
                <button
                  type="button"
                  onClick={() => setUnmasked(v => !v)}
                  className={`px-2.5 py-1 rounded-lg border text-xs font-bold transition-all cursor-pointer flex items-center gap-1.5 ${
                    unmasked
                      ? 'bg-amber-50 border-amber-300 text-amber-700 shadow-2xs'
                      : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                  }`}
                >
                  {unmasked ? (
                    <>
                      <EyeOff className="w-3.5 h-3.5 text-amber-600" />
                      <span>Re-mask ({secondsLeft}s)</span>
                    </>
                  ) : (
                    <>
                      <Eye className="w-3.5 h-3.5 text-slate-500" />
                      <span>Reveal Contact (20s)</span>
                    </>
                  )}
                </button>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4 text-xs">
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Full Name</span>
                <span className="font-bold text-slate-900">{displayName}</span>
              </div>
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Email Address</span>
                <span className="font-mono font-semibold text-slate-800 break-all">
                  {cand?.email ? (unmasked ? cand.email : maskEmail(cand.email)) : '—'}
                </span>
              </div>
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Phone Number</span>
                <span className="font-mono font-semibold text-slate-800">
                  {cand?.phone ? (unmasked ? cand.phone : maskPhone(cand.phone)) : '—'}
                </span>
              </div>
              {cand?.linkedInUrl && (
                <div className="sm:col-span-2 md:col-span-3">
                  <span className="text-slate-400 block text-[11px] font-medium">LinkedIn</span>
                  <a
                    href={cand.linkedInUrl.startsWith('http') ? cand.linkedInUrl : `https://${cand.linkedInUrl}`}
                    target="_blank"
                    rel="noreferrer"
                    className="font-semibold text-[#6B3BF6] hover:underline break-all"
                  >
                    {cand.linkedInUrl}
                  </a>
                </div>
              )}
            </div>
          </div>

          {/* Section 2: Professional Profile & Education */}
          <div className="border border-slate-200/80 rounded-2xl p-4 space-y-3 bg-white">
            <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <Briefcase className="w-3.5 h-3.5 text-[#6B3BF6]" />
              Professional Profile &amp; Education
            </h3>

            {!cand ? (
              <p className="text-xs text-slate-500 font-medium">
                No parsed candidate data available yet for this attachment ({row.reason}).
              </p>
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                <div>
                  <span className="text-slate-400 block text-[11px] font-medium">Primary Technology / Role</span>
                  <span className="font-extrabold text-slate-900 text-sm">{cand.technology || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px] font-medium">Current Company</span>
                  <span className="font-bold text-slate-800">{cand.currentCompany || 'Not specified'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px] font-medium">Total Experience</span>
                  <span className="font-bold text-slate-900">{cand.totalExperience || '—'}</span>
                </div>
                <div>
                  <span className="text-slate-400 block text-[11px] font-medium">Relevant Experience</span>
                  <span className="font-bold text-slate-900">
                    {cand.relevantExperience || cand.totalExperience || '—'}
                  </span>
                </div>
                <div className="sm:col-span-2">
                  <span className="text-slate-400 block text-[11px] font-medium">Qualification &amp; Education</span>
                  <span className="font-semibold text-slate-800">{cand.qualification || '—'}</span>
                </div>
                <div className="sm:col-span-2">
                  <span className="text-slate-400 block text-[11px] font-medium mb-1">
                    Key Skills &amp; Competencies
                  </span>
                  {skillsList.length > 0 ? (
                    <div className="flex flex-wrap gap-1.5">
                      {skillsList.map((skill, idx) => (
                        <span
                          key={idx}
                          className="px-2.5 py-1 bg-purple-50 text-[#6B3BF6] border border-purple-200/60 rounded-lg text-[11px] font-bold"
                        >
                          {skill}
                        </span>
                      ))}
                    </div>
                  ) : (
                    <span className="text-slate-500">—</span>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Section 3: Location & Resume Attachment Metadata */}
          <div className="border border-slate-200/80 rounded-2xl p-4 space-y-3 bg-white">
            <h3 className="text-xs font-bold text-slate-400 uppercase tracking-wider flex items-center gap-1.5">
              <MapPin className="w-3.5 h-3.5 text-[#6B3BF6]" />
              Location &amp; Resume Attachment
            </h3>
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4 text-xs">
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Current Location</span>
                <span className="font-bold text-slate-900">{cand?.currentLocation || '—'}</span>
              </div>
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Source Folder</span>
                <span className="font-bold text-slate-900">{row.folder}</span>
              </div>
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">File Size</span>
                <span className="font-bold text-slate-900">{formatFileSize(row.sizeBytes)}</span>
              </div>
              <div className="sm:col-span-2">
                <span className="text-slate-400 block text-[11px] font-medium">Resume File</span>
                <div className="flex flex-wrap items-center gap-2 mt-0.5">
                  <span className="font-bold text-slate-800 inline-flex items-center gap-1.5 break-all">
                    <FileText className="w-3.5 h-3.5 text-[#6B3BF6] shrink-0" />
                    {row.fileName}
                  </span>
                </div>
              </div>
              <div>
                <span className="text-slate-400 block text-[11px] font-medium">Parser</span>
                <span className="font-bold text-slate-800 uppercase">{cand?.parser || '—'}</span>
              </div>
              <div className="sm:col-span-2 md:col-span-3">
                <span className="text-slate-400 block text-[11px] font-medium">Processing Status Note</span>
                <span className="font-semibold text-slate-700">{row.reason}</span>
              </div>
            </div>
          </div>
        </div>

        {/* Footer */}
        <div className="px-6 py-3.5 border-t border-slate-100 bg-slate-50/50 flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            {downloadError && (
              <span className="text-xs font-bold text-rose-600">{downloadError}</span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleDownloadResume}
              disabled={downloadingResume || row.hasFile === false}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-extrabold bg-white border border-purple-200 text-[#6B3BF6] hover:bg-purple-50 transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              title={row.hasFile === false ? 'No stored resume file available' : 'Download original resume'}
            >
              <Download className="w-3.5 h-3.5" />
              <span>{downloadingResume ? 'Downloading...' : 'Download Resume'}</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              className="px-5 py-2 rounded-xl text-xs font-extrabold bg-[#6B3BF6] hover:bg-[#5B2DE6] text-white transition-colors cursor-pointer"
            >
              Close
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

export function OutlookResumeAutomationReportTab() {
  const [recruiterId, setRecruiterId] = useState<string>('all')
  const [folder, setFolder] = useState<string>('all')
  const [statusFilter, setStatusFilter] = useState<string>('all')
  const [detailStatusFilter, setDetailStatusFilter] = useState<string>('all')
  const [fromDate, setFromDate] = useState<string>('')
  const [toDate, setToDate] = useState<string>('')
  const [selectedRecruiterId, setSelectedRecruiterId] = useState<string | null>(null)
  const [viewingRow, setViewingRow] = useState<DetailRow | null>(null)

  const [recruiterPage, setRecruiterPage] = useState<number>(1)
  const [recruiterPageSize, setRecruiterPageSize] = useState<number>(10)
  const [detailPage, setDetailPage] = useState<number>(1)
  const [detailPageSize, setDetailPageSize] = useState<number>(10)

  const [data, setData] = useState<OutlookReportResponse | null>(null)
  const [loading, setLoading] = useState<boolean>(true)
  const [error, setError] = useState<string | null>(null)
  const [downloading, setDownloading] = useState<boolean>(false)

  const fetchReport = async () => {
    setLoading(true)
    setError(null)
    try {
      const params = new URLSearchParams()
      if (recruiterId !== 'all') params.set('recruiterId', recruiterId)
      if (folder !== 'all') params.set('folder', folder)
      if (statusFilter !== 'all') params.set('status', statusFilter)
      if (fromDate) params.set('from', fromDate)
      if (toDate) params.set('to', toDate)
      const qs = params.toString()
      const res = await api.get<OutlookReportResponse>(
        `/candidates/outlook-automation-report${qs ? `?${qs}` : ''}`,
      )
      setData(res)
      setRecruiterPage(1)
      setDetailPage(1)
      if (res.recruiters.length > 0) {
        setSelectedRecruiterId(prev =>
          prev && res.recruiters.some(r => r.recruiterId === prev)
            ? prev
            : res.recruiters[0].recruiterId,
        )
      } else {
        setSelectedRecruiterId(null)
      }
    } catch (err: any) {
      setError(err?.message || 'Failed to load Outlook Resume Automation Report.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    fetchReport()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recruiterId, folder, statusFilter, fromDate, toDate])

  useEffect(() => {
    setDetailPage(1)
  }, [selectedRecruiterId, detailStatusFilter])

  const allRecruiters = data?.recruiters || []
  const recruiterTotalPages = Math.max(1, Math.ceil(allRecruiters.length / recruiterPageSize))
  const pagedRecruiters = useMemo(() => {
    const start = (recruiterPage - 1) * recruiterPageSize
    return allRecruiters.slice(start, start + recruiterPageSize)
  }, [allRecruiters, recruiterPage, recruiterPageSize])

  const selectedRecruiter = useMemo(
    () => allRecruiters.find(r => r.recruiterId === selectedRecruiterId) || null,
    [allRecruiters, selectedRecruiterId],
  )

  const visibleDetails = useMemo(() => {
    const rows = data?.details || []
    return rows.filter(row => {
      if (selectedRecruiterId && row.recruiterId !== selectedRecruiterId) return false
      if (detailStatusFilter !== 'all' && row.status !== detailStatusFilter) return false
      return true
    })
  }, [data, selectedRecruiterId, detailStatusFilter])

  const detailTotalPages = Math.max(1, Math.ceil(visibleDetails.length / detailPageSize))
  const pagedDetails = useMemo(() => {
    const start = (detailPage - 1) * detailPageSize
    return visibleDetails.slice(start, start + detailPageSize)
  }, [visibleDetails, detailPage, detailPageSize])

  const handleDownloadExcel = async () => {
    if (!data) return
    setDownloading(true)
    try {
      const ExcelJS = (await import('exceljs')).default
      const workbook = new ExcelJS.Workbook()

      const summarySheet = workbook.addWorksheet('Recruiter Summary')
      summarySheet.columns = [
        { header: 'Recruiter', key: 'name', width: 26 },
        { header: 'Email', key: 'email', width: 32 },
        { header: 'Inbox', key: 'inbox', width: 10 },
        { header: 'Junk', key: 'junk', width: 10 },
        { header: 'Total', key: 'total', width: 10 },
        { header: 'Parsed & Added', key: 'parsed', width: 16 },
        { header: 'Failed', key: 'failed', width: 10 },
        { header: 'Duplicates', key: 'duplicates', width: 12 },
        { header: 'Pending / Review', key: 'pending', width: 16 },
      ]
      summarySheet.getRow(1).font = { bold: true }
      for (const r of data.recruiters) {
        summarySheet.addRow(r)
      }

      const detailSheet = workbook.addWorksheet('Resume Processing Details')
      detailSheet.columns = [
        { header: 'Recruiter', key: 'recruiterName', width: 24 },
        { header: 'Resume File', key: 'fileName', width: 32 },
        { header: 'Folder', key: 'folder', width: 12 },
        { header: 'Received', key: 'received', width: 18 },
        { header: 'Status', key: 'statusLabel', width: 18 },
        { header: 'Reason', key: 'reason', width: 36 },
      ]
      detailSheet.getRow(1).font = { bold: true }
      for (const d of data.details) {
        detailSheet.addRow({
          recruiterName: d.recruiterName,
          fileName: d.fileName,
          folder: d.folder,
          received: formatReceivedDate(d.receivedAt),
          statusLabel: d.statusLabel,
          reason: d.reason,
        })
      }

      const buffer = await workbook.xlsx.writeBuffer()
      const blob = new Blob([buffer], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `outlook-resume-automation-report-${new Date().toISOString().slice(0, 10)}.xlsx`
      a.click()
      URL.revokeObjectURL(url)
    } finally {
      setDownloading(false)
    }
  }

  const kpis = data?.kpis || { total: 0, parsed: 0, failed: 0, duplicates: 0, pending: 0 }

  return (
    <div className="space-y-5 w-full">
      {/* HEADER */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-extrabold text-slate-900 tracking-tight">
            Outlook Resume Automation Report
          </h2>
          <p className="text-xs text-slate-500 font-medium mt-0.5">
            Live Inbox &amp; Junk resume extraction metrics for existing recruiters in the application.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={fetchReport}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl text-xs font-bold bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 transition-colors cursor-pointer disabled:opacity-60"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>

          <button
            type="button"
            onClick={handleDownloadExcel}
            disabled={downloading || !data}
            className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-xs font-extrabold bg-[#6B3BF6] hover:bg-[#5B2DE6] text-white shadow-sm shadow-purple-500/20 transition-all cursor-pointer disabled:opacity-60"
          >
            <Download className="w-4 h-4" />
            <span>{downloading ? 'Exporting...' : 'Download Excel'}</span>
          </button>
        </div>
      </div>

      {/* FILTER BAR */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="relative flex items-center bg-white border border-slate-200/90 rounded-2xl px-3.5 py-2.5 shadow-2xs">
          <Users className="w-4 h-4 text-slate-400 mr-2.5 shrink-0" />
          <select
            value={recruiterId}
            onChange={e => setRecruiterId(e.target.value)}
            className="w-full bg-transparent text-xs font-bold text-slate-800 focus:outline-none cursor-pointer"
          >
            <option value="all">All Recruiters</option>
            {(data?.recruiterOptions || []).map(r => (
              <option key={r.recruiterId} value={r.recruiterId}>
                {r.name}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center gap-1.5 bg-white border border-slate-200/90 rounded-2xl px-3.5 py-2 shadow-2xs">
          <Calendar className="w-4 h-4 text-slate-400 shrink-0" />
          <input
            type="date"
            value={fromDate}
            onChange={e => setFromDate(e.target.value)}
            className="w-full bg-transparent text-[11px] font-bold text-slate-700 focus:outline-none"
            title="From date"
          />
          <span className="text-slate-300 text-xs">–</span>
          <input
            type="date"
            value={toDate}
            onChange={e => setToDate(e.target.value)}
            className="w-full bg-transparent text-[11px] font-bold text-slate-700 focus:outline-none"
            title="To date"
          />
        </div>

        <div className="relative flex items-center bg-white border border-slate-200/90 rounded-2xl px-3.5 py-2.5 shadow-2xs">
          <Folder className="w-4 h-4 text-slate-400 mr-2.5 shrink-0" />
          <select
            value={folder}
            onChange={e => setFolder(e.target.value)}
            className="w-full bg-transparent text-xs font-bold text-slate-800 focus:outline-none cursor-pointer"
          >
            <option value="all">All Folders</option>
            <option value="inbox">Inbox</option>
            <option value="junkemail">Junk</option>
          </select>
        </div>

        <div className="relative flex items-center bg-white border border-slate-200/90 rounded-2xl px-3.5 py-2.5 shadow-2xs">
          <Layers className="w-4 h-4 text-slate-400 mr-2.5 shrink-0" />
          <select
            value={statusFilter}
            onChange={e => setStatusFilter(e.target.value)}
            className="w-full bg-transparent text-xs font-bold text-slate-800 focus:outline-none cursor-pointer"
          >
            <option value="all">All Statuses</option>
            <option value="parsed">Parsed &amp; added</option>
            <option value="failed">Failed</option>
            <option value="duplicate">Duplicate</option>
            <option value="pending">Pending / Review</option>
          </select>
        </div>
      </div>

      {error && (
        <div className="bg-rose-50 border border-rose-200 rounded-2xl px-4 py-3 text-xs font-bold text-rose-700">
          {error}
        </div>
      )}

      {/* 5 KPI CARDS */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-5 gap-3.5">
        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-2xs flex items-center justify-between">
          <div>
            <p className="text-[10px] font-extrabold text-slate-500 uppercase tracking-wider">
              Resume Attachments
            </p>
            <p className="text-2xl font-extrabold text-slate-900 mt-1">{kpis.total}</p>
          </div>
          <div className="w-10 h-10 rounded-xl bg-[#F3EFFE] flex items-center justify-center shrink-0">
            <Paperclip className="w-5 h-5 text-[#6B3BF6]" />
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-2xs flex items-center justify-between">
          <div>
            <p className="text-[10px] font-extrabold text-slate-500 uppercase tracking-wider">
              Parsed &amp; Added
            </p>
            <p className="text-2xl font-extrabold text-emerald-600 mt-1">{kpis.parsed}</p>
          </div>
          <div className="w-10 h-10 rounded-xl bg-emerald-50 flex items-center justify-center shrink-0">
            <UserPlus className="w-5 h-5 text-emerald-600" />
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-2xs flex items-center justify-between">
          <div>
            <p className="text-[10px] font-extrabold text-slate-500 uppercase tracking-wider">
              Failed
            </p>
            <p className="text-2xl font-extrabold text-rose-600 mt-1">{kpis.failed}</p>
          </div>
          <div className="w-10 h-10 rounded-xl bg-rose-50 flex items-center justify-center shrink-0">
            <AlertTriangle className="w-5 h-5 text-rose-600" />
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-2xs flex items-center justify-between">
          <div>
            <p className="text-[10px] font-extrabold text-slate-500 uppercase tracking-wider">
              Duplicates Skipped
            </p>
            <p className="text-2xl font-extrabold text-amber-600 mt-1">{kpis.duplicates}</p>
          </div>
          <div className="w-10 h-10 rounded-xl bg-amber-50 flex items-center justify-center shrink-0">
            <Layers className="w-5 h-5 text-amber-600" />
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200/80 p-4 shadow-2xs flex items-center justify-between col-span-2 md:col-span-1">
          <div>
            <p className="text-[10px] font-extrabold text-slate-500 uppercase tracking-wider">
              Pending / Review
            </p>
            <p className="text-2xl font-extrabold text-slate-700 mt-1">{kpis.pending}</p>
          </div>
          <div className="w-10 h-10 rounded-xl bg-slate-100 flex items-center justify-center shrink-0">
            <Clock className="w-5 h-5 text-slate-600" />
          </div>
        </div>
      </div>

      {/* RECRUITER-WISE PROCESSING SUMMARY */}
      <div className="bg-white rounded-3xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-100">
          <h3 className="text-sm font-extrabold text-slate-900">
            Recruiter-wise processing summary
          </h3>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-100 text-[10px] font-extrabold text-slate-500 uppercase tracking-wider bg-slate-50/60">
                <th className="px-6 py-3">Recruiter</th>
                <th className="px-4 py-3 text-center">Inbox</th>
                <th className="px-4 py-3 text-center">Junk</th>
                <th className="px-4 py-3 text-center">Total</th>
                <th className="px-4 py-3 text-center">Parsed &amp; Added</th>
                <th className="px-4 py-3 text-center">Failed</th>
                <th className="px-4 py-3 text-center">Duplicates</th>
                <th className="px-4 py-3 text-center">Pending</th>
                <th className="px-6 py-3 text-center">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {loading && !data ? (
                <tr>
                  <td colSpan={9} className="px-6 py-8 text-center text-slate-400 font-medium">
                    Loading recruiter metrics...
                  </td>
                </tr>
              ) : pagedRecruiters.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-6 py-8 text-center text-slate-400 font-medium">
                    No existing recruiters found for the selected filters.
                  </td>
                </tr>
              ) : (
                pagedRecruiters.map(row => {
                  const isSelected = row.recruiterId === selectedRecruiterId
                  return (
                    <tr
                      key={row.recruiterId}
                      className={`transition-colors ${
                        isSelected ? 'bg-[#F8F5FF]/70' : 'hover:bg-slate-50/70'
                      }`}
                    >
                      <td className="px-6 py-3.5">
                        <div className="font-extrabold text-slate-900">{row.name}</div>
                        <div className="text-[11px] text-slate-400 font-medium">{row.email}</div>
                      </td>
                      <td className="px-4 py-3.5 text-center font-bold text-slate-700">{row.inbox}</td>
                      <td className="px-4 py-3.5 text-center font-bold text-slate-700">{row.junk}</td>
                      <td className="px-4 py-3.5 text-center">
                        <span className="inline-flex min-w-[34px] justify-center px-2.5 py-1 rounded-full text-xs font-extrabold bg-[#F3EFFE] text-[#6B3BF6]">
                          {row.total}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 text-center">
                        <span className="inline-flex min-w-[34px] justify-center px-2.5 py-1 rounded-full text-xs font-extrabold bg-emerald-50 text-emerald-700">
                          {row.parsed}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 text-center">
                        <span className="inline-flex min-w-[34px] justify-center px-2.5 py-1 rounded-full text-xs font-extrabold bg-rose-50 text-rose-700">
                          {row.failed}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 text-center">
                        <span className="inline-flex min-w-[34px] justify-center px-2.5 py-1 rounded-full text-xs font-extrabold bg-amber-50 text-amber-700">
                          {row.duplicates}
                        </span>
                      </td>
                      <td className="px-4 py-3.5 text-center">
                        <span className="inline-flex min-w-[34px] justify-center px-2.5 py-1 rounded-full text-xs font-extrabold bg-slate-100 text-slate-700">
                          {row.pending}
                        </span>
                      </td>
                      <td className="px-6 py-3.5 text-center">
                        <button
                          type="button"
                          onClick={() => setSelectedRecruiterId(row.recruiterId)}
                          className={`px-3.5 py-1.5 rounded-xl text-xs font-extrabold transition-all cursor-pointer ${
                            isSelected
                              ? 'bg-[#6B3BF6] text-white shadow-sm'
                              : 'bg-[#F3EFFE] text-[#6B3BF6] hover:bg-[#E7DFFD]'
                          }`}
                        >
                          View details
                        </button>
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
        <PaginationFooter
          currentPage={recruiterPage}
          totalPages={recruiterTotalPages}
          totalItems={allRecruiters.length}
          pageSize={recruiterPageSize}
          onPageChange={setRecruiterPage}
          onPageSizeChange={setRecruiterPageSize}
          itemLabel="recruiters"
        />
      </div>

      {/* RESUME PROCESSING DETAILS */}
      <div className="bg-white rounded-3xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <h3 className="text-sm font-extrabold text-slate-900">
            Resume processing details
            {selectedRecruiter ? ` — ${selectedRecruiter.name}` : ''}
          </h3>
          <div className="flex items-center bg-white border border-slate-200 rounded-xl px-3 py-1.5 w-fit">
            <Layers className="w-3.5 h-3.5 text-slate-400 mr-2 shrink-0" />
            <select
              value={detailStatusFilter}
              onChange={e => setDetailStatusFilter(e.target.value)}
              className="bg-transparent text-xs font-bold text-slate-700 focus:outline-none cursor-pointer"
            >
              <option value="all">All Statuses</option>
              <option value="parsed">Parsed &amp; added</option>
              <option value="failed">Failed</option>
              <option value="duplicate">Duplicate</option>
              <option value="pending">Pending / Review</option>
            </select>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-slate-100 text-[10px] font-extrabold text-slate-500 uppercase tracking-wider bg-slate-50/60">
                <th className="px-4 py-3">Resume File</th>
                <th className="px-3 py-3">Recruiter</th>
                <th className="px-3 py-3 text-center">Folder</th>
                <th className="px-3 py-3 whitespace-nowrap">Received</th>
                <th className="px-3 py-3 text-center">Status</th>
                <th className="px-3 py-3">Reason</th>
                <th className="px-4 py-3 text-center whitespace-nowrap">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-xs">
              {pagedDetails.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-6 py-8 text-center text-slate-400 font-medium">
                    No processed resume attachments yet
                    {selectedRecruiter ? ` for ${selectedRecruiter.name}` : ''}.
                  </td>
                </tr>
              ) : (
                pagedDetails.map(item => (
                  <tr key={`${item.recruiterId}-${item.id}`} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <div className="flex items-center gap-2 font-bold text-slate-900">
                        <FileText className="w-4 h-4 text-[#6B3BF6] shrink-0" />
                        <span className="truncate max-w-[190px]" title={item.fileName}>{item.fileName}</span>
                      </div>
                    </td>
                    <td className="px-3 py-3 font-bold text-slate-700 whitespace-nowrap">
                      {item.recruiterName}
                    </td>
                    <td className="px-3 py-3 text-center">
                      <span
                        className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs font-bold whitespace-nowrap ${
                          item.folder === 'Junk'
                            ? 'bg-purple-50 text-purple-700 border border-purple-200/80'
                            : 'bg-[#EEF2FF] text-[#5B51D8] border border-[#C7D2FE]/80'
                        }`}
                      >
                        {item.folder}
                      </span>
                    </td>
                    <td className="px-3 py-3 font-medium text-slate-600 whitespace-nowrap">
                      {formatReceivedDate(item.receivedAt)}
                    </td>
                    <td className="px-3 py-3 text-center">
                      <StatusBadge status={item.status} label={item.statusLabel} />
                    </td>
                    <td className="px-3 py-3 text-slate-600 font-medium max-w-[210px] truncate" title={item.reason}>
                      {item.reason}
                    </td>
                    <td className="px-4 py-3 text-center">
                      <button
                        type="button"
                        onClick={() => setViewingRow(item)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-extrabold bg-[#F3EFFE] text-[#6B3BF6] hover:bg-[#6B3BF6] hover:text-white transition-all cursor-pointer whitespace-nowrap shrink-0"
                        title="View parsed candidate details"
                      >
                        <Eye className="w-3.5 h-3.5 shrink-0" />
                        <span>View</span>
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        <PaginationFooter
          currentPage={detailPage}
          totalPages={detailTotalPages}
          totalItems={visibleDetails.length}
          pageSize={detailPageSize}
          onPageChange={setDetailPage}
          onPageSizeChange={setDetailPageSize}
          itemLabel="resumes"
        />
      </div>

      {/* PARSED CANDIDATE DETAIL MODAL */}
      {viewingRow && (
        <ParsedCandidateDetailModal row={viewingRow} onClose={() => setViewingRow(null)} />
      )}
    </div>
  )
}
