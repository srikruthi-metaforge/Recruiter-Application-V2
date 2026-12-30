import React, { useRef, useState } from 'react'
import {
  Upload,
  FileText,
  X,
  Gauge,
  XCircle,
  Sparkles,
} from 'lucide-react'
import { api } from '../../../lib/api'
import type { AddCandidateVm } from './useAddCandidatePage'
import { AtsCalibrationPanel } from './AtsCalibrationPanel'
import { AtsValidationPanel } from './AtsValidationPanel'
import type { ReviewRow } from './atsCalibration'

type ReviewData = {
  resume_hash: string
  jd_hash: string
  components: Record<string, number>
  revision: string
}
type FinalAtsResult = { portal: { engine: string; score: number }; review?: ReviewData }
function downloadReviews(rows: ReviewRow[]) {
  const headers = ['split', 'recruiter_score', 'ats_score', 'resume_hash', 'jd_hash', 'revision', 'components_json'] as const
  const quote = (value: string | number) => '"' + String(value).replace(/"/g, '""') + '"'
  const csv = [headers.join(','), ...rows.map(row => headers.map(key => quote(row[key])).join(','))].join('\r\n')
  const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'ats-recruiter-reviews.csv'
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function AddCandidateAtsInline({ vm }: { vm: AddCandidateVm }) {
  const { selectedFile, requirements = [] } = vm

  const jdFileInputRef = useRef<HTMLInputElement>(null)
  const [jdFile, setJdFile] = useState<File | null>(null)
  const [jdText, setJdText] = useState('')
  const [manualResumeText, setManualResumeText] = useState('')
  const [selectedReqId, setSelectedReqId] = useState('')
  const [jobTitleKeywords, setJobTitleKeywords] = useState('')
  const [isDraggingJd, setIsDraggingJd] = useState(false)
  const [isExtractingJd, setIsExtractingJd] = useState(false)
  const [isScoring, setIsScoring] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<FinalAtsResult | null>(null)
  const [reviewMode, setReviewMode] = useState(false)
  const [recruiterScore, setRecruiterScore] = useState('')
  const [reviewSplit, setReviewSplit] = useState<ReviewRow['split']>('calibration')
  const [reviews, setReviews] = useState<ReviewRow[]>([])
  const [lastReview, setLastReview] = useState<ReviewRow | null>(null)
  const [hasScored, setHasScored] = useState(false)
  const [reviewNotice, setReviewNotice] = useState('')
  const reviewRowsRef = useRef<ReviewRow[]>([])
  const averageError = reviews.length
    ? reviews.reduce((sum, row) => sum + Math.abs(row.recruiter_score - row.ats_score), 0) / reviews.length
    : 0

  // Ignore late responses when the recruiter changes either side of the comparison.
  const scoreVersion = useRef(0)
  const fileVersion = useRef(0)
  React.useEffect(() => {
    scoreVersion.current += 1
    setResult(null)
    setError(null)
    setLastReview(null)
    setRecruiterScore('')
    setHasScored(false)
    setReviewNotice('')
  }, [selectedFile, manualResumeText, jdText, jdFile, jobTitleKeywords])

  const handleSelectJdFile = async (file: File) => {
    setError(null)
    const ext = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
    if (!['.pdf', '.docx', '.doc', '.txt'].includes(ext)) {
      setError(`Unsupported JD file "${file.name}". Allowed: PDF, DOCX, DOC, TXT.`)
      return
    }
    const version = ++fileVersion.current
    setJdFile(file)
    setJdText('') // Prevent stale text from a previous JD leaking into this run
    setSelectedReqId('')
    setIsExtractingJd(true)
    try {
      if (ext === '.txt') {
        const text = await file.text()
        if (version === fileVersion.current) setJdText(text.trim())
      } else {
        const form = new FormData()
        form.append('file', file)
        const resp = await api.upload<{ success: boolean; text: string }>(
          '/ai/final-ats/extract-text',
          form,
        )
        if (version === fileVersion.current && resp?.text) setJdText(resp.text)
      }
    } catch (err: any) {
      if (version !== fileVersion.current) return
      // Keep the file attached so /score can still attempt direct extraction
      setError(err?.message || `Could not preview text from "${file.name}". You can still calculate the JD match.`)
    } finally {
      if (version === fileVersion.current) setIsExtractingJd(false)
    }
  }

  const handlePickRequirement = (reqId: string) => {
    setSelectedReqId(reqId)
    if (!reqId) return
    const req = requirements.find((r) => (r._id || r.id) === reqId)
    if (!req) return
    fileVersion.current += 1
    setIsExtractingJd(false)
    setJdFile(null)
    setJobTitleKeywords(req.title || '')
    const lines = [
      req.title ? `Role: ${req.title}` : '',
      req.skills?.length ? `Required Skills:\n${req.skills.join(', ')}` : '',
      req.location ? `Location: ${req.location}` : '',
    ].filter(Boolean)
    setJdText(lines.join('\n\n'))
  }

  const handleRunScore = async () => {
    if (isScoring) return
    const rating = Number(recruiterScore)
    const reviewing = reviewMode && !hasScored
    if (reviewing && (!recruiterScore.trim() || !Number.isFinite(rating) || rating < 0 || rating > 100)) {
      setError('Enter your independent match score from 0 to 100 before calculating.')
      return
    }
    setLastReview(null)
    setReviewNotice('')
    setResult(null)
    setError(null)
    if (!selectedFile && !manualResumeText.trim()) {
      setError('Drop a resume file in the box above (or paste resume text below).')
      return
    }
    if (!jdFile && !jdText.trim()) {
      setError('Upload an existing JD file (PDF/DOCX/DOC/TXT) or enter JD text manually.')
      return
    }
    const version = scoreVersion.current
    setIsScoring(true)
    try {
      const form = new FormData()
      if (selectedFile) {
        form.append('resume', selectedFile)
      } else if (manualResumeText.trim()) {
        form.append('resumeText', manualResumeText.trim())
      }
      if (jdText.trim()) {
        form.append('jdText', jdText.trim())
      } else if (jdFile) {
        form.append('jdFile', jdFile)
      }
      if (jobTitleKeywords.trim()) {
        form.append('jobTitleKeywords', jobTitleKeywords.trim())
      }
      const resp = await api.upload<{ success: boolean; data: FinalAtsResult }>(
        '/ai/final-ats/score',
        form,
      )
      if (version !== scoreVersion.current) return
      if (!Number.isFinite(resp?.data?.portal?.score)) {
        throw new Error('JD match score unavailable. Please retry after the scoring service updates.')
      }
      setResult(resp.data)
      setHasScored(true)
      if (reviewing) {
        const evidence = resp.data.review
        if (!evidence || !['v3.1', 'v4'].includes(resp.data.portal.engine)) {
          setReviewNotice('Review was not recorded because the scoring engine used its fallback.')
          return
        }
        if (!['v3.1-evidence-20261230', 'v4-fixed-20261230', 'v4-fixed-20261230-r2', 'v4-fixed-20261230-r3', 'v4-fixed-20261230-r4'].includes(evidence.revision)) {
          setReviewNotice('Calibrated scoring weights are active. This review belongs to a different scoring revision.')
          return
        }
        const recorded = reviewRowsRef.current
        if (recorded.some(row => row.resume_hash === evidence.resume_hash && row.jd_hash === evidence.jd_hash)) {
          setReviewNotice('This resume and JD were already reviewed in this session.')
          return
        }
        if (recorded.some(row => row.split !== reviewSplit &&
          (row.resume_hash === evidence.resume_hash || row.jd_hash === evidence.jd_hash))) {
          setReviewNotice('Use the same review group for matching resumes or JDs. This review was not recorded.')
          return
        }
        const row: ReviewRow = {
          split: reviewSplit,
          recruiter_score: rating,
          ats_score: resp.data.portal.score,
          resume_hash: evidence.resume_hash,
          jd_hash: evidence.jd_hash,
          revision: evidence.revision,
          components_json: JSON.stringify(evidence.components),
        }
        reviewRowsRef.current = [...recorded, row]
        setReviews(reviewRowsRef.current)
        setLastReview(row)
      }
    } catch (err: any) {
      if (version === scoreVersion.current) setError(err?.message || 'Failed to calculate the JD match.')
    } finally {
      setIsScoring(false)
    }
  }

  return (
    <div className="bg-white rounded-xl border border-violet-200 p-4 space-y-4 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
            <Gauge className="w-4 h-4 text-violet-600" />
            Resume and JD Match
          </h3>
          <p className="text-[11px] text-slate-500 mt-0.5">
            {selectedFile ? (
              <>
                Using resume from box above:{' '}
                <span className="font-semibold text-emerald-700">{selectedFile.name}</span>
              </>
            ) : (
              'Drop a resume in the Resume Parser box above (or paste resume text), then add a JD file or manual text.'
            )}
          </p>
        </div>

        <button
          type="button"
          onClick={handleRunScore}
          disabled={isScoring || isExtractingJd}
          className="px-4 py-2 rounded-lg text-xs font-semibold text-white bg-violet-600 hover:bg-violet-700 shadow-xs transition-colors flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
        >
          <Sparkles className="w-3.5 h-3.5" />
          {isScoring ? 'Calculating...' : 'Calculate JD Match'}
        </button>
      </div>

      {/* JD UPLOAD + MANUAL JD TEXT */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* EXISTING JD FILE DROPZONE */}
        <div className="space-y-2">
          <label className="text-[11px] font-semibold text-slate-700 block">
            Add Existing JD File (PDF, DOCX, DOC, TXT)
          </label>
          <input
            ref={jdFileInputRef}
            type="file"
            accept=".pdf,.docx,.doc,.txt"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0]
              if (f) handleSelectJdFile(f)
              e.target.value = ''
            }}
          />
          <div
            onClick={() => jdFileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault()
              setIsDraggingJd(true)
            }}
            onDragLeave={() => setIsDraggingJd(false)}
            onDrop={(e) => {
              e.preventDefault()
              setIsDraggingJd(false)
              const f = e.dataTransfer.files?.[0]
              if (f) handleSelectJdFile(f)
            }}
            className={`rounded-xl border-2 border-dashed p-3.5 text-center cursor-pointer transition-all ${
              isDraggingJd
                ? 'border-violet-500 bg-violet-50'
                : jdFile
                  ? 'border-emerald-300 bg-emerald-50/40'
                  : 'border-slate-300 hover:border-violet-400 bg-slate-50/50'
            }`}
          >
            {isExtractingJd ? (
              <p className="text-xs font-semibold text-violet-700">Reading JD file...</p>
            ) : jdFile ? (
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="flex items-center gap-1.5 font-semibold text-emerald-800 truncate">
                  <FileText className="w-4 h-4 text-emerald-600 shrink-0" />
                  {jdFile.name}
                  <span className="text-[10px] font-normal text-emerald-700">
                    ({jdText.length.toLocaleString()} chars)
                  </span>
                </span>
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation()
                    setJdFile(null)
                  }}
                  className="text-slate-400 hover:text-rose-600 cursor-pointer"
                  title="Remove JD file"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>
            ) : (
              <div className="space-y-1">
                <Upload className="w-4 h-4 text-violet-600 mx-auto" />
                <p className="text-xs text-slate-700">
                  Drop existing JD file here or{' '}
                  <span className="text-violet-600 underline font-semibold">browse</span>
                </p>
                <p className="text-[10px] text-slate-400">PDF, DOCX, DOC, TXT</p>
              </div>
            )}
          </div>

          {requirements.length > 0 && (
            <select
              value={selectedReqId}
              onChange={(e) => handlePickRequirement(e.target.value)}
              className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-[11px] text-slate-700 focus:outline-none focus:ring-2 focus:ring-violet-500"
            >
              <option value="">Or choose a saved requirement JD...</option>
              {requirements.map((r) => {
                const id = r._id || r.id
                return (
                  <option key={id} value={id}>
                    {[r.reqCode, r.title, r.client].filter(Boolean).join(' • ')}
                  </option>
                )
              })}
            </select>
          )}

          <input
            type="text"
            value={jobTitleKeywords}
            onChange={(e) => setJobTitleKeywords(e.target.value)}
            placeholder="Optional target job title keywords (comma-separated, e.g. Backend Engineer, Python Developer)"
            className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-[11px] text-slate-800 focus:outline-none focus:ring-2 focus:ring-violet-500"
          />
        </div>

        {/* MANUAL JD TEXT FIELD */}
        <div className="space-y-2">
          <label className="text-[11px] font-semibold text-slate-700 block">
            Manual JD Text <span className="font-normal text-slate-400">(type or paste job description)</span>
          </label>
          <textarea
            value={jdText}
            onChange={(e) => { fileVersion.current += 1; setIsExtractingJd(false); setJdText(e.target.value) }}
            rows={5}
            placeholder="Paste job description text manually (Required skills, Preferred skills, Experience, Education)..."
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs text-slate-800 focus:outline-none focus:ring-2 focus:ring-violet-500"
          />
          {!selectedFile && (
            <textarea
              value={manualResumeText}
              onChange={(e) => setManualResumeText(e.target.value)}
              rows={2}
              placeholder="No resume file dropped above? Optionally paste resume text here..."
              className="w-full rounded-xl border border-slate-200 px-3 py-1.5 text-[11px] text-slate-800 focus:outline-none focus:ring-2 focus:ring-emerald-500"
            />
          )}
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 p-3 space-y-2">
        <label className="flex items-center gap-2 text-xs font-semibold text-slate-700">
          <input type="checkbox" checked={reviewMode} disabled={isScoring || hasScored}
            onChange={e => setReviewMode(e.target.checked)} />
          Recruiter review mode
        </label>
        {(reviewMode || reviews.length > 0) && (
          <>
            {reviewMode && (
              <>
                <p className="text-[11px] text-slate-500">Enter your own resume-to-JD score before calculating. Use a new resume and JD for validation.</p>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <label className="text-[11px] font-medium text-slate-700">
                    Recruiter score (%)
                    <input type="number" min={0} max={100} step="any" value={recruiterScore}
                      disabled={isScoring || hasScored} onChange={e => setRecruiterScore(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-200 px-3 py-2" placeholder="0–100" />
                  </label>
                  <label className="text-[11px] font-medium text-slate-700">
                    Review group
                    <select value={reviewSplit} disabled={isScoring || hasScored}
                      onChange={e => setReviewSplit(e.target.value as ReviewRow['split'])}
                      className="mt-1 block w-full rounded-lg border border-slate-200 px-3 py-2">
                      <option value="calibration">Calibration</option>
                      <option value="validation">Validation</option>
                    </select>
                  </label>
                </div>
              </>
            )}
            <AtsCalibrationPanel sessionReviews={reviews} />
            <AtsValidationPanel />
            {reviewNotice && <p role="status" className="text-xs text-amber-800">{reviewNotice}</p>}
            {reviews.length > 0 && (
              <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
                <span>{reviews.length} reviews · Mean difference {averageError.toFixed(1)} points</span>
                <button type="button" onClick={() => downloadReviews(reviews)}
                  className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold hover:bg-slate-50">
                  Download review CSV
                </button>
                <p className="w-full text-[11px] text-slate-500">Download before leaving this panel. The review export contains hashes and scores only.</p>
              </div>
            )}
          </>
        )}
      </div>

      {error && (
        <div className="rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700 flex items-center gap-2">
          <XCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {lastReview && (
        <div role="status" className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
          Recruiter score {lastReview.recruiter_score}% · Absolute difference {Math.abs(lastReview.recruiter_score - lastReview.ats_score).toFixed(2)} points
        </div>
      )}
      {result && (
        <div role="status" className="flex items-center justify-between gap-3 rounded-xl border border-violet-200 bg-violet-50 px-4 py-3">
          <span className="text-sm font-semibold text-violet-900">ATS Score</span>
          <strong className="text-2xl font-bold tabular-nums text-violet-900">{result.portal.score}%</strong>
        </div>
      )}
    </div>
  )
}
