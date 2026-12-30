import React, { useEffect, useState } from 'react'
import { COMPONENTS, fitReviews, mergeReviews, parseReviews } from './atsCalibration'
import type { CalibrationResult, ReviewRow } from './atsCalibration'

function downloadProposal(result: CalibrationResult) {
  const file = new Blob([JSON.stringify(result, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = 'ats-calibration-proposal.json'
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function AtsCalibrationPanel({ sessionReviews }: { sessionReviews: ReviewRow[] }) {
  const [imported, setImported] = useState<ReviewRow[]>([])
  const [result, setResult] = useState<CalibrationResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => { setResult(null) }, [sessionReviews])
  let count = { calibration: 0, validation: 0 }
  let mergeError = ''
  try {
    for (const row of mergeReviews(sessionReviews, imported)) count[row.split]++
  } catch (err) { mergeError = err instanceof Error ? err.message : 'Review data is invalid.' }
  const importFiles = async (files: FileList | null) => {
    if (!files?.length) return
    setLoading(true)
    setError('')
    setResult(null)
    try {
      const incoming = (await Promise.all(Array.from(files).map(async file => parseReviews(await file.text())))).flat()
      const next = mergeReviews(imported, incoming)
      mergeReviews(sessionReviews, next)
      setImported(next)
    } catch (err) { setError(err instanceof Error ? err.message : 'Could not import reviews.') }
    finally { setLoading(false) }
  }
  const calibrate = () => {
    setError('')
    setResult(null)
    try { setResult(fitReviews(mergeReviews(sessionReviews, imported))) }
    catch (err) { setError(err instanceof Error ? err.message : 'Calibration failed.') }
  }
  const labels = ['Skill', 'Semantic similarity', 'Experience', 'Education']
  const effectiveError = error || mergeError
  return (
    <details className="rounded-lg border border-slate-200 p-3 space-y-3">
      <summary className="cursor-pointer text-xs font-semibold text-slate-700">Scoring calibration</summary>
      <p className="text-xs text-slate-600">Combine review exports with this session. Collect at least 10 calibration ratings and 5 independent validation ratings.</p>
      <label className="block text-xs font-medium text-slate-700">
        Import review CSVs
        <input type="file" accept=".csv,text/csv" multiple disabled={loading}
          onChange={e => { void importFiles(e.target.files); e.target.value = '' }}
          className="mt-1 block w-full text-xs" />
      </label>
      <div className="flex flex-wrap items-center gap-3 text-xs text-slate-600">
        <span>{count.calibration} calibration · {count.validation} validation</span>
        {imported.length > 0 && <button type="button" disabled={loading}
          onClick={() => { setImported([]); setResult(null); setError('') }}
          className="text-xs underline text-slate-600">Remove imported reviews</button>}
        <button type="button" disabled={loading || !!mergeError || count.calibration < 10 || count.validation < 5}
          onClick={calibrate} className="rounded-lg bg-violet-600 px-3 py-2 font-semibold text-white disabled:opacity-50">
          Calculate proposed weights
        </button>
      </div>
      {effectiveError && <p role="alert" className="text-xs text-rose-700">{effectiveError}</p>}
      {result && (
        <div className="space-y-2 text-xs text-slate-700">
          <table className="w-full text-left">
            <thead><tr><th>Component</th><th>Current</th><th>Proposed</th></tr></thead>
            <tbody>{COMPONENTS.map((key, i) => (
              <tr key={key} className="border-t border-slate-100"><td className="py-1.5">{labels[i]}</td>
                <td>{result.baselineWeights[i]}%</td><td>{result.proposedWeights[i]}%</td></tr>
            ))}</tbody>
          </table>
          <table className="w-full text-left">
            <thead><tr><th>Validation measure</th><th>Current</th><th>Proposed</th></tr></thead>
            <tbody>
              <tr><td className="py-1.5">Mean error (points)</td><td>{result.validationBefore.mae.toFixed(2)}</td><td>{result.validationAfter.mae.toFixed(2)}</td></tr>
              <tr><td className="py-1.5">Within 10 points</td><td>{result.validationBefore.withinTen.toFixed(1)}%</td><td>{result.validationAfter.withinTen.toFixed(1)}%</td></tr>
              <tr><td className="py-1.5">Ranking agreement</td><td>{result.validationBefore.ranking?.toFixed(1) ?? '—'}{result.validationBefore.ranking !== null && '%'}</td><td>{result.validationAfter.ranking?.toFixed(1) ?? '—'}{result.validationAfter.ranking !== null && '%'}</td></tr>
            </tbody>
          </table>
          <p className="text-[11px] text-slate-500">{result.revision.startsWith('v4-fixed-') ? 'V4 uses fixed 40/30/20/10 weights.' : 'Proposal only · The live scoring weights have not changed.'}</p>
          <button type="button" className="rounded-lg border border-slate-300 px-3 py-1.5 font-semibold" onClick={() => downloadProposal(result)}>Download proposal</button>
        </div>
      )}
    </details>
  )
}
