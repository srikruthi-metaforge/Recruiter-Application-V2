import { Role } from '../types'
import { NavSection } from './navigation.types'

export const ROLE_NAV: Record<Role, NavSection[]> = {
  superadmin: [
    {
      title: 'Overview',
      items: [
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidates' },
      ],
    },
    {
      title: 'Organization',
      items: [
        { key: 'Users', label: 'User Management' },
      ],
    },
    {
      title: 'Operations',
      items: [
        { key: 'Clients', label: 'Clients' },
        { key: 'Sent Mails', label: 'Sent Mails' },
      ],
    },
    {
      title: 'Intelligence & System',
      items: [
        { key: 'Reports', label: 'Reports' },
        // Company Analytics page is hidden for now. Restore with:
        // { key: 'Analytics', label: 'Analytics' },
        { key: 'Audit Logs', label: 'Audit Logs' },
        { key: 'Screening Calls', label: 'Screening Calls' },
        { key: 'Bonvoice Settings', label: 'Bonvoice Settings' },
      ],
    },
  ],
  admin: [
    {
      title: 'Overview',
      items: [
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidates' },
      ],
    },
    {
      title: 'Organization',
      items: [
        { key: 'Users', label: 'User Management' },
      ],
    },
    {
      title: 'Operations',
      items: [
        { key: 'Clients', label: 'Clients' },
      ],
    },
    {
      title: 'Tools & System',
      items: [
        { key: 'Reports', label: 'Reports' },
        { key: 'Audit Logs', label: 'Audit Logs' },
      ],
    },
  ],
  lead: [
    {
      title: 'Overview',
      items: [
        { key: 'Dashboard', label: 'My Workspace' },
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidates' },
        { key: 'Reports', label: 'Reports' },
      ],
    },
  ],
  recruiter_manager: [
    {
      title: 'Overview',
      items: [
        { key: 'Dashboard', label: 'My Workspace' },
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidates' },
        { key: 'Sent Mails', label: 'Sent Mails' },
        { key: 'Screening Calls', label: 'Screening Calls' },
        { key: 'Reports', label: 'Reports' },
      ],
    },
  ],
  recruiter: [
    {
      title: 'Main',
      items: [
        { key: 'Dashboard', label: 'My Workspace' },
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidate' },
        { key: 'Reports', label: 'Reports' },
      ],
    },
  ],
  devteam: [
    {
      title: 'Overview',
      items: [
        { key: 'Requirements', label: 'Requirements' },
        { key: 'Candidates', label: 'Add Candidates' },
      ],
    },
    {
      title: 'Organization',
      items: [
        { key: 'Users', label: 'User Management' },
      ],
    },

    {
      title: 'Operations',
      items: [
        { key: 'Clients', label: 'Clients' },
      ],
    },
    {
      title: 'Intelligence',
      items: [
        { key: 'Reports', label: 'Reports' },
      ],
    },
    {
      title: 'System',
      items: [
        { key: 'Audit Logs', label: 'Audit Logs' },
      ],
    },
  ],
  client: [
    {
      title: 'Overview',
      items: [
        { key: 'Requirements', label: 'My Requirements' },
        { key: 'Reports', label: 'Reports' },
      ],
    },
  ],
}
