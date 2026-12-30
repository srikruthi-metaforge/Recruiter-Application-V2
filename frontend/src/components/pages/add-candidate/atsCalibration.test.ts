import { describe, expect, it } from 'vitest'
import { fitReviews, mergeReviews, parseReviews, parseProposal, validateUnseenReviews, type ReviewRow } from './atsCalibration'
const components_json = JSON.stringify({skill_match: 80, semantic_similarity: 60, experience_match: 70, education_match: 100})
const hash = (i: number) => i.toString(16).padStart(64, '0')
const row = (i: number, split: ReviewRow['split'], score = 74): ReviewRow => ({
  split, recruiter_score: score, ats_score: 74, resume_hash: hash(i), jd_hash: hash(i + 100),
  revision: 'v3.1-evidence-20261230', components_json,
})

describe('ATS score calibration', () => {
  it('keeps the exact baseline when it matches labels', () => {
    const reviews = Array.from({length: 15}, (_, i) => row(i, i < 10 ? 'calibration' : 'validation'))
    const result = fitReviews(reviews)
    expect(result.proposedWeights).toEqual([40,30,20,10])
    expect(result.validationAfter.mae).toBe(0)
    expect(result.activated).toBe(false)
  })
  it('never uses validation ratings to select weights', () => {
    const train = Array.from({length:10}, (_, i) => row(i,'calibration',80))
    const validation = Array.from({length:5}, (_, i) => row(i+10,'validation',80))
    const first = fitReviews([...train,...validation])
    const second = fitReviews([...train,...validation.map(r=>({...r,recruiter_score:20}))])
    expect(first.proposedWeights).toEqual(second.proposedWeights)
    expect(first.validationAfter.mae).not.toEqual(second.validationAfter.mae)
  })
  it('rejects group overlap and conflicting ratings', () => {
    expect(() => mergeReviews([row(1,'calibration')],[{...row(2,'validation'),resume_hash:hash(1)}])).toThrow('both groups')
    expect(() => mergeReviews([row(1,'calibration')],[row(1,'calibration',82)])).toThrow('Conflicting')
    expect(mergeReviews([row(1,'calibration')],[row(1,'calibration')])).toHaveLength(1)
  })
  it('reads the actual quoted CSV format', () => {
    const a = row(1,'calibration')
    const header = Object.keys(a)
    const csv = '\uFEFF'+header.join(',')+'\r\n'+Object.values(a).map(v=>'"'+String(v).replace(/"/g,'""')+'"').join(',')+'\r\n'
    expect(parseReviews(csv)).toEqual([a])
    expect(() => parseReviews('bad,header')).toThrow()
  })
  it('rejects missing labels and insufficient independent groups', () => {
    expect(() => fitReviews([row(1,'calibration')])).toThrow('at least 10')
    expect(() => mergeReviews([], [{...row(1,'calibration'),recruiter_score:NaN}])).toThrow('between 0 and 100')
  })
})

describe('Independent final validation', () => {
  const old = Array.from({length: 15}, (_, i) => row(i, i < 10 ? 'calibration' : 'validation'))
  const proposal = parseProposal(JSON.stringify(fitReviews(old)))
  const fresh = Array.from({length: 10}, (_, i) => row(i + 50, 'validation'))
  it('evaluates fixed weights on unseen pairs without activation', () => {
    const result = validateUnseenReviews(proposal, fresh)
    expect(result.after.mae).toBe(0)
    expect(result.scoreTargetMet).toBe(true)
    expect(result.rankingTargetMet).toBe(false)
    expect(result.activated).toBe(false)
  })
  it('rejects documents and JDs used in either earlier group', () => {
    expect(() => validateUnseenReviews(proposal, [...fresh.slice(1), {...fresh[0], resume_hash:old[0].resume_hash}])).toThrow('already included')
    expect(() => validateUnseenReviews(proposal, [...fresh.slice(1), {...fresh[0], jd_hash:old[14].jd_hash}])).toThrow('already included')
  })
  it('requires valid proposal metadata and fresh validation labels', () => {
    expect(() => parseProposal(JSON.stringify({...proposal, usedJdHashes:[]}))).toThrow('current proposal')
    expect(() => validateUnseenReviews(proposal, fresh.slice(0, 9))).toThrow('at least 10')
    expect(() => validateUnseenReviews(proposal, [...fresh.slice(1), {...fresh[0], split:'calibration'}])).toThrow('only fresh')
  })
  it('checks per-JD ranking agreement', () => {
    const candidates = fresh.map((r, i) => ({
      ...r, jd_hash: hash(222), recruiter_score: i % 2 ? 74 : 70,
      ats_score: i % 2 ? 74 : 70,
      components_json: i % 2 ? components_json : JSON.stringify({skill_match:70,semantic_similarity:60,experience_match:70,education_match:100})
    }))
    const result = validateUnseenReviews(proposal, candidates)
    expect(result.after.ranking).toBe(100)
    expect(result.rankingTargetMet).toBe(true)
  })
})
