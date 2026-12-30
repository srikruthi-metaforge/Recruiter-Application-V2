import { Injectable, Logger, OnModuleDestroy, OnModuleInit } from '@nestjs/common';
import { RedisService } from '../redis/redis.service';

const OUTLOOK_SYNC_LOCK = 'outlook-resume-sync';

function parseDailyTime(raw: string): { hour: number; minute: number } {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(raw || '').trim());
  if (!m) return { hour: 22, minute: 0 };
  const hour = Math.max(0, Math.min(23, parseInt(m[1], 10)));
  const minute = Math.max(0, Math.min(59, parseInt(m[2], 10)));
  return { hour, minute };
}

/**
 * Computes the next UTC Date corresponding to `hour:minute` in `timeZone`.
 * Works reliably regardless of the host OS timezone.
 */
function getNextDailyRun(hour: number, minute: number, timeZone: string): Date {
  const now = new Date();
  const fmt = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });

  const parts = Object.fromEntries(fmt.formatToParts(now).map((p) => [p.type, p.value]));
  const curH = Number(parts.hour === '24' ? 0 : parts.hour);
  const curM = Number(parts.minute);
  const curS = Number(parts.second);

  const curSecondsOfDay = curH * 3600 + curM * 60 + curS;
  const targetSecondsOfDay = hour * 3600 + minute * 60;
  let diffSeconds = targetSecondsOfDay - curSecondsOfDay;
  if (diffSeconds <= 0) {
    diffSeconds += 24 * 3600;
  }
  return new Date(now.getTime() + diffSeconds * 1000);
}

@Injectable()
export class OutlookResumeSchedulerService implements OnModuleInit, OnModuleDestroy {
  private readonly logger = new Logger(OutlookResumeSchedulerService.name);
  private dailyTimer: NodeJS.Timeout | null = null;
  private isRunning = false;
  private lastRunAt: Date | null = null;
  private nextRunAt: Date | null = null;
  private lastResult: any = null;
  private dailyTime = '22:00';
  private timeZone = 'Asia/Kolkata';
  private lookbackHours = 25;

  constructor(private readonly redis: RedisService) {}

  private getPythonApiUrl(): string {
    return String(process.env.PYTHON_API_URL || process.env.RESUME_PARSER_API_URL || '')
      .trim()
      .replace(/\/$/, '');
  }

  private getPythonApiHeaders(): Record<string, string> {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    const apiKey = String(
      process.env.PYTHON_API_KEY || process.env.RESUME_PARSER_API_KEY || '',
    ).trim();
    if (apiKey) headers['X-API-Key'] = apiKey;
    return headers;
  }

  onModuleInit() {
    const enabled = process.env.OUTLOOK_RESUME_SCHEDULE_ENABLED !== 'false';
    const baseUrl = this.getPythonApiUrl();
    this.dailyTime = String(process.env.OUTLOOK_RESUME_DAILY_TIME || '22:00').trim();
    this.timeZone = String(process.env.OUTLOOK_RESUME_TIMEZONE || 'Asia/Kolkata').trim();
    this.lookbackHours = Math.max(
      1,
      parseInt(process.env.OUTLOOK_RESUME_LOOKBACK_HOURS || '25', 10) || 25,
    );

    if (!enabled) {
      this.logger.log(
        'Outlook Resume Scheduler disabled via OUTLOOK_RESUME_SCHEDULE_ENABLED=false',
      );
      return;
    }

    if (!baseUrl) {
      this.logger.warn(
        'Outlook Resume Scheduler idle: PYTHON_API_URL / RESUME_PARSER_API_URL is not configured.',
      );
      return;
    }

    this.scheduleNextDailyRun();
  }

  private scheduleNextDailyRun() {
    if (this.dailyTimer) {
      clearTimeout(this.dailyTimer);
      this.dailyTimer = null;
    }
    const { hour, minute } = parseDailyTime(this.dailyTime);
    const next = getNextDailyRun(hour, minute, this.timeZone);
    this.nextRunAt = next;
    const delayMs = Math.max(1000, next.getTime() - Date.now());

    this.logger.log(
      `Outlook Resume Scheduler armed for daily ${this.dailyTime} ${this.timeZone} ` +
        `(lookback=${this.lookbackHours}h). Next run: ${next.toISOString()}`,
    );

    this.dailyTimer = setTimeout(() => {
      this.triggerSyncAll('daily')
        .catch((err) => {
          this.logger.error(`Daily Outlook resume sync error: ${err.message}`);
        })
        .finally(() => {
          this.scheduleNextDailyRun();
        });
    }, delayMs);
  }

  onModuleDestroy() {
    if (this.dailyTimer) {
      clearTimeout(this.dailyTimer);
      this.dailyTimer = null;
    }
    this.logger.log('Outlook Resume Scheduler stopped.');
  }

  getStatus() {
    return {
      dailyTime: this.dailyTime,
      timeZone: this.timeZone,
      lookbackHours: this.lookbackHours,
      running: this.isRunning,
      lastRunAt: this.lastRunAt,
      nextRunAt: this.nextRunAt,
      lastResult: this.lastResult,
    };
  }

  async triggerSyncAll(mode: 'daily' | 'backfill' = 'daily', fromDate?: string): Promise<any> {
    const baseUrl = this.getPythonApiUrl();
    if (!baseUrl) {
      return { skipped: true, reason: 'PYTHON_API_URL is not configured' };
    }
    if (this.isRunning) {
      this.logger.warn('Skipping Outlook resume sync: previous trigger still in progress.');
      return { skipped: true, reason: 'Already running' };
    }

    const locked = await this.redis.tryLock(OUTLOOK_SYNC_LOCK, 300).catch(() => false);
    if (this.redis.status === 'connected' && !locked) {
      this.logger.warn('Skipping Outlook resume sync: another worker holds the lock.');
      return { skipped: true, reason: 'Locked by another worker' };
    }

    this.isRunning = true;
    try {
      const params = new URLSearchParams({ mode });
      if (mode === 'daily') params.set('lookback_hours', String(this.lookbackHours));
      if (fromDate) params.set('from', fromDate);

      const res = await fetch(`${baseUrl}/v1/outlook/sync-all?${params.toString()}`, {
        method: 'POST',
        headers: this.getPythonApiHeaders(),
      });
      const payload: any = await res.json().catch(() => null);
      this.lastRunAt = new Date();
      this.lastResult = payload;

      if (!res.ok) {
        this.logger.warn(`Outlook resume ${mode} sync returned HTTP ${res.status}`);
        return { ok: false, status: res.status, payload };
      }

      this.logger.log(
        `Outlook resume ${mode} sync triggered (HTTP ${res.status}): ${payload?.message || 'accepted'}`,
      );
      return payload;
    } catch (err: any) {
      this.logger.warn(`Outlook resume sync unreachable: ${err?.message || err}`);
      return { ok: false, error: err?.message || String(err) };
    } finally {
      this.isRunning = false;
      if (locked) {
        await this.redis.unlock(OUTLOOK_SYNC_LOCK).catch(() => {});
      }
    }
  }
}
