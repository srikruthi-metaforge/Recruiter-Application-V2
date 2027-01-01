import { api } from '../lib/api'

export interface VendorRecord {
  id: number
  company_name: string
  location?: string
  contact_name?: string
  primary_email: string
  cc_emails?: string
  phone?: string
  is_active: number | boolean
}

export interface VendorDispatchPreview {
  vendor_id: number
  company_name: string
  from: string
  to: string[]
  cc: string[]
  bcc?: string[]
  subject: string
  html: string
  budget_display: string
}

export interface VendorSummary {
  requirementId: string
  reqCode: string
  vendorBudget: string
  vendorBudgetCurrency: string
  vendorBudgetModified?: boolean
  vendorBudgetReason?: string | null
  dispatches: Array<{
    id: number
    comm_log_id: number
    vendor_id: number
    company_name: string
    from_email: string
    to_emails: string[]
    cc_emails: string[]
    bcc_emails?: string[]
    subject: string
    vendor_budget_snapshot: string
    status: string
    error_reason?: string | null
    sent_at?: string | null
    created_at?: string | null
  }>
  replies: Array<{
    id: number
    vendor_id?: number | null
    company_name: string
    from_email: string
    subject: string
    body_preview?: string
    received_at?: string
    match_status: string
    match_method?: string
    attachments: Array<{
      id: number
      original_filename: string
      parse_status?: string | null
      processing_status?: string | null
      identity_status?: string | null
      extracted_name?: string | null
      extracted_email?: string | null
      extracted_phone?: string | null
      extracted_experience?: string | null
      completeness_score?: number | null
      error_reason?: string | null
    }>
  }>
  counts: {
    sent: number
    replies: number
  }
}

export interface SentMailRecord {
  comm_log_id: number
  dispatch_id: number | null
  requirement_id: string | null
  req_code: string
  job_title: string
  vendor_id: number | null
  company_name: string
  vendor_location: string
  from_email: string
  sent_by: string
  sent_by_name?: string
  sent_by_role?: string
  to_emails: string[]
  cc_emails: string[]
  bcc_emails: string[]
  subject: string
  body_html: string
  vendor_budget_snapshot: string
  jd_snapshot: Record<string, any> | null
  status: string
  error_reason?: string | null
  conversation_id?: string | null
  subject_tag?: string | null
  replies_count: number
  sent_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface SentMailsResponse {
  items: SentMailRecord[]
  total: number
  page: number
  limit: number
  counts: {
    total: number
    sent: number
    failed: number
    pending: number
  }
  senders: string[]
  vendors: Array<{ id: number; company_name: string }>
  isSuperAdmin: boolean
}

export const vendorsService = {
  list: () => api.get<VendorRecord[]>('/vendors'),
  create: (body: Omit<VendorRecord, 'id' | 'is_active'> & { is_active?: boolean }) =>
    api.post<VendorRecord>('/vendors', body),
  update: (id: number, body: Partial<VendorRecord>) =>
    api.put<VendorRecord>(`/vendors/${id}`, body),
  saveBudget: (reqKey: string, vendorBudget: string, currency?: string) =>
    api.put<{
      ok: boolean
      vendorBudget: string
      vendorBudgetCurrency: string
      vendorBudgetModified?: boolean
      vendorBudgetReason?: string | null
    }>(
      `/vendors/requirements/${encodeURIComponent(reqKey)}/budget`,
      { vendorBudget, currency },
    ),
  getSummary: (reqKey: string) =>
    api.get<VendorSummary>(`/vendors/requirements/${encodeURIComponent(reqKey)}/summary`),
  previewDispatch: (reqKey: string, vendorIds: number[], overrides?: Record<string, any>) =>
    api.post<{ previews: VendorDispatchPreview[] }>(
      `/vendors/requirements/${encodeURIComponent(reqKey)}/preview`,
      { vendorIds, overrides },
    ),
  sendDispatch: (reqKey: string, vendorIds: number[], overrides?: Record<string, any>) =>
    api.post<{ results: Array<{ vendor_id: number; company_name: string; status: string; error_reason?: string }> }>(
      `/vendors/requirements/${encodeURIComponent(reqKey)}/send`,
      { vendorIds, overrides },
    ),
  retryDispatch: (commLogId: number) =>
    api.post<{ comm_log_id: number; status: string; error_reason?: string }>(
      `/vendors/dispatches/${commLogId}/retry`,
      {},
    ),
  listDispatches: (params: {
    search?: string
    status?: string
    vendorId?: string | number
    fromEmail?: string
    dateFrom?: string
    dateTo?: string
    page?: number
    limit?: number
  }) => {
    const qs = new URLSearchParams()
    if (params.search?.trim()) qs.set('search', params.search.trim())
    if (params.status && params.status !== 'ALL') qs.set('status', params.status)
    if (params.vendorId) qs.set('vendorId', String(params.vendorId))
    if (params.fromEmail) qs.set('fromEmail', params.fromEmail)
    if (params.dateFrom) qs.set('dateFrom', params.dateFrom)
    if (params.dateTo) qs.set('dateTo', params.dateTo)
    if (params.page) qs.set('page', String(params.page))
    if (params.limit) qs.set('limit', String(params.limit))
    const query = qs.toString()
    return api.get<SentMailsResponse>(`/vendors/dispatches${query ? `?${query}` : ''}`)
  },
  syncReplies: () => api.post<Record<string, any>>('/vendors/replies/sync', {}),
  listCandidates: (reqKey: string) =>
    api.get<{ candidates: any[]; unparsed_resumes: any[] }>(
      `/vendors/requirements/${encodeURIComponent(reqKey)}/candidates`,
    ),
  editCandidate: (rcId: number, updates: Record<string, any>) =>
    api.put(`/vendors/candidates/${rcId}`, { updates }),
  confirmCandidate: (rcId: number) =>
    api.post(`/vendors/candidates/${rcId}/confirm`, {}),
  rejectCandidate: (rcId: number, reason: string) =>
    api.post(`/vendors/candidates/${rcId}/reject`, { reason }),
  resolveDuplicate: (rcId: number, decision: 'merge' | 'different') =>
    api.post(`/vendors/candidates/${rcId}/duplicate`, { decision }),
  manualEntry: (resumeId: number, fields: Record<string, any>) =>
    api.post(`/vendors/resumes/${resumeId}/manual-entry`, { fields }),
  resumeDownloadUrl: (attachmentId: number) => `/api/v1/vendors/resumes/${attachmentId}/download`,
}
