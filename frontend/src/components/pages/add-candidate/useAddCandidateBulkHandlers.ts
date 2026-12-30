import { apiErrorMessage } from '../../../services/candidatePayload'
import { filesService, resumeParserService, uploadedFileId, type ParsedResume } from '../../../services/workspace.service'
import type { AddCandidateVmState, BulkQueueItem } from './useAddCandidatePageState'

const ALLOWED = /\.(pdf|docx?|txt|png|jpe?g|webp|bmp|tiff?)$/i
const MAX_BYTES = 15 * 1024 * 1024

/**
 * Bulk import: resumes are queued, parsed one-by-one via the single-file endpoint
 * (same reliable path as Retry) so one slow or failing file never times out or fails
 * the entire batch, and each card updates immediately as it finishes.
 */
export function useAddCandidateBulkHandlers(
  s: AddCandidateVmState,
  h: { applyParsedToForm: (d: ParsedResume) => void; showError: (m: string) => void },
) {
  const { bulkQueue, setBulkQueue, activeQueueId, setActiveQueueId, setSelectedFile, setResumeFileId } = s

  const patch = (ids: string[], update: (q: BulkQueueItem) => Partial<BulkQueueItem>) =>
    setBulkQueue((prev) => prev.map((q) => (ids.includes(q.id) ? { ...q, ...update(q) } : q)))

  const parseItems = async (items: BulkQueueItem[]) => {
    const ids = items.map((b) => b.id)
    patch(ids, () => ({ status: 'queued', error: undefined }))

    for (const item of items) {
      patch([item.id], () => ({ status: 'parsing', error: undefined }))
      try {
        const [res, storedId] = await Promise.all([
          resumeParserService.parse(item.file),
          filesService
            .upload(item.file)
            .then((stored) => uploadedFileId(stored))
            .catch(() => ''),
        ])
        if (res?.data) {
          patch([item.id], (q) => ({
            status: 'parsed',
            data: res.data,
            error: undefined,
            resumeFileId: storedId || q.resumeFileId || undefined,
          }))
        } else {
          patch([item.id], (q) => ({
            status: 'failed',
            error: 'Could not parse this resume',
            resumeFileId: storedId || q.resumeFileId || undefined,
          }))
        }
      } catch (err) {
        patch([item.id], () => ({ status: 'failed', error: apiErrorMessage(err) }))
      }
    }
  }

  const handleAddBulkFiles = (files: File[]) => {
    const MAX_BULK_RESUMES = 5
    const activeItems = bulkQueue.filter((q) => q.status !== 'submitted')
    const availableSlots = Math.max(0, MAX_BULK_RESUMES - activeItems.length)

    if (availableSlots <= 0) {
      h.showError(
        `Limit reached: Maximum of ${MAX_BULK_RESUMES} resumes allowed in bulk import at a time. Please review, submit, or remove existing resumes before adding more.`
      )
      return
    }

    let filesToProcess = files
    if (filesToProcess.length > availableSlots) {
      h.showError(
        `Bulk import limit is ${MAX_BULK_RESUMES} resumes. Taking the first ${availableSlots} file(s) out of ${files.length}.`
      )
      filesToProcess = filesToProcess.slice(0, availableSlots)
    }

    const accepted: BulkQueueItem[] = []
    const rejected: string[] = []
    filesToProcess.forEach((file, i) => {
      if (!ALLOWED.test(file.name) || file.size > MAX_BYTES) {
        rejected.push(file.name)
        return
      }
      accepted.push({ id: `${Date.now()}-${i}-${file.name}`, file, status: 'queued' })
    })
    if (rejected.length) h.showError(`Skipped (unsupported type or over 15 MB): ${rejected.join(', ')}`)
    if (!accepted.length) return
    setBulkQueue((prev) => [...prev, ...accepted])
    void parseItems(accepted)
  }

  const handleReviewQueueItem = (id: string) => {
    const item = bulkQueue.find((q) => q.id === id)
    if (!item?.data) return
    setActiveQueueId(id)
    h.applyParsedToForm(item.data)
    setSelectedFile(item.file)
    setResumeFileId(item.resumeFileId || null)
  }

  const handleRetryQueueItem = (id: string) => {
    const item = bulkQueue.find((q) => q.id === id)
    if (item) void parseItems([item])
  }

  const handleRemoveQueueItem = (id: string) => {
    setBulkQueue((prev) => prev.filter((q) => q.id !== id))
    if (activeQueueId === id) setActiveQueueId(null)
  }

  const handleClearSubmitted = () => setBulkQueue((prev) => prev.filter((q) => q.status !== 'submitted'))

  const handleClearAll = () => {
    setBulkQueue([])
    if (activeQueueId) setActiveQueueId(null)
  }

  return { handleAddBulkFiles, handleReviewQueueItem, handleRetryQueueItem, handleRemoveQueueItem, handleClearSubmitted, handleClearAll }
}
