import type { RequirementsPageProps } from './preamble'
import { Requirement } from '../../../types'
import { CardFilterType } from '../../ui/RequirementCardsGrid'
import { usersService, workspaceService } from '../../../services/workspace.service'
import { getSessionUser } from '../../../store/session'
import {
  REQ_CREATING_SESSION_KEY,
  clearSessionDraft,
  readSessionDraft,
  writeSessionDraft,
} from '../../../lib/formSessionDraft'
import { useState, useMemo } from 'react'
import React from 'react'
import { SIDEBAR_NAV_EVENT } from '../../../utils/notificationNavigation'

function ymdFromIso(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function readPendingRequirementsScope() {
  if (typeof window === 'undefined') {
    return { from: '', to: '', ids: '', name: '' }
  }
  try {
    const from = sessionStorage.getItem('pending_requirements_from') || ''
    const to = sessionStorage.getItem('pending_requirements_to') || ''
    const ids = sessionStorage.getItem('pending_requirements_assignee_ids') || ''
    const name = sessionStorage.getItem('pending_requirements_assignee_name') || ''
    sessionStorage.removeItem('pending_requirements_from')
    sessionStorage.removeItem('pending_requirements_to')
    sessionStorage.removeItem('pending_requirements_assignee_ids')
    sessionStorage.removeItem('pending_requirements_assignee_name')
    return { from, to, ids, name }
  } catch {
    return { from: '', to: '', ids: '', name: '' }
  }
}

export function useRequirementsPageState(props: RequirementsPageProps) {
  const {
  role = 'superadmin',
  requirements = [],
  submissions = [],
  interviews = [],
  recruiters = [],
  initialStatusFilter = 'All',
  onOpenSubmit,
  onUpdateRequirements,
  onAddRequirement,
  onAddActivityLog,
  onNavigateToDashboard,
}: RequirementsPageProps = props as RequirementsPageProps & Record<string, never>
  // Local requirements state so assignments take immediate visual effect
  const [localRequirements, setLocalRequirements] = useState<Requirement[]>(requirements)

  React.useEffect(() => {
    setLocalRequirements(requirements)
  }, [requirements])

  // Selected requirement for detail overview screen
  const [selectedReqForDetail, setSelectedReqForDetail] = useState<Requirement | null>(null)

  // Create Job Demand state — restore after refresh so user stays on the form
  const [isCreatingDemand, setIsCreatingDemand] = useState(() => {
    const creating = readSessionDraft<boolean>(REQ_CREATING_SESSION_KEY) === true
    if (creating && typeof window !== 'undefined') {
      try {
        window.sessionStorage.removeItem('mrap_req_editing_demand_id_v1')
      } catch {
        // ignore
      }
    }
    return creating
  })

  React.useEffect(() => {
    if (isCreatingDemand) {
      writeSessionDraft(REQ_CREATING_SESSION_KEY, true)
      try {
        window.sessionStorage.removeItem('mrap_req_editing_demand_id_v1')
      } catch {
        // ignore
      }
    } else {
      clearSessionDraft(REQ_CREATING_SESSION_KEY)
    }
  }, [isCreatingDemand])

  // Search and Filter states
  const [globalSearch, setGlobalSearch] = useState('')
  const [statusDropdown, setStatusDropdown] = useState<string>(() => {
    const allowed = new Set(['All', 'Unassigned', 'Assigned', 'Closed'])
    return allowed.has(initialStatusFilter || '') ? (initialStatusFilter as string) : 'All'
  })
  const [clientDropdown, setClientDropdown] = useState<string>('All')
  const [pendingReqScope] = useState(readPendingRequirementsScope)
  const [dateFilter, setDateFilter] = useState<string>(
    pendingReqScope.from || pendingReqScope.to ? 'Custom range' : 'All',
  )
  const [customStartDate, setCustomStartDate] = useState<string>(ymdFromIso(pendingReqScope.from))
  const [customEndDate, setCustomEndDate] = useState<string>(ymdFromIso(pendingReqScope.to))
  const [assigneeScopeIds, setAssigneeScopeIds] = useState(pendingReqScope.ids)
  const [assigneeScopeName, setAssigneeScopeName] = useState(pendingReqScope.name)


  // Selected card filter
  const [activeCardFilter, setActiveCardFilter] = useState<CardFilterType>('ALL')

  // Selected table rows
  const [selectedReqIds, setSelectedReqIds] = useState<Set<string>>(new Set())

  // Table Sorting state (default: Requirement ID descending)
  const [sortField, setSortField] = useState<'reqId' | 'client' | 'role' | 'arrivedTime'>('reqId')
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc')

  const handleSort = (field: 'reqId' | 'client' | 'role' | 'arrivedTime') => {
    if (sortField === field) {
      setSortOrder(prev => (prev === 'desc' ? 'asc' : 'desc'))
    } else {
      setSortField(field)
      setSortOrder('desc')
    }
  }

  // Dynamic unique client list derived from local requirements
  const availableClients = useMemo(() => {
    const clientsSet = new Set<string>()
    localRequirements.forEach(r => {
      const c = (r.client || (r as any).clientName || '').trim()
      if (c) clientsSet.add(c)
    })
    return Array.from(clientsSet).sort()
  }, [localRequirements])

  // Assignment Modal & Toast State
  const [isAssignModalOpen, setIsAssignModalOpen] = useState(false)
  const [toastMessage, setToastMessage] = useState<string | null>(null)

  // Auto Email Extraction sync state
  const [isSyncingMail, setIsSyncingMail] = useState(false)
  const [mailSyncStatus, setMailSyncStatus] = useState<{
    status: string
    message: string
    lastSyncedAt?: string
    totalProcessed?: number
    totalSynced?: number
    totalDeduped?: number
    error?: string | null
  } | null>(null)

  React.useEffect(() => {
    workspaceService
      .getRequirementsSyncStatus()
      .then((res: any) => {
        if (res) setMailSyncStatus(res)
      })
      .catch(() => {})
  }, [])

  const isLeadOrAdmin = ['lead', 'admin', 'superadmin', 'devteam'].includes(String(role || '').toLowerCase())
  // States for "Assign to recruiters" modal matching screenshot
  // For team lead, super admin, or admin: self-assign should NOT be checked by default, only when clicked manually
  const [isAssignMyselfChecked, setIsAssignMyselfChecked] = useState(!isLeadOrAdmin)
  const [selectedRecruiterNames, setSelectedRecruiterNames] = useState<Set<string>>(new Set())
  const [recruiterSearchQuery, setRecruiterSearchQuery] = useState('')

  React.useEffect(() => {
    if (['lead', 'admin', 'superadmin', 'devteam'].includes(String(role || '').toLowerCase())) {
      setIsAssignMyselfChecked(false)
    }
  }, [role])

  // Current logged in user name based on role or session
  const currentUserName = useMemo(() => {
    const session = getSessionUser()
    if (session?.name) return session.name
    if (role === 'superadmin') return 'Super Admin'
    if (role === 'devteam') return 'Dev Team'
    if (role === 'admin') return 'Admin'
    if (role === 'lead') return 'Team Lead'
    if (role === 'recruiter_manager') return 'Recruiter Manager'
    if (role === 'recruiter') return 'Recruiter'
    return 'User'
  }, [role])

  const [dbUsers, setDbUsers] = useState<any[]>([])

  React.useEffect(() => {
    usersService.list().then((data: any) => {
      const list = Array.isArray(data) ? data : data?.items || data?.data || []
      setDbUsers(list)
    }).catch(() => {})
  }, [])

  const recruiterList = useMemo(() => {
    return dbUsers
      .filter(u => u && !u.deletedAt && u.active !== false)
      .filter(u => String(u.role || '').toLowerCase() === 'recruiter')
      .filter(u => u.name && (u.id || u._id))
      .map(u => ({
        id: String(u.id || u._id),
        name: String(u.name),
        email: u.email || '',
      }))
      .sort((a, b) => a.name.localeCompare(b.name))
  }, [dbUsers])

  // Filtered recruiter list based on search input
  const filteredRecruiterList = useMemo(() => {
    if (!recruiterSearchQuery.trim()) return recruiterList
    const q = recruiterSearchQuery.trim().toLowerCase()
    return recruiterList.filter(
      r => r.name.toLowerCase().includes(q) || r.email.toLowerCase().includes(q)
    )
  }, [recruiterList, recruiterSearchQuery])

  // Count total selected recruiters for footer button label
  const totalSelectedRecruitersCount = (isAssignMyselfChecked ? 1 : 0) + selectedRecruiterNames.size

  const toggleRecruiterSelection = (name: string) => {
    const next = new Set(selectedRecruiterNames)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    setSelectedRecruiterNames(next)
  }

  const showToast = (msg: string) => {
    setToastMessage(msg)
    setTimeout(() => {
      setToastMessage(null)
    }, 5000)
  }

  // Open requirement detail when arriving from a notification click
  React.useEffect(() => {
    const tryOpenPendingRequirement = () => {
      let pendingId: string | null = null
      try {
        pendingId = sessionStorage.getItem('pending_open_requirement')
      } catch {
        pendingId = null
      }
      if (!pendingId) return
      const id = String(pendingId)
      const found = localRequirements.find(r => {
        const candidates = [r.id, (r as any)._id, (r as any).reqCode, (r as any).displayId]
        return candidates.some(v => v != null && String(v) === id)
      })
      if (!found) return
      setSelectedReqForDetail(found)
      try {
        sessionStorage.removeItem('pending_open_requirement')
      } catch {
        // ignore
      }
    }

    tryOpenPendingRequirement()
    const onNavigate = () => {
      window.setTimeout(tryOpenPendingRequirement, 0)
    }
    window.addEventListener('notification_navigate', onNavigate as EventListener)
    return () => window.removeEventListener('notification_navigate', onNavigate as EventListener)
  }, [localRequirements])

  // Analytics Assigned KPI: same recruiter + received-date window. Sidebar clears it.
  React.useEffect(() => {
    const apply = () => {
      const scope = readPendingRequirementsScope()
      if (!scope.from && !scope.to && !scope.ids && !scope.name) return
      if (scope.from || scope.to) {
        setDateFilter('Custom range')
        setCustomStartDate(ymdFromIso(scope.from))
        setCustomEndDate(ymdFromIso(scope.to))
      }
      setAssigneeScopeIds(scope.ids)
      setAssigneeScopeName(scope.name)
      setStatusDropdown('Assigned')
      setActiveCardFilter('ASSIGNED')
    }
    const clearScope = () => {
      setAssigneeScopeIds('')
      setAssigneeScopeName('')
    }
    apply()
    window.addEventListener('notification_navigate', apply as EventListener)
    window.addEventListener(SIDEBAR_NAV_EVENT, clearScope as EventListener)
    return () => {
      window.removeEventListener('notification_navigate', apply as EventListener)
      window.removeEventListener(SIDEBAR_NAV_EVENT, clearScope as EventListener)
    }
  }, [])

  // Single Self Assign handler
  return {
    role,
    requirements,
    submissions,
    interviews,
    recruiters,
    onOpenSubmit,
    onUpdateRequirements,
    onAddRequirement,
    onAddActivityLog,
    onNavigateToDashboard,
    localRequirements,
    setLocalRequirements,
    selectedReqForDetail,
    setSelectedReqForDetail,
    isCreatingDemand,
    setIsCreatingDemand,
    globalSearch,
    setGlobalSearch,
    statusDropdown,
    setStatusDropdown,
    clientDropdown,
    setClientDropdown,
    dateFilter,
    setDateFilter,
    customStartDate,
    setCustomStartDate,
    customEndDate,
    setCustomEndDate,
    assigneeScopeIds,
    assigneeScopeName,
    setAssigneeScopeIds,
    setAssigneeScopeName,
    activeCardFilter,
    setActiveCardFilter,
    selectedReqIds,
    setSelectedReqIds,
    isAssignModalOpen,
    setIsAssignModalOpen,
    toastMessage,
    setToastMessage,
    isAssignMyselfChecked,
    setIsAssignMyselfChecked,
    selectedRecruiterNames,
    setSelectedRecruiterNames,
    recruiterSearchQuery,
    setRecruiterSearchQuery,
    availableClients,
    currentUserName,
    recruiterList,
    filteredRecruiterList,
    totalSelectedRecruitersCount,
    toggleRecruiterSelection,
    showToast,
    isSyncingMail,
    setIsSyncingMail,
    mailSyncStatus,
    setMailSyncStatus,
    sortField,
    setSortField,
    sortOrder,
    setSortOrder,
    handleSort,
  }
}
export type RequirementsVmState = ReturnType<typeof useRequirementsPageState>
