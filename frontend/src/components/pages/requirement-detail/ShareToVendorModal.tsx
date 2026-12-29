import React, { useEffect, useRef, useState } from 'react'
import { Building2, Plus, X } from 'lucide-react'
import {
  vendorsService,
  VendorDispatchPreview,
  VendorRecord,
} from '../../../services/vendors.service'
import { apiErrorMessage } from '../../../services/candidatePayload'
import { getSessionUser } from '../../../store/session'

interface ShareToVendorModalProps {
  isOpen: boolean
  onClose: () => void
  reqKey: string
  reqTitle: string
  onDispatched: () => void
  showToast: (msg: string) => void
}

interface EditablePreview extends VendorDispatchPreview {
  toText: string
  ccText: string
  bccText: string
  subjectText: string
  htmlText: string
}

const EMPTY_FORM = {
  company_name: '',
  primary_email: '',
  location: '',
  contact_name: '',
  phone: '',
  cc_emails: '',
}

export function ShareToVendorModal({
  isOpen,
  onClose,
  reqKey,
  reqTitle,
  onDispatched,
  showToast,
}: ShareToVendorModalProps) {
  const [modalTab, setModalTab] = useState<'vendors' | 'add'>('vendors')
  const [vendors, setVendors] = useState<VendorRecord[]>([])
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [newVendor, setNewVendor] = useState(EMPTY_FORM)
  const [savingVendor, setSavingVendor] = useState(false)

  const [detailVendor, setDetailVendor] = useState<VendorRecord | null>(null)
  const [editingVendor, setEditingVendor] = useState(false)
  const [editForm, setEditForm] = useState(EMPTY_FORM)

  const [previews, setPreviews] = useState<EditablePreview[]>([])
  const [previewVersion, setPreviewVersion] = useState(0)
  const [loadingPreview, setLoadingPreview] = useState(false)
  const [sending, setSending] = useState(false)

  const senderEmail = getSessionUser()?.email || ''
  const [composerTo, setComposerTo] = useState('')
  const [composerCc, setComposerCc] = useState('')
  const [composerBcc, setComposerBcc] = useState('')

  const loadVendors = async () => {
    setLoading(true)
    setError(null)
    try {
      const list = await vendorsService.list()
      setVendors(Array.isArray(list) ? list : [])
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to load vendors')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (!isOpen) return
    setModalTab('vendors')
    setError(null)
    setPreviews([])
    setDetailVendor(null)
    setEditingVendor(false)
    setComposerTo('')
    setComposerCc('')
    setComposerBcc('')
    void loadVendors()
  }, [isOpen, reqKey])

  useEffect(() => {
    const selected = vendors.filter((v) => selectedIds.has(v.id))
    const toEmails = Array.from(
      new Set(selected.map((v) => (v.primary_email || '').trim()).filter(Boolean)),
    )
    const ccEmails = Array.from(
      new Set(
        selected
          .flatMap((v) => String(v.cc_emails || '').split(','))
          .map((e) => e.trim())
          .filter(Boolean),
      ),
    )
    setComposerTo(toEmails.join(', '))
    setComposerCc(ccEmails.join(', '))
  }, [vendors, selectedIds])

  if (!isOpen) return null

  const toggleVendor = (id: number) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  const handleSaveNewVendor = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newVendor.company_name.trim() || !newVendor.primary_email.trim()) {
      setError('Company name and primary email are required.')
      return
    }
    setSavingVendor(true)
    setError(null)
    try {
      const created = await vendorsService.create(newVendor)
      setNewVendor(EMPTY_FORM)
      await loadVendors()
      setSelectedIds((prev) => new Set(prev).add(created.id))
      setModalTab('vendors')
      showToast(`Vendor "${created.company_name}" saved.`)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to save vendor')
    } finally {
      setSavingVendor(false)
    }
  }

  const handleOpenDetails = (v: VendorRecord) => {
    setDetailVendor(v)
    setEditingVendor(false)
    setEditForm({
      company_name: v.company_name || '',
      primary_email: v.primary_email || '',
      location: v.location || '',
      contact_name: v.contact_name || '',
      phone: v.phone || '',
      cc_emails: v.cc_emails || '',
    })
  }

  const handleSaveEditVendor = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!detailVendor) return
    setSavingVendor(true)
    setError(null)
    try {
      const updated = await vendorsService.update(detailVendor.id, editForm)
      setDetailVendor(updated)
      setEditingVendor(false)
      await loadVendors()
      showToast(`Vendor "${updated.company_name}" updated.`)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to update vendor')
    } finally {
      setSavingVendor(false)
    }
  }

  const handlePreviewEmail = async () => {
    const ids = Array.from(selectedIds)
    if (!ids.length) {
      setError('Select at least one active vendor.')
      return
    }
    setLoadingPreview(true)
    setError(null)
    try {
      const overrides: Record<string, any> = {}
      if (ids.length === 1) {
        overrides[String(ids[0])] = {
          to: composerTo,
          cc: composerCc,
          bcc: composerBcc,
        }
      } else if (composerBcc.trim()) {
        for (const id of ids) {
          overrides[String(id)] = { bcc: composerBcc }
        }
      }
      const res = await vendorsService.previewDispatch(reqKey, ids, overrides)
      const mapped: EditablePreview[] = (res?.previews || []).map((p) => ({
        ...p,
        toText: (p.to || []).join(', '),
        ccText: (p.cc || []).join(', '),
        bccText: (p.bcc || []).join(', '),
        subjectText: p.subject || '',
        htmlText: p.html || '',
      }))
      setPreviews(mapped)
      setPreviewVersion((v) => v + 1)
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to generate email preview')
    } finally {
      setLoadingPreview(false)
    }
  }

  const updatePreviewField = (vendorId: number, field: keyof EditablePreview, value: string) => {
    setPreviews((prev) =>
      prev.map((p) => (p.vendor_id === vendorId ? { ...p, [field]: value } : p)),
    )
  }

  const handleConfirmSend = async () => {
    const ids = previews.map((p) => p.vendor_id)
    if (!ids.length) return
    setSending(true)
    setError(null)
    try {
      const overrides: Record<string, any> = {}
      for (const p of previews) {
        overrides[String(p.vendor_id)] = {
          to: p.toText,
          cc: p.ccText,
          bcc: p.bccText,
          subject: p.subjectText,
          html: p.htmlText,
        }
      }
      const res = await vendorsService.sendDispatch(reqKey, ids, overrides)
      const results = res?.results || []
      const sent = results.filter((r) => r.status === 'SENT').length
      const failed = results.filter((r) => r.status === 'FAILED').length
      showToast(
        failed > 0
          ? `Sent to ${sent} vendor(s); ${failed} failed. Check Sent to vendors tab.`
          : `Sent requirement to ${sent} vendor(s)!`,
      )
      onDispatched()
      onClose()
    } catch (err) {
      setError(apiErrorMessage(err) || 'Failed to send vendor email')
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/45 backdrop-blur-xs p-4">
      <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[780px] max-h-[90vh] flex flex-col overflow-hidden border border-slate-100 font-sans">
        {/* Header */}
        <div className="flex items-start justify-between px-6 py-4 border-b border-slate-100">
          <div>
            <div className="text-[11px] font-extrabold uppercase tracking-wider text-[#6B3BF6]">
              VENDOR SOURCING
            </div>
            <h3 className="text-lg font-bold text-slate-900 mt-0.5">
              Share to Vendor — {reqTitle}
            </h3>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-lg border border-slate-200 text-slate-500 hover:bg-slate-50 hover:text-slate-800 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Scrollable body */}
        <div className="p-6 overflow-y-auto space-y-4">
          {/* Toggle Tabs: Vendors | + Add Vendor */}
          <div className="grid grid-cols-2 gap-3">
            <button
              type="button"
              onClick={() => setModalTab('vendors')}
              className={`flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-sm font-bold border transition-all cursor-pointer ${
                modalTab === 'vendors'
                  ? 'border-[#6B3BF6] bg-purple-50 text-[#6B3BF6]'
                  : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
              }`}
            >
              <Building2 className="w-4 h-4" />
              <span>Vendors</span>
            </button>
            <button
              type="button"
              onClick={() => setModalTab('add')}
              className={`flex items-center justify-center gap-2 py-2.5 px-4 rounded-xl text-sm font-bold border transition-all cursor-pointer ${
                modalTab === 'add'
                  ? 'border-[#6B3BF6] bg-purple-50 text-[#6B3BF6]'
                  : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-50'
              }`}
            >
              <Plus className="w-4 h-4" />
              <span>Add Vendor</span>
            </button>
          </div>

          {error && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs font-medium text-rose-800">
              {error}
            </div>
          )}

          {/* + Add Vendor Tab */}
          {modalTab === 'add' && (
            <form
              onSubmit={handleSaveNewVendor}
              className="border border-slate-200 rounded-2xl p-4 space-y-4 bg-white"
            >
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                ADD NEW VENDOR
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3.5 text-xs">
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    COMPANY NAME *
                  </label>
                  <input
                    type="text"
                    required
                    placeholder="e.g. Acme Staffing"
                    value={newVendor.company_name}
                    onChange={(e) => setNewVendor((p) => ({ ...p, company_name: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    PRIMARY EMAIL *
                  </label>
                  <input
                    type="email"
                    required
                    placeholder="vendor@company.com"
                    value={newVendor.primary_email}
                    onChange={(e) => setNewVendor((p) => ({ ...p, primary_email: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    LOCATION
                  </label>
                  <input
                    type="text"
                    placeholder="e.g. Bengaluru"
                    value={newVendor.location}
                    onChange={(e) => setNewVendor((p) => ({ ...p, location: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    CONTACT NAME
                  </label>
                  <input
                    type="text"
                    placeholder="Recruiter / POC"
                    value={newVendor.contact_name}
                    onChange={(e) => setNewVendor((p) => ({ ...p, contact_name: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    PHONE
                  </label>
                  <input
                    type="text"
                    placeholder="+91 ..."
                    value={newVendor.phone}
                    onChange={(e) => setNewVendor((p) => ({ ...p, phone: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                    CC EMAILS (OPTIONAL)
                  </label>
                  <input
                    type="text"
                    placeholder="cc1@company.com"
                    value={newVendor.cc_emails}
                    onChange={(e) => setNewVendor((p) => ({ ...p, cc_emails: e.target.value }))}
                    className="w-full h-10 px-3 rounded-xl border border-slate-200 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
              </div>
              <div className="flex items-center gap-2 pt-1">
                <button
                  type="submit"
                  disabled={savingVendor}
                  className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                >
                  {savingVendor ? 'Saving...' : 'Save Vendor'}
                </button>
                <button
                  type="button"
                  onClick={() => setModalTab('vendors')}
                  className="px-4 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold cursor-pointer"
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          {/* Vendors Tab */}
          {modalTab === 'vendors' && (
            <div className="space-y-2.5">
              {loading ? (
                <div className="text-xs text-slate-500 py-4 text-center">Loading vendors...</div>
              ) : vendors.length === 0 ? (
                <div className="text-xs text-slate-500 py-4 text-center border border-dashed border-slate-200 rounded-xl">
                  No vendors yet. Click <strong>+ Add Vendor</strong> to add one.
                </div>
              ) : (
                vendors.map((v) => {
                  const checked = selectedIds.has(v.id)
                  return (
                    <div
                      key={v.id}
                      className="flex items-center justify-between gap-3 px-4 py-3 border border-slate-200 rounded-xl hover:border-slate-300 bg-white"
                    >
                      <label className="flex items-center gap-3 cursor-pointer flex-1 min-w-0">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleVendor(v.id)}
                          className="w-4 h-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500 shrink-0"
                        />
                        <div className="min-w-0">
                          <div className="text-sm font-bold text-slate-900 truncate">
                            {v.company_name}
                          </div>
                          <div className="text-xs text-slate-500 truncate">
                            {[v.location, v.primary_email].filter(Boolean).join(' • ')}
                          </div>
                        </div>
                      </label>
                      <button
                        type="button"
                        onClick={() => handleOpenDetails(v)}
                        className="px-3 py-1.5 rounded-lg border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 text-xs font-semibold shrink-0 cursor-pointer"
                      >
                        View Details
                      </button>
                    </div>
                  )
                })
              )}
            </div>
          )}

          {/* Always-visible FROM / TO / CC / BCC fields */}
          <div className="border border-slate-200 rounded-2xl p-4 bg-slate-50/40 grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div>
              <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                FROM
              </label>
              <input
                type="text"
                readOnly
                value={senderEmail || '—'}
                className="w-full h-9 px-3 rounded-lg border border-slate-200 bg-slate-100 text-slate-700"
              />
            </div>
            <div>
              <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                TO
              </label>
              <input
                type="text"
                value={composerTo}
                onChange={(e) => setComposerTo(e.target.value)}
                placeholder="Select a vendor or enter email(s)"
                className="w-full h-9 px-3 rounded-lg border border-slate-200 bg-white text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
              />
            </div>
            <div>
              <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                CC
              </label>
              <input
                type="text"
                value={composerCc}
                onChange={(e) => setComposerCc(e.target.value)}
                placeholder="cc1@company.com, cc2@company.com"
                className="w-full h-9 px-3 rounded-lg border border-slate-200 bg-white text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
              />
            </div>
            <div>
              <label className="block font-bold text-slate-500 uppercase text-[10px] mb-1">
                BCC
              </label>
              <input
                type="text"
                value={composerBcc}
                onChange={(e) => setComposerBcc(e.target.value)}
                placeholder="bcc@company.com (optional)"
                className="w-full h-9 px-3 rounded-lg border border-slate-200 bg-white text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
              />
            </div>
          </div>

          {/* Preview Email Button */}
          <div>
            <button
              type="button"
              disabled={loadingPreview || selectedIds.size === 0}
              onClick={handlePreviewEmail}
              className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-sm font-bold shadow-xs cursor-pointer"
            >
              {loadingPreview ? 'Generating Preview...' : 'Preview Email'}
            </button>
          </div>

          {/* Per-vendor Editable Email Preview Cards */}
          {previews.map((p) => (
            <div
              key={p.vendor_id}
              className="border border-slate-200 rounded-2xl p-4 space-y-3 bg-white"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="text-sm font-extrabold text-slate-900">{p.company_name}</div>
                <span className="px-3 py-1 rounded-full bg-blue-50 text-blue-700 text-[11px] font-bold border border-blue-200">
                  {p.budget_display}
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
                <div>
                  <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                    FROM
                  </label>
                  <input
                    type="text"
                    readOnly
                    value={p.from}
                    className="w-full h-9 px-3 rounded-lg border border-slate-200 bg-slate-50 text-slate-700"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                    SUBJECT
                  </label>
                  <input
                    type="text"
                    value={p.subjectText}
                    onChange={(e) => updatePreviewField(p.vendor_id, 'subjectText', e.target.value)}
                    className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                    TO
                  </label>
                  <input
                    type="text"
                    value={p.toText}
                    onChange={(e) => updatePreviewField(p.vendor_id, 'toText', e.target.value)}
                    className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div>
                  <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                    CC
                  </label>
                  <input
                    type="text"
                    value={p.ccText}
                    onChange={(e) => updatePreviewField(p.vendor_id, 'ccText', e.target.value)}
                    placeholder="cc1@company.com, cc2@company.com"
                    className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                    BCC
                  </label>
                  <input
                    type="text"
                    value={p.bccText}
                    onChange={(e) => updatePreviewField(p.vendor_id, 'bccText', e.target.value)}
                    placeholder="bcc@company.com (optional, comma-separated)"
                    className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
                  />
                </div>
              </div>

              <div>
                <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">
                  EMAIL BODY (EDITABLE)
                </label>
                <EditableHtmlBody
                  key={`${p.vendor_id}-${previewVersion}`}
                  html={p.htmlText}
                  onChange={(nextHtml) => updatePreviewField(p.vendor_id, 'htmlText', nextHtml)}
                />
              </div>
            </div>
          ))}

          {previews.length > 0 && (
            <div>
              <button
                type="button"
                disabled={sending}
                onClick={handleConfirmSend}
                className="px-5 py-2.5 rounded-xl bg-teal-700 hover:bg-teal-800 disabled:opacity-50 text-white text-sm font-bold shadow-xs cursor-pointer"
              >
                {sending ? 'Sending...' : 'Confirm Send'}
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Vendor Details Sub-Modal */}
      {detailVendor && (
        <div className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-900/50 p-4">
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-[520px] p-6 space-y-4 border border-slate-100">
            <div className="flex items-start justify-between">
              <div>
                <div className="text-[10px] font-extrabold uppercase tracking-wider text-[#6B3BF6]">
                  VENDOR DETAILS
                </div>
                <h4 className="text-lg font-bold text-slate-900">{detailVendor.company_name}</h4>
              </div>
              <button
                type="button"
                onClick={() => setDetailVendor(null)}
                className="p-1.5 rounded-lg border border-slate-200 text-slate-500 hover:bg-slate-50 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {editingVendor ? (
              <form onSubmit={handleSaveEditVendor} className="grid grid-cols-2 gap-3 text-xs">
                <Field label="COMPANY NAME" value={editForm.company_name} onChange={(v) => setEditForm((p) => ({ ...p, company_name: v }))} />
                <Field label="LOCATION" value={editForm.location} onChange={(v) => setEditForm((p) => ({ ...p, location: v }))} />
                <Field label="PRIMARY EMAIL" value={editForm.primary_email} onChange={(v) => setEditForm((p) => ({ ...p, primary_email: v }))} />
                <Field label="CONTACT NAME" value={editForm.contact_name} onChange={(v) => setEditForm((p) => ({ ...p, contact_name: v }))} />
                <Field label="PHONE" value={editForm.phone} onChange={(v) => setEditForm((p) => ({ ...p, phone: v }))} />
                <Field label="CC EMAILS" value={editForm.cc_emails} onChange={(v) => setEditForm((p) => ({ ...p, cc_emails: v }))} />
                <div className="col-span-2 flex gap-2 pt-2">
                  <button
                    type="submit"
                    disabled={savingVendor}
                    className="px-4 py-2 rounded-xl bg-teal-700 hover:bg-teal-800 text-white font-bold cursor-pointer"
                  >
                    {savingVendor ? 'Saving...' : 'Save Changes'}
                  </button>
                  <button
                    type="button"
                    onClick={() => setEditingVendor(false)}
                    className="px-4 py-2 rounded-xl border border-slate-200 text-slate-700 font-semibold cursor-pointer"
                  >
                    Cancel
                  </button>
                </div>
              </form>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-3 text-xs">
                  <ReadOnlyBox label="COMPANY NAME" value={detailVendor.company_name} />
                  <ReadOnlyBox label="LOCATION" value={detailVendor.location || '—'} />
                  <ReadOnlyBox label="PRIMARY EMAIL" value={detailVendor.primary_email} />
                  <ReadOnlyBox label="CONTACT NAME" value={detailVendor.contact_name || '—'} />
                  <ReadOnlyBox label="PHONE" value={detailVendor.phone || '—'} />
                  <ReadOnlyBox label="CC EMAILS" value={detailVendor.cc_emails || '—'} />
                </div>
                <button
                  type="button"
                  onClick={() => setEditingVendor(true)}
                  className="px-4 py-2 rounded-xl border border-[#6B3BF6]/40 text-[#6B3BF6] bg-purple-50 hover:bg-purple-100 text-xs font-bold cursor-pointer"
                >
                  Edit Vendor
                </button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function EditableHtmlBody({ html, onChange }: { html: string; onChange: (v: string) => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const initialized = useRef(false)

  useEffect(() => {
    if (ref.current && !initialized.current) {
      ref.current.innerHTML = html
      initialized.current = true
    }
  }, [html])

  return (
    <div
      ref={ref}
      contentEditable
      suppressContentEditableWarning
      onInput={(e) => onChange((e.currentTarget as HTMLDivElement).innerHTML)}
      className="min-h-[200px] max-h-[300px] overflow-y-auto p-3.5 rounded-xl border border-slate-200 text-sm focus:outline-none focus:border-[#6B3BF6] bg-white"
    />
  )
}

function ReadOnlyBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="border border-slate-200 rounded-xl p-3 bg-slate-50/40">
      <div className="text-[10px] font-bold uppercase tracking-wider text-slate-400">{label}</div>
      <div className="font-bold text-slate-900 mt-1 break-words">{value}</div>
    </div>
  )
}

function Field({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (v: string) => void
}) {
  return (
    <div>
      <label className="block font-bold text-slate-400 uppercase text-[10px] mb-1">{label}</label>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="w-full h-9 px-3 rounded-lg border border-slate-200 text-slate-800 focus:outline-none focus:border-[#6B3BF6]"
      />
    </div>
  )
}
