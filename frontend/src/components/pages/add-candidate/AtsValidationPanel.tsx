import React, { useState } from 'react'
import { mergeReviews, parseProposal, parseReviews, validateUnseenReviews } from './atsCalibration'
import type { ReviewRow, UnseenValidationResult, ValidationProposal } from './atsCalibration'

function downloadJson(value: object, filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: 'application/json' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function AtsValidationPanel() {
  const [proposal, setProposal] = useState<ValidationProposal | null>(null)
  const [reviews, setReviews] = useState<ReviewRow[]>([])
  const [result, setResult] = useState<UnseenValidationResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const importProposal = async (file?: File) => {
    if (!file) return
    setLoading(true)
    setError('')
    setResult(null)
    setProposal(null)
    try { setProposal(parseProposal(await file.text())) }
    catch (err) { setError(err instanceof Error ? err.message : 'Could not read proposal.') }
    finally { setLoading(false) }
  }
  const importReviews = async (files: FileList | null) => {
    if (!files?.length) return
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const incoming = (await Promise.all(Array.from(files).map(async file => parseReviews(await file.text())))).flat()
      setReviews(mergeReviews(reviews, incoming))
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not read reviews.') }
    finally { setLoading(false) }
  }
  const validate = () => {
    if (!proposal) return
    setError('')
    setResult(null)
    try { setResult(validateUnseenReviews(proposal, reviews)) }
    catch (err) { setError(err instanceof Error ? err.message : 'Validation failed.') }
  }
  const percent = (value: number | null) => value === null ? '—' : value.toFixed(1) + '%'
  return (
    <details className="rounded-lg border border-slate-200 p-3 space-y-3">
      <summary className="cursor-pointer text-xs font-semibold text-slate-700">Final accuracy validation</summary>
      <p className="text-xs text-slate-600">Use a saved calibration proposal and a fresh set of independently rated resumes and JDs. Evaluate at least 10 pairs, with multiple candidates per JD to measure ranking.</p>
      <label className="block text-xs font-medium text-slate-700">
        Import calibration proposal (JSON)
        <input type="file" accept=".json,application/json" disabled={loading}
          onChange={e => { void importProposal(e.target.files?.[0]); e.target.value = '' }}
          className="mt-1 block w-full text-xs" />
      </label>
      <label className="block text-xs font-medium text-slate-700">
        Import fresh review CSVs
        <input type="file" accept=".csv,text/csv" multiple disabled={loading}
          onChange={e => { void importReviews(e.target.files); e.target.value = '' }}
          className="mt-1 block w-full text-xs" />
      </label>
      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
        <span>{proposal ? 'Proposal loaded' : 'No proposal'} · {reviews.length} reviews</span>
        {reviews.length > 0 && <button type="button" disabled={loading}
          onClick={() => { setReviews([]); setResult(null); setError('') }}
          className="underline text-slate-600">Remove imported reviews</button>}
        <button type="button" disabled={loading || !proposal || reviews.length < 10}
          className="rounded-lg bg-violet-600 text-white px-3 py-2 font-semibold disabled:opacity-50"
          onClick={validate}>Run final validation</button>
      </div>
      {error && <p role="alert" className="text-xs text-rose-700">{error}</p>}
      {result && (
        <div className="space-y-2 text-xs text-slate-700">
          <table className="w-full text-left">
            <thead><tr><th>Unseen cases</th><th>Current</th><th>Proposed</th></tr></thead>
            <tbody>
              <tr><td className="py-1.5">Mean error (points)</td><td>{result.before.mae.toFixed(2)}</td><td>{result.after.mae.toFixed(2)}</td></tr>
              <tr><td className="py-1.5">Within 10 points</td><td>{percent(result.before.withinTen)}</td><td>{percent(result.after.withinTen)}</td></tr>
              <tr><td className="py-1.5">Ranking agreement</td><td>{percent(result.before.ranking)}</td><td>{percent(result.after.ranking)}</td></tr>
            </tbody>
          </table>
          <p>Score target (85% within 10 points and no increase in mean error): <strong>{result.scoreTargetMet ? 'Met' : 'Needs improvement'}</strong></p>
          <p>Ranking target (90% and no regression): <strong>{result.after.ranking === null ? 'Insufficient comparable pairs' : result.rankingTargetMet ? 'Met' : 'Needs improvement'}</strong></p>
          <p className="text-[11px] text-slate-500">Pilot validation only. Review sample size and label quality before applying weights.</p>
          <button type="button" onClick={() => downloadJson(result, 'ats-unseen-validation-report.json')}
            className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold">Download validation report</button>
          {!result.revision.startsWith('v4-fixed-') && result.scoreTargetMet && result.rankingTargetMet && proposal?.calibrationReviews && (
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-2 space-y-2">
              <p>Both validation targets were met. Export the optimization package for backend activation.</p>
              <button type="button" className="rounded-lg bg-emerald-700 text-white px-3 py-1.5 font-semibold"
                onClick={() => downloadJson({
                  schema: 'ats-optimization-package-v1',
                  calibrationReviews: proposal.calibrationReviews,
                  unseenReviews: reviews,
                  proposedWeights: result.proposedWeights,
                }, 'ats-optimization-package.json')}>Download optimization package</button>
            </div>
          )}
          {!result.revision.startsWith('v4-fixed-') && result.scoreTargetMet && result.rankingTargetMet && !proposal?.calibrationReviews && (
            <p className="text-[11px] text-amber-800">Re-export the proposal from the updated calibration panel to include its review data.</p>
          )}
          {(!result.scoreTargetMet || !result.rankingTargetMet) && (
            <p className="text-[11px] text-amber-800">Activation is unavailable until both targets are satisfied.</p>
          )}
        </div>
      )}
    </details>
  )
}
