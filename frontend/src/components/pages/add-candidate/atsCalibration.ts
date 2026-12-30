export type ReviewRow = {
  split: 'calibration' | 'validation'
  recruiter_score: number
  ats_score: number
  resume_hash: string
  jd_hash: string
  revision: string
  components_json: string
}

export const COMPONENTS = ['skill_match', 'semantic_similarity', 'experience_match', 'education_match'] as const
const DEFAULT_WEIGHTS = [40, 30, 20, 10]
const HEADERS = ['split', 'recruiter_score', 'ats_score', 'resume_hash', 'jd_hash', 'revision', 'components_json'] as const
const REVISION = 'v3.1-evidence-20261230'
const FIXED_REVISION = 'v4-fixed-20261230-r4'
const isFixedRevision = (revision: string) => revision === FIXED_REVISION || revision === 'v4-fixed-20261230' || revision === 'v4-fixed-20261230-r2' || revision === 'v4-fixed-20261230-r3'
const supportedRevision = (revision: string) => revision === REVISION || isFixedRevision(revision)
const hashPattern = /^[a-f0-9]{64}$/

// The review export uses quoted CSV fields (including embedded JSON).
function csvRecords(text: string): string[][] {
  const rows: string[][] = []
  let row: string[] = [], field = '', quoted = false
  text = text.replace(/^\uFEFF/, '')
  const finishField = () => { row.push(field); field = '' }
  const finishRow = () => {
    finishField()
    if (row.some(Boolean)) rows.push(row)
    row = []
  }
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { field += '"'; i++ }
      else if (c === '"') quoted = false
      else field += c
    } else if (c === '"') {
      if (field.length) throw new Error('Malformed quoted CSV field.')
      quoted = true
    } else if (c === ',') finishField()
    else if (c === '\n') finishRow()
    else if (c === '\r') {
      if (text[i + 1] !== '\n') finishRow()
    } else field += c
  }
  if (quoted) throw new Error('An imported CSV has an unclosed quote.')
  if (field || row.length) finishRow()
  return rows
}

export function parseReviews(text: string): ReviewRow[] {
  const [header, ...rows] = csvRecords(text)
  if (!header || HEADERS.some(key => !header.includes(key))) throw new Error('Select an ATS recruiter-review CSV exported from the application.')
  return rows.map((record, index) => {
    if (record.length !== header.length) throw new Error('Invalid CSV row ' + (index + 2))
    const field = (key: typeof HEADERS[number]) => record[header.indexOf(key)]
    const split = field('split')
    if (split !== 'calibration' && split !== 'validation') throw new Error('Unknown review group.')
    const rating = field('recruiter_score'), score = field('ats_score')
    if (!rating.trim() || !score.trim()) throw new Error('A review has a missing score.')
    return {
      split, recruiter_score: Number(rating), ats_score: Number(score),
      resume_hash: field('resume_hash'), jd_hash: field('jd_hash'),
      revision: field('revision'), components_json: field('components_json'),
    }
  })
}

function values(row: ReviewRow) {
  const parsed: Record<string, unknown> = JSON.parse(row.components_json)
  const result = COMPONENTS.map(key => parsed[key])
  if (result.some(value => typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 100)) {
    throw new Error('A review contains invalid score components.')
  }
  return result as number[]
}

function prediction(features: number[], weights: number[]) {
  return features.reduce((sum, value, i) => sum + value * weights[i] / 100, 0)
}

export function mergeReviews(existing: ReviewRow[], incoming: ReviewRow[]): ReviewRow[] {
  const merged = new Map<string, ReviewRow>(), resumeSplits = new Map<string, string>(), jdSplits = new Map<string, string>()
  for (const row of [...existing, ...incoming]) {
    if (!supportedRevision(row.revision) || !hashPattern.test(row.resume_hash) || !hashPattern.test(row.jd_hash)) {
      throw new Error('A review is from an incompatible scoring revision.')
    }
    if (merged.size && merged.values().next().value?.revision !== row.revision) throw new Error('Use reviews from one scoring revision at a time.')
    if (row.split !== 'calibration' && row.split !== 'validation') throw new Error('Unknown review group.')
    if ([row.recruiter_score, row.ats_score].some(score => !Number.isFinite(score) || score < 0 || score > 100)) {
      throw new Error('Review scores must be between 0 and 100.')
    }
    if (Math.abs(prediction(values(row), DEFAULT_WEIGHTS) - row.ats_score) > 0.02) {
      throw new Error('An imported review uses a different baseline scoring formula.')
    }
    const key = row.resume_hash + row.jd_hash
    const previous = merged.get(key)
    if (previous) {
      if (previous.recruiter_score !== row.recruiter_score || previous.split !== row.split ||
          previous.ats_score !== row.ats_score || previous.components_json !== row.components_json) {
        throw new Error('Conflicting ratings exist for the same resume and JD. Resolve these before calibration.')
      }
      continue
    }
    for (const [mapping, hash] of [[resumeSplits, row.resume_hash], [jdSplits, row.jd_hash]] as const) {
      if (mapping.has(hash) && mapping.get(hash) !== row.split) {
        throw new Error('A resume or JD occurs in both groups. Use independent validation cases.')
      }
      mapping.set(hash, row.split)
    }
    merged.set(key, row)
  }
  return [...merged.values()]
}

type PreparedRow = { label: number; jd: string; features: number[] }
function metrics(rows: PreparedRow[], weights: number[]) {
  const predicted = rows.map(row => prediction(row.features, weights))
  const errors = rows.map((row, i) => Math.abs(predicted[i] - row.label))
  let comparisons = 0, agreements = 0
  for (let i = 0; i < rows.length; i++) {
    for (let j = i + 1; j < rows.length; j++) {
      if (rows[i].jd !== rows[j].jd || rows[i].label === rows[j].label) continue
      comparisons++
      if ((predicted[i] - predicted[j]) * (rows[i].label - rows[j].label) > 0) agreements++
    }
  }
  return {
    count: rows.length,
    mae: errors.reduce((sum, e) => sum + e, 0) / rows.length,
    withinTen: 100 * errors.filter(e => e <= 10).length / rows.length,
    ranking: comparisons ? 100 * agreements / comparisons : null,
    comparisons,
  }
}

export function fitReviews(input: ReviewRow[]) {
  const rows = mergeReviews([], input)
  const prepare = (split: ReviewRow['split']) => rows.filter(row => row.split === split)
    .map(row => ({ label: row.recruiter_score, jd: row.jd_hash, features: values(row) }))
  const calibration = prepare('calibration'), validation = prepare('validation')
  if (calibration.length < 10 || validation.length < 5) throw new Error('Collect at least 10 calibration and 5 independent validation ratings.')
  const base = DEFAULT_WEIGHTS
  const revision = rows[0].revision
  const loss = (weights: number[]) => calibration.reduce(
    (sum, row) => sum + Math.abs(prediction(row.features, weights) - row.label), 0
  ) / calibration.length + 0.02 * weights.reduce((sum, weight, i) => sum + Math.abs(weight - base[i]), 0)
  let best = base, bestLoss = loss(base)
  for (let skill = 30; !isFixedRevision(revision) && skill <= 55; skill += 5) {
    for (let semantic = 20; semantic <= 40; semantic += 5) {
      for (let experience = 10; experience <= 30; experience += 5) {
        const education = 100 - skill - semantic - experience
        if (education < 5 || education > 15) continue
        const candidate = [skill, semantic, experience, education]
        const candidateLoss = loss(candidate)
        if (candidateLoss < bestLoss) { best = candidate; bestLoss = candidateLoss }
      }
    }
  }
  return {
    schema: 'ats-calibration-proposal-v1',
    revision,
    calibrationReviews: rows,
    usedResumeHashes: [...new Set(rows.map(row => row.resume_hash))],
    usedJdHashes: [...new Set(rows.map(row => row.jd_hash))],
    baselineWeights: base,
    proposedWeights: best,
    calibrationBefore: metrics(calibration, base),
    calibrationAfter: metrics(calibration, best),
    validationBefore: metrics(validation, base),
    validationAfter: metrics(validation, best),
    activated: false,
  }
}

export type CalibrationResult = ReturnType<typeof fitReviews>

export type ValidationProposal = {
  schema: 'ats-calibration-proposal-v1'
  revision: string
  baselineWeights: number[]
  proposedWeights: number[]
  usedResumeHashes: string[]
  usedJdHashes: string[]
  calibrationReviews?: ReviewRow[]
}

export function parseProposal(text: string): ValidationProposal {
  const data = JSON.parse(text)
  const hashes = (value: unknown): value is string[] => Array.isArray(value) &&
    value.length > 0 && value.every(hash => typeof hash === 'string' && hashPattern.test(hash))
  const weights = (value: unknown): value is number[] => Array.isArray(value) &&
    value.length === 4 && value.every(weight => typeof weight === 'number' &&
      Number.isFinite(weight) && weight >= 0 && weight <= 100) &&
    Math.abs(value.reduce((sum, weight) => sum + weight, 0) - 100) < 0.001
  if (!data || data.schema !== 'ats-calibration-proposal-v1' || !supportedRevision(data.revision) ||
      !hashes(data.usedResumeHashes) || !hashes(data.usedJdHashes) ||
      !weights(data.baselineWeights) || !weights(data.proposedWeights) ||
      data.baselineWeights.some((weight: number, i: number) => weight !== DEFAULT_WEIGHTS[i])) {
    throw new Error('Use a current proposal downloaded from the scoring calibration panel.')
  }
  return {
    schema: data.schema, revision: data.revision,
    baselineWeights: data.baselineWeights, proposedWeights: data.proposedWeights,
    usedResumeHashes: data.usedResumeHashes, usedJdHashes: data.usedJdHashes,
    calibrationReviews: Array.isArray(data.calibrationReviews) ? mergeReviews([], data.calibrationReviews) : undefined,
  }
}

export function validateUnseenReviews(proposal: ValidationProposal, input: ReviewRow[]) {
  const rows = mergeReviews([], input)
  if (rows.some(row => row.revision !== proposal.revision)) throw new Error('Review engine differs from the proposal.')
  if (rows.some(row => row.split !== 'validation')) {
    throw new Error('Import only fresh rows labeled Validation.')
  }
  if (rows.length < 10) throw new Error('Collect at least 10 independently rated unseen pairs for this pilot.')
  const usedResumes = new Set(proposal.usedResumeHashes), usedJds = new Set(proposal.usedJdHashes)
  if (rows.some(row => usedResumes.has(row.resume_hash) || usedJds.has(row.jd_hash))) {
    throw new Error('An imported resume or JD was already included in the calibration proposal.')
  }
  const prepared = rows.map(row => ({ label: row.recruiter_score, jd: row.jd_hash, features: values(row) }))
  const before = metrics(prepared, proposal.baselineWeights)
  const after = metrics(prepared, proposal.proposedWeights)
  const scoreTargetMet = after.withinTen >= 85 && after.mae <= before.mae
  const rankingTargetMet = after.ranking !== null && after.ranking >= 90 &&
    (before.ranking === null || after.ranking >= before.ranking)
  return {
    schema: 'ats-unseen-validation-v1',
    revision: proposal.revision,
    baselineWeights: proposal.baselineWeights,
    proposedWeights: proposal.proposedWeights,
    before, after, scoreTargetMet, rankingTargetMet,
    activated: false,
    rows: rows.map((row, i) => ({
      resume_hash: row.resume_hash, jd_hash: row.jd_hash, recruiter_score: row.recruiter_score,
      current_score: prediction(prepared[i].features, proposal.baselineWeights),
      proposed_score: prediction(prepared[i].features, proposal.proposedWeights),
    })),
  }
}

export type UnseenValidationResult = ReturnType<typeof validateUnseenReviews>
