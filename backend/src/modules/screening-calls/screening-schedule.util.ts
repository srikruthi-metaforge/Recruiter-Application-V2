export interface ScheduleCheckInput {
  enabled: boolean;
  fromDate: string | null;
  toDate: string | null;
  fromTime: string;
  toTime: string;
  timezone: string;
  workingDays: string[];
  excludedDates: string[];
}

export interface LocalDateParts {
  dateKey: string; // YYYY-MM-DD
  timeKey: string; // HH:mm
  weekdayKey: string; // mon..sun
}

const WEEKDAY_MAP: Record<string, string> = {
  mon: 'mon',
  tue: 'tue',
  wed: 'wed',
  thu: 'thu',
  fri: 'fri',
  sat: 'sat',
  sun: 'sun',
};

export function getLocalDateParts(now: Date, timezone: string): LocalDateParts {
  const safeTz = timezone || 'Asia/Kolkata';
  try {
    const fmt = new Intl.DateTimeFormat('en-US', {
      timeZone: safeTz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
      weekday: 'short',
    });
    const parts = fmt.formatToParts(now);
    const get = (t: string) => parts.find((p) => p.type === t)?.value || '';
    const year = get('year');
    const month = get('month');
    const day = get('day');
    let hour = get('hour');
    if (hour === '24') hour = '00';
    const minute = get('minute');
    const wdRaw = get('weekday').slice(0, 3).toLowerCase();
    return {
      dateKey: `${year}-${month}-${day}`,
      timeKey: `${hour}:${minute}`,
      weekdayKey: WEEKDAY_MAP[wdRaw] || 'mon',
    };
  } catch {
    return getLocalDateParts(now, 'UTC');
  }
}

export function evaluateScheduleWindow(
  settings: ScheduleCheckInput,
  now: Date = new Date(),
): { allowed: boolean; reason: string; local: LocalDateParts } {
  const local = getLocalDateParts(now, settings.timezone || 'Asia/Kolkata');

  if (!settings.enabled) {
    return { allowed: false, reason: 'Outbound calling is disabled in Bonvoice Settings.', local };
  }
  if (settings.fromDate && local.dateKey < settings.fromDate) {
    return {
      allowed: false,
      reason: `Schedule starts on ${settings.fromDate} (today is ${local.dateKey}).`,
      local,
    };
  }
  if (settings.toDate && local.dateKey > settings.toDate) {
    return {
      allowed: false,
      reason: `Schedule ended on ${settings.toDate} (today is ${local.dateKey}).`,
      local,
    };
  }
  const days = (settings.workingDays || []).map((d) => String(d).toLowerCase());
  if (!days.includes(local.weekdayKey)) {
    return {
      allowed: false,
      reason: `Today (${local.weekdayKey.toUpperCase()}) is not a configured working day.`,
      local,
    };
  }
  if ((settings.excludedDates || []).includes(local.dateKey)) {
    return {
      allowed: false,
      reason: `Today (${local.dateKey}) is marked as an excluded date/holiday.`,
      local,
    };
  }
  const fromTime = settings.fromTime || '10:00';
  const toTime = settings.toTime || '19:00';
  if (local.timeKey < fromTime || local.timeKey >= toTime) {
    return {
      allowed: false,
      reason: `Current time ${local.timeKey} is outside ${fromTime}–${toTime} (${settings.timezone}).`,
      local,
    };
  }
  return { allowed: true, reason: 'Inside active calling window.', local };
}

export function renderScriptPlaceholders(
  template: string,
  vars: { candidateName: string; roleTitle?: string | null; companyName?: string },
): string {
  return (template || '')
    .replace(/\{candidateName\}/g, vars.candidateName || 'there')
    .replace(/\{roleTitle\}/g, vars.roleTitle || 'open role')
    .replace(/\{companyName\}/g, vars.companyName || 'Metaforge');
}
