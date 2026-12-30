import React, { useState } from 'react'
import { Pencil, Briefcase, Calendar, Eye, User, UserPlus, RotateCcw, Mail, Send } from 'lucide-react'
import { RequirementDetailVm } from './useRequirementDetailOverview'
import { OriginalRequirementModal } from '../../modals/OriginalRequirementModal'
import { BackButton } from '../../ui/BackButton'

export function ReqDetailTop({ vm }: { vm: RequirementDetailVm }) {
  const {
    requirement,
    onBack,
    onOpenAssignModal,
    onEditRequirement,
    onAddCandidate,
    onRevokeRequirement,
    setIsAddCandidateModalOpen,
    isRecruiter,
    isUnassigned,
    canWork,
    isAssignedToMe,
    canVendorDispatch,
    vendorBudgetModified,
    vendorBudgetReason,
    setIsShareVendorModalOpen,
    showToast,
  } = vm
  const [isOriginalOpen, setIsOriginalOpen] = useState(false)
  const isHold = requirement.status === 'Hold' || requirement.status === 'On Hold'
  // A pending revoke request puts the requirement On Hold; revoking must stay possible so it can be completed.
  const revokeBlocked = isHold && !requirement.revokeRequested
  // Recruiters may self-assign when unassigned, or reassign only when already an assignee.
  const showAssignAction =
    Boolean(onOpenAssignModal) && (!isRecruiter || isUnassigned || isAssignedToMe)
  const showRevokeAction =
    Boolean(onRevokeRequirement) && !isUnassigned && (!isRecruiter || isAssignedToMe)
  return (
    <>
      {/* 1. TOP BAR WITH BACK BUTTON AND ACTION BUTTONS */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <BackButton label="Back to Requirements" onClick={onBack} />

        <div className="flex flex-wrap items-center gap-2.5">
          {showAssignAction && (
            <button
              disabled={isHold}
              onClick={isHold ? undefined : onOpenAssignModal}
              title={
                isHold
                  ? 'Requirement is On Hold - assignment disabled'
                  : isRecruiter
                    ? (isUnassigned ? 'Self Assign' : 'Reassign')
                    : (isUnassigned ? 'Assign Recruiter' : 'Reassign')
              }
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 border rounded-xl text-xs font-bold transition-all shadow-2xs ${
                isHold
                  ? 'border-gray-200 text-gray-400 bg-gray-50 cursor-not-allowed opacity-50'
                  : 'border-blue-200 text-blue-700 bg-blue-50 hover:bg-blue-100 cursor-pointer'
              }`}
            >
              <UserPlus className="w-3.5 h-3.5 text-blue-600" />
              <span>
                {isRecruiter
                  ? (isUnassigned ? 'Self Assign' : 'Reassign')
                  : (isUnassigned ? 'Assign Recruiter' : 'Reassign')}
              </span>
            </button>
          )}

          {showRevokeAction && (
            <button
              disabled={revokeBlocked}
              onClick={revokeBlocked ? undefined : onRevokeRequirement}
              title={revokeBlocked ? 'Requirement is On Hold - revoke disabled' : 'Revoke Requirement'}
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 border rounded-xl text-xs font-bold transition-all shadow-2xs ${
                revokeBlocked
                  ? 'border-gray-200 text-gray-400 bg-gray-50 cursor-not-allowed opacity-50'
                  : 'border-rose-200 text-rose-700 bg-rose-50 hover:bg-rose-100 cursor-pointer'
              }`}
            >
              <RotateCcw className="w-3.5 h-3.5 text-rose-600" />
              <span>Revoke Requirement</span>
            </button>
          )}

          {canWork && (
            <button
              disabled={isHold}
              onClick={() => {
                if (isHold) {
                  showToast('Cannot add candidate: Requirement is On Hold')
                  return
                }
                // Prefer parent handler (App SubmitCandidateModal → POST /submissions).
                // Only open the in-page modal when no parent handler is wired.
                if (onAddCandidate) {
                  onAddCandidate()
                  return
                }
                setIsAddCandidateModalOpen(true)
              }}
              title={isHold ? 'Requirement is On Hold - candidate submissions disabled' : 'Add Candidate'}
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 border rounded-xl text-xs font-bold transition-all shadow-2xs ${
                isHold
                  ? 'border-gray-200 text-gray-400 bg-gray-50 cursor-not-allowed opacity-50'
                  : 'border-[#6B3BF6]/30 text-[#6B3BF6] bg-purple-50 hover:bg-purple-100 cursor-pointer'
              }`}
            >
              <UserPlus className="w-3.5 h-3.5 text-[#6B3BF6]" />
              <span>Add Candidate</span>
            </button>
          )}

          <button
            onClick={() => setIsOriginalOpen(true)}
            title="View the original requirement mail"
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 border rounded-xl text-xs font-semibold transition-all shadow-2xs border-gray-200/90 text-gray-700 bg-white hover:bg-gray-50 cursor-pointer"
          >
            <Mail className="w-3.5 h-3.5 text-gray-500" />
            <span>Original Requirement</span>
          </button>

          {canWork && (
            <button
              disabled={isHold}
              onClick={() => {
                if (isHold) {
                  showToast('Cannot edit requirement: Requirement is On Hold')
                  return
                }
                if (onEditRequirement) onEditRequirement()
                else vm.setIsInternalEditing(true)
              }}
              title={isHold ? 'Requirement is On Hold - editing disabled' : 'Edit Requirement'}
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 border rounded-xl text-xs font-semibold transition-all shadow-2xs ${
                isHold
                  ? 'border-gray-200 text-gray-400 bg-gray-50 cursor-not-allowed opacity-50'
                  : 'border-gray-200/90 text-gray-700 bg-white hover:bg-gray-50 cursor-pointer'
              }`}
            >
              <Pencil className="w-3.5 h-3.5 text-gray-500" />
              <span>Edit Requirement</span>
            </button>
          )}

          {canVendorDispatch && (
            <button
              type="button"
              disabled={!vendorBudgetModified}
              onClick={() => {
                if (!vendorBudgetModified) {
                  showToast(vendorBudgetReason)
                  return
                }
                setIsShareVendorModalOpen(true)
              }}
              title={
                vendorBudgetModified
                  ? 'Share this requirement with partner vendors'
                  : vendorBudgetReason
              }
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-bold transition-all shadow-2xs ${
                vendorBudgetModified
                  ? 'bg-teal-700 hover:bg-teal-800 text-white cursor-pointer'
                  : 'bg-slate-200 text-slate-500 cursor-not-allowed'
              }`}
            >
              <Send className="w-3.5 h-3.5" />
              <span>Share to Vendor</span>
            </button>
          )}
        </div>
      </div>

      {/* 2. HEADER BANNER WITH REQUIREMENT ID, PRIORITY, TITLE & SUBTEXT */}
      <div className="bg-white rounded-2xl border border-gray-200/80 p-5 shadow-xs space-y-2">
        {/* Top Badges Line */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex items-center gap-1.5 font-bold text-gray-800">
            <Briefcase className="w-4 h-4 text-gray-400" />
            <span>{requirement.id}</span>
          </div>

          <span
            className={`px-2.5 py-0.5 rounded-full text-[10px] font-extrabold tracking-wider uppercase border ${
              requirement.priority === 'High'
                ? 'bg-red-50 text-red-700 border-red-200'
                : requirement.priority === 'Medium'
                  ? 'bg-amber-50 text-amber-700 border-amber-200'
                  : 'bg-gray-100 text-gray-700 border-gray-300'
            }`}
          >
            {requirement.priority}
          </span>

          <span
            className={`px-2.5 py-0.5 rounded-full text-[10px] font-semibold border ${
              isUnassigned
                ? 'bg-gray-100 text-gray-600 border-gray-300'
                : 'bg-indigo-50 text-indigo-700 border-indigo-200'
            }`}
          >
            {isUnassigned ? 'Unassigned' : (requirement.assignmentStatus || 'Submitted')}
          </span>
        </div>

        {/* Title */}
        <h1 className="text-xl sm:text-2xl font-bold text-gray-900 leading-tight">
          {requirement.title}
        </h1>

        {/* Metadata sub-row */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500 font-medium pt-1">
          <span>{requirement.clientEmail ? requirement.clientEmail.split('@')[0] : 'harish'}</span>
          <span>•</span>
          <span className="flex items-center gap-1">
            <Calendar className="w-3.5 h-3.5 text-blue-500" />
            <span>SLA remaining: <strong>{isUnassigned ? '10 days' : '0 days'}</strong></span>
          </span>
          <span>•</span>
          <span className="flex items-center gap-1.5 bg-purple-50 text-[#6B3BF6] px-2.5 py-0.5 rounded-full border border-purple-200 font-extrabold">
            <User className="w-3.5 h-3.5 text-[#6B3BF6]" />
            <span>Assigned Recruiter: <strong>{requirement.owner || 'Unassigned'}</strong></span>
            {!isRecruiter && !isUnassigned && onOpenAssignModal && (
              <button
                onClick={onOpenAssignModal}
                className="text-blue-600 font-bold hover:underline cursor-pointer ml-1 text-[11px]"
              >
                Reassign
              </button>
            )}
          </span>
        </div>
      </div>

      {/* 3. VIEW ONLY WARNING BANNER */}
      {!canWork && (
        <div className="bg-amber-50/90 border border-amber-200/80 rounded-xl p-3.5 text-xs text-amber-900 flex items-center gap-2.5 shadow-2xs">
          <Eye className="w-4 h-4 text-amber-600 shrink-0" />
          <div>
            <strong className="font-bold mr-1.5">View only</strong>
            <span>
              {isUnassigned
                ? 'This requirement is not assigned. Candidates cannot be added or submitted until it is assigned to you.'
                : 'You are not assigned to this requirement. You can view details and submissions, but cannot add candidates or change work belonging to other recruiters.'}
            </span>
          </div>
        </div>
      )}

      <OriginalRequirementModal
        isOpen={isOriginalOpen}
        onClose={() => setIsOriginalOpen(false)}
        requirementKey={requirement._id || requirement.id}
        requirementLabel={requirement.id}
      />
    </>
  )
}
