import { api } from '../lib/api'

export interface SavedDraftItem {
  id: string
  type: 'candidate' | 'requirement'
  title: string
  subtitle: string
  savedAt: string
  createdBy: string
  status?: string
  data: any
}

const LEGACY_STORAGE_KEY = 'mrap_saved_drafts_v1'

let draftsMemory: SavedDraftItem[] = []
let migrationPromise: Promise<void> | null = null

function readLegacyStorage(): SavedDraftItem[] {
  if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(LEGACY_STORAGE_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? (parsed as SavedDraftItem[]) : []
  } catch {
    return []
  }
}

function clearLegacyStorage() {
  if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') return
  try {
    window.localStorage.removeItem(LEGACY_STORAGE_KEY)
  } catch {
    // Ignore storage cleanup errors
  }
}

async function migrateLegacyDraftsOnce(): Promise<void> {
  if (migrationPromise) return migrationPromise
  migrationPromise = (async () => {
    const legacy = readLegacyStorage()
    if (!legacy.length) return
    const failed: SavedDraftItem[] = []
    for (const item of legacy) {
      try {
        await api.post<SavedDraftItem>('/saved-drafts', {
          type: item.type === 'requirement' ? 'requirement' : 'candidate',
          title: item.title || 'Draft',
          subtitle: item.subtitle || '',
          createdBy: item.createdBy || '',
          status: item.status || 'Saved for Later',
          data: item.data && typeof item.data === 'object' ? item.data : {},
        })
      } catch {
        failed.push(item)
      }
    }
    if (failed.length === 0) {
      clearLegacyStorage()
    }
  })()
  try {
    await migrationPromise
  } finally {
    migrationPromise = null
  }
}

/** Returns the latest in-memory cache (hydrated from MongoDB via fetchSavedDrafts). */
export function getSavedDrafts(): SavedDraftItem[] {
  return draftsMemory
}

/** Loads all saved drafts for the signed-in user from MongoDB (migrating legacy localStorage once). */
export async function fetchSavedDrafts(): Promise<SavedDraftItem[]> {
  await migrateLegacyDraftsOnce()
  const items = await api.get<SavedDraftItem[]>('/saved-drafts')
  draftsMemory = Array.isArray(items) ? items : []
  return draftsMemory
}

/** Saves a new draft directly to MongoDB and updates the local cache. */
export async function saveDraftItem(
  item: Omit<SavedDraftItem, 'id' | 'savedAt'>,
): Promise<SavedDraftItem> {
  const created = await api.post<SavedDraftItem>('/saved-drafts', item)
  draftsMemory = [created, ...draftsMemory.filter(d => d.id !== created.id)]
  return created
}

/** Deletes a saved draft from MongoDB (soft-delete) and updates the local cache. */
export async function removeSavedDraft(id: string): Promise<SavedDraftItem[]> {
  await api.delete(`/saved-drafts/${encodeURIComponent(id)}`)
  draftsMemory = draftsMemory.filter(item => item.id !== id)
  return draftsMemory
}
