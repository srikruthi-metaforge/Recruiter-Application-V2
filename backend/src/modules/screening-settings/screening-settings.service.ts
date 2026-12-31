import {
  BadRequestException,
  ForbiddenException,
  Injectable,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import { Model } from 'mongoose';
import {
  ScreeningQuestion,
  ScreeningSettings,
  ScreeningSettingsDocument,
} from './schemas/screening-settings.schema';
import { CurrentUserPayload } from '../../common/interfaces/current-user.interface';

export const VALID_WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;

export const DEFAULT_OPENING_SCRIPT =
  'Hello {candidateName}, this is an automated screening call from {companyName} regarding the {roleTitle} position. This call is being recorded for recruitment purposes. Please answer the following 5 short questions after the beep. If you prefer not to continue, you may hang up now.';

export const DEFAULT_CLOSING_SCRIPT =
  'Thank you for your time, {candidateName}. Our recruitment team will review your responses and get back to you shortly. Have a great day.';

export const DEFAULT_SCREENING_QUESTIONS: ScreeningQuestion[] = [
  {
    id: 'q1-availability',
    order: 1,
    label: 'Availability / Interest',
    fieldKey: 'available',
    prompt:
      'Are you currently interested and available to explore this {roleTitle} opportunity? If not a good time, please tell us when we can call you back.',
    enabled: true,
  },
  {
    id: 'q2-notice-period',
    order: 2,
    label: 'Notice Period',
    fieldKey: 'noticePeriodDays',
    prompt: 'What is your current notice period or earliest possible joining date?',
    enabled: true,
  },
  {
    id: 'q3-current-ctc',
    order: 3,
    label: 'Current CTC',
    fieldKey: 'currentCtc',
    prompt: 'What is your current annual CTC?',
    enabled: true,
  },
  {
    id: 'q4-expected-ctc',
    order: 4,
    label: 'Expected CTC',
    fieldKey: 'expectedCtc',
    prompt: 'What is your expected annual CTC for this role?',
    enabled: true,
  },
  {
    id: 'q5-location-workmode',
    order: 5,
    label: 'Location & Work Mode',
    fieldKey: 'preferredLocation',
    prompt:
      'What is your current city, and are you comfortable with the job location and work mode for this role?',
    enabled: true,
  },
];

export interface UpdateScreeningSettingsDto {
  enabled?: boolean;
  fromDate?: string | null;
  toDate?: string | null;
  fromTime?: string;
  toTime?: string;
  timezone?: string;
  workingDays?: string[];
  excludedDates?: string[];
  maxRetries?: number;
  retryIntervalMinutes?: number;
  dryRunMode?: boolean;
  autoQueueExisting?: boolean;
  eligibleFromDate?: string | null;
  dailyCallLimit?: number;
  callGapSeconds?: number;
  openingScript?: string;
  closingScript?: string;
  questions?: Array<{
    id?: string;
    order?: number;
    label?: string;
    fieldKey?: string;
    prompt?: string;
    enabled?: boolean;
  }>;
}

const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const TIME_RE = /^([01]\d|2[0-3]):([0-5]\d)$/;

@Injectable()
export class ScreeningSettingsService {
  constructor(
    @InjectModel(ScreeningSettings.name)
    private readonly model: Model<ScreeningSettingsDocument>,
    private readonly configService: ConfigService,
  ) {}

  private assertSuperAdmin(user?: Partial<CurrentUserPayload> | null) {
    const role = String(user?.role || '').trim().toLowerCase();
    if (role !== 'superadmin') {
      throw new ForbiddenException('Bonvoice Settings is restricted to Super Admin only.');
    }
  }

  private resolveScopeKey(user?: Partial<CurrentUserPayload> | null): {
    scopeKey: string;
    orgId: string | null;
  } {
    const orgId = user?.orgId ? String(user.orgId) : null;
    return { scopeKey: orgId || 'default', orgId };
  }

  private getEnvStatus() {
    const baseUrl = (this.configService.get<string>('BONVOICE_API_BASE_URL') || '').trim();
    const apiKey = (this.configService.get<string>('BONVOICE_API_KEY') || '').trim();
    const accountId = (this.configService.get<string>('BONVOICE_ACCOUNT_ID') || '').trim();
    const callerId = (this.configService.get<string>('BONVOICE_CALLER_ID') || '').trim();
    const webhookSecret = (this.configService.get<string>('BONVOICE_WEBHOOK_SECRET') || '').trim();
    return {
      envEnabled:
        String(this.configService.get<string>('BONVOICE_ENABLED') || '').toLowerCase() === 'true',
      apiConfigured: Boolean(baseUrl && apiKey && accountId && callerId),
      webhookSecretConfigured: Boolean(webhookSecret),
      defaultTimezone:
        (this.configService.get<string>('BONVOICE_TIMEZONE') || '').trim() || 'Asia/Kolkata',
    };
  }

  private formatResponse(doc: ScreeningSettings | null, scopeKey: string, orgId: string | null) {
    const env = this.getEnvStatus();
    if (!doc) {
      return {
        scopeKey,
        orgId,
        enabled: false,
        fromDate: null,
        toDate: null,
        fromTime: '10:00',
        toTime: '19:00',
        timezone: env.defaultTimezone,
        workingDays: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat'],
        excludedDates: [],
        maxRetries: 2,
        retryIntervalMinutes: 120,
        dryRunMode: true,
        autoQueueExisting: false,
        eligibleFromDate: null,
        dailyCallLimit: 25,
        callGapSeconds: 30,
        openingScript: DEFAULT_OPENING_SCRIPT,
        closingScript: DEFAULT_CLOSING_SCRIPT,
        questions: DEFAULT_SCREENING_QUESTIONS.map((q) => ({ ...q })),
        updatedBy: null,
        updatedByEmail: null,
        updatedAt: null,
        isSaved: false,
        envStatus: {
          envEnabled: env.envEnabled,
          apiConfigured: env.apiConfigured,
          webhookSecretConfigured: env.webhookSecretConfigured,
        },
      };
    }

    const sortedQuestions = [...(doc.questions || [])]
      .sort((a, b) => (a.order || 0) - (b.order || 0))
      .map((q, idx) => ({
        id: q.id || `q${idx + 1}`,
        order: idx + 1,
        label: q.label || `Question ${idx + 1}`,
        fieldKey: q.fieldKey || `custom_q${idx + 1}`,
        prompt: q.prompt || '',
        enabled: q.enabled !== false,
      }));

    return {
      scopeKey: doc.scopeKey,
      orgId: doc.orgId || null,
      enabled: Boolean(doc.enabled),
      fromDate: doc.fromDate || null,
      toDate: doc.toDate || null,
      fromTime: doc.fromTime || '10:00',
      toTime: doc.toTime || '19:00',
      timezone: doc.timezone || env.defaultTimezone,
      workingDays: Array.isArray(doc.workingDays) ? doc.workingDays : [],
      excludedDates: Array.isArray(doc.excludedDates) ? doc.excludedDates : [],
      maxRetries: typeof doc.maxRetries === 'number' ? doc.maxRetries : 2,
      retryIntervalMinutes:
        typeof doc.retryIntervalMinutes === 'number' ? doc.retryIntervalMinutes : 120,
      dryRunMode: doc.dryRunMode !== false,
      autoQueueExisting: Boolean(doc.autoQueueExisting),
      eligibleFromDate: doc.eligibleFromDate || null,
      dailyCallLimit: typeof doc.dailyCallLimit === 'number' ? doc.dailyCallLimit : 25,
      callGapSeconds: typeof doc.callGapSeconds === 'number' ? doc.callGapSeconds : 30,
      openingScript: doc.openingScript ?? DEFAULT_OPENING_SCRIPT,
      closingScript: doc.closingScript ?? DEFAULT_CLOSING_SCRIPT,
      questions: sortedQuestions.length
        ? sortedQuestions
        : DEFAULT_SCREENING_QUESTIONS.map((q) => ({ ...q })),
      updatedBy: doc.updatedBy || null,
      updatedByEmail: doc.updatedByEmail || null,
      updatedAt: doc.updatedAt ? new Date(doc.updatedAt).toISOString() : null,
      isSaved: true,
      envStatus: {
        envEnabled: env.envEnabled,
        apiConfigured: env.apiConfigured,
        webhookSecretConfigured: env.webhookSecretConfigured,
      },
    };
  }

  private normalizeDate(value: unknown, fieldName: string): string | null {
    if (value === null || value === undefined || String(value).trim() === '') return null;
    const s = String(value).trim();
    if (!DATE_RE.test(s)) {
      throw new BadRequestException(`${fieldName} must be in YYYY-MM-DD format.`);
    }
    const d = new Date(`${s}T00:00:00Z`);
    if (Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== s) {
      throw new BadRequestException(`${fieldName} is not a valid calendar date.`);
    }
    return s;
  }

  private normalizeTime(value: unknown, fieldName: string): string {
    const s = String(value || '').trim();
    if (!TIME_RE.test(s)) {
      throw new BadRequestException(`${fieldName} must be in HH:mm 24-hour format.`);
    }
    return s;
  }

  async getSettings(user: CurrentUserPayload) {
    this.assertSuperAdmin(user);
    const { scopeKey, orgId } = this.resolveScopeKey(user);
    const existing = await this.model.findOne({ scopeKey }).lean().exec();
    return this.formatResponse(existing, scopeKey, orgId);
  }

  async updateSettings(body: UpdateScreeningSettingsDto, user: CurrentUserPayload) {
    this.assertSuperAdmin(user);
    const { scopeKey, orgId } = this.resolveScopeKey(user);
    const existing = await this.model.findOne({ scopeKey }).lean().exec();

    const enabled =
      typeof body?.enabled === 'boolean' ? body.enabled : Boolean(existing?.enabled ?? false);

    const fromDate =
      body && 'fromDate' in body
        ? this.normalizeDate(body.fromDate, 'From Date')
        : (existing?.fromDate ?? null);
    const toDate =
      body && 'toDate' in body
        ? this.normalizeDate(body.toDate, 'To Date')
        : (existing?.toDate ?? null);

    if (fromDate && toDate && fromDate > toDate) {
      throw new BadRequestException('From Date cannot be after To Date.');
    }

    const fromTime =
      body?.fromTime !== undefined
        ? this.normalizeTime(body.fromTime, 'From Time')
        : (existing?.fromTime || '10:00');
    const toTime =
      body?.toTime !== undefined
        ? this.normalizeTime(body.toTime, 'To Time')
        : (existing?.toTime || '19:00');

    if (fromTime >= toTime) {
      throw new BadRequestException('From Time must be earlier than To Time.');
    }

    const timezone =
      String(body?.timezone ?? existing?.timezone ?? 'Asia/Kolkata').trim() || 'Asia/Kolkata';

    const rawDays = Array.isArray(body?.workingDays)
      ? body.workingDays
      : (existing?.workingDays || ['mon', 'tue', 'wed', 'thu', 'fri', 'sat']);
    const validDaySet = new Set<string>(VALID_WEEKDAYS);
    const workingDays = Array.from(
      new Set(
        rawDays
          .map((d) => String(d || '').trim().toLowerCase())
          .filter((d) => validDaySet.has(d)),
      ),
    );
    if (workingDays.length === 0) {
      throw new BadRequestException('Select at least one working day.');
    }

    const rawExcluded = Array.isArray(body?.excludedDates)
      ? body.excludedDates
      : (existing?.excludedDates || []);
    const excludedDates = Array.from(
      new Set(
        rawExcluded
          .map((d) => this.normalizeDate(d, 'Excluded date'))
          .filter((d): d is string => Boolean(d)),
      ),
    ).sort();

    const maxRetries =
      body?.maxRetries !== undefined
        ? Number(body.maxRetries)
        : (typeof existing?.maxRetries === 'number' ? existing.maxRetries : 2);
    if (!Number.isInteger(maxRetries) || maxRetries < 0 || maxRetries > 5) {
      throw new BadRequestException('Max Retries must be an integer between 0 and 5.');
    }

    const retryIntervalMinutes =
      body?.retryIntervalMinutes !== undefined
        ? Number(body.retryIntervalMinutes)
        : (typeof existing?.retryIntervalMinutes === 'number'
            ? existing.retryIntervalMinutes
            : 120);
    if (
      !Number.isInteger(retryIntervalMinutes) ||
      retryIntervalMinutes < 15 ||
      retryIntervalMinutes > 1440
    ) {
      throw new BadRequestException(
        'Retry interval must be an integer between 15 and 1440 minutes.',
      );
    }

    const dryRunMode =
      typeof body?.dryRunMode === 'boolean'
        ? body.dryRunMode
        : (existing?.dryRunMode !== false);

    const autoQueueExisting =
      typeof body?.autoQueueExisting === 'boolean'
        ? body.autoQueueExisting
        : Boolean(existing?.autoQueueExisting ?? false);

    const eligibleFromDate =
      body && 'eligibleFromDate' in body
        ? this.normalizeDate(body.eligibleFromDate, 'Eligible From Date')
        : (existing?.eligibleFromDate ?? null);

    const dailyCallLimit =
      body?.dailyCallLimit !== undefined
        ? Number(body.dailyCallLimit)
        : (typeof existing?.dailyCallLimit === 'number' ? existing.dailyCallLimit : 25);
    if (!Number.isInteger(dailyCallLimit) || dailyCallLimit < 1 || dailyCallLimit > 500) {
      throw new BadRequestException('Daily Call Limit must be an integer between 1 and 500.');
    }

    const callGapSeconds =
      body?.callGapSeconds !== undefined
        ? Number(body.callGapSeconds)
        : (typeof existing?.callGapSeconds === 'number' ? existing.callGapSeconds : 30);
    if (!Number.isInteger(callGapSeconds) || callGapSeconds < 5 || callGapSeconds > 3600) {
      throw new BadRequestException('Call gap must be an integer between 5 and 3600 seconds.');
    }

    const openingScript =
      body?.openingScript !== undefined
        ? String(body.openingScript).trim()
        : (existing?.openingScript ?? DEFAULT_OPENING_SCRIPT);
    if (!openingScript) {
      throw new BadRequestException('Opening greeting script cannot be empty.');
    }

    const closingScript =
      body?.closingScript !== undefined
        ? String(body.closingScript).trim()
        : (existing?.closingScript ?? DEFAULT_CLOSING_SCRIPT);
    if (!closingScript) {
      throw new BadRequestException('Closing script cannot be empty.');
    }

    let questions: ScreeningQuestion[];
    if (Array.isArray(body?.questions)) {
      if (body.questions.length === 0) {
        throw new BadRequestException('At least one screening question is required.');
      }
      if (body.questions.length > 10) {
        throw new BadRequestException('You can configure at most 10 screening questions.');
      }

      const seenIds = new Set<string>();
      questions = body.questions.map((q, idx) => {
        const prompt = String(q?.prompt || '').trim();
        if (!prompt) {
          throw new BadRequestException(`Question ${idx + 1} prompt cannot be empty.`);
        }
        const label = String(q?.label || '').trim() || `Question ${idx + 1}`;
        const rawFieldKey = String(q?.fieldKey || '')
          .trim()
          .replace(/[^a-zA-Z0-9_]/g, '');
        const fieldKey = rawFieldKey || `custom_q${idx + 1}`;
        let id = String(q?.id || '').trim() || `q-${idx + 1}-${Date.now()}`;
        if (seenIds.has(id)) {
          id = `${id}-${idx + 1}`;
        }
        seenIds.add(id);
        return {
          id,
          order: idx + 1,
          label,
          fieldKey,
          prompt,
          enabled: q?.enabled !== false,
        };
      });

      if (!questions.some((q) => q.enabled)) {
        throw new BadRequestException('Enable at least one screening question.');
      }
    } else if (existing?.questions?.length) {
      questions = existing.questions;
    } else {
      questions = DEFAULT_SCREENING_QUESTIONS.map((q) => ({ ...q }));
    }

    const saved = await this.model
      .findOneAndUpdate(
        { scopeKey },
        {
          $set: {
            scopeKey,
            orgId,
            enabled,
            fromDate,
            toDate,
            fromTime,
            toTime,
            timezone,
            workingDays,
            excludedDates,
            maxRetries,
            retryIntervalMinutes,
            dryRunMode,
            autoQueueExisting,
            eligibleFromDate,
            dailyCallLimit,
            callGapSeconds,
            openingScript,
            closingScript,
            questions,
            updatedBy: user?.name || user?.email || String(user?.userId || 'Super Admin'),
            updatedByEmail: user?.email || null,
          },
        },
        { new: true, upsert: true, setDefaultsOnInsert: true },
      )
      .lean()
      .exec();

    return this.formatResponse(saved, scopeKey, orgId);
  }

  async resetScriptDefaults(user: CurrentUserPayload) {
    this.assertSuperAdmin(user);
    return {
      openingScript: DEFAULT_OPENING_SCRIPT,
      closingScript: DEFAULT_CLOSING_SCRIPT,
      questions: DEFAULT_SCREENING_QUESTIONS.map((q) => ({ ...q })),
    };
  }
}
