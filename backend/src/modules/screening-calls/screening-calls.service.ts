import {
  BadRequestException,
  ForbiddenException,
  Injectable,
  Logger,
  NotFoundException,
  OnModuleDestroy,
  OnModuleInit,
  UnauthorizedException,
} from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { InjectModel } from '@nestjs/mongoose';
import * as fs from 'fs';
import * as path from 'path';
import { Model, Types } from 'mongoose';
import { CurrentUserPayload } from '../../common/interfaces/current-user.interface';
import { Candidate, CandidateDocument } from '../candidates/schemas/candidate.schema';
import {
  DEFAULT_CLOSING_SCRIPT,
  DEFAULT_OPENING_SCRIPT,
  DEFAULT_SCREENING_QUESTIONS,
} from '../screening-settings/screening-settings.service';
import {
  ScreeningSettings,
  ScreeningSettingsDocument,
} from '../screening-settings/schemas/screening-settings.schema';
import { BonvoiceAdapter } from './bonvoice.adapter';
import {
  ScreeningCall,
  ScreeningCallDocument,
  ScreeningCallStatus,
} from './schemas/screening-call.schema';
import {
  evaluateScheduleWindow,
  getLocalDateParts,
  renderScriptPlaceholders,
} from './screening-schedule.util';

const TICK_INTERVAL_MS = 30_000;
const STALE_INFLIGHT_MS = 10 * 60_000;

@Injectable()
export class ScreeningCallsService implements OnModuleInit, OnModuleDestroy {
  private readonly logger = new Logger(ScreeningCallsService.name);
  private tickTimer: NodeJS.Timeout | null = null;
  private isTicking = false;

  constructor(
    @InjectModel(ScreeningCall.name)
    private readonly callModel: Model<ScreeningCallDocument>,
    @InjectModel(ScreeningSettings.name)
    private readonly settingsModel: Model<ScreeningSettingsDocument>,
    @InjectModel(Candidate.name)
    private readonly candidateModel: Model<CandidateDocument>,
    private readonly bonvoice: BonvoiceAdapter,
    private readonly config: ConfigService,
  ) {}

  onModuleInit() {
    if (String(this.config.get('PROCESS_ROLE') || '').toLowerCase() === 'worker') {
      return;
    }
    this.tickTimer = setInterval(() => {
      void this.runSchedulerTick();
    }, TICK_INTERVAL_MS);
    this.logger.log('Bonvoice sequential screening dialer scheduler initialized (30s interval).');
  }

  onModuleDestroy() {
    if (this.tickTimer) {
      clearInterval(this.tickTimer);
      this.tickTimer = null;
    }
  }

  private assertAllowedRole(user?: Partial<CurrentUserPayload> | null) {
    const role = String(user?.role || '').trim().toLowerCase();
    if (role !== 'superadmin' && role !== 'recruiter_manager') {
      throw new ForbiddenException(
        'Screening Calls is restricted to Super Admin and Recruiter Manager.',
      );
    }
  }

  private assertViewerRole(user?: Partial<CurrentUserPayload> | null) {
    const role = String(user?.role || '').trim().toLowerCase();
    if (!['superadmin', 'recruiter_manager', 'lead', 'recruiter'].includes(role)) {
      throw new ForbiddenException('You do not have permission to view screening calls.');
    }
  }

  private resolveScope(user?: Partial<CurrentUserPayload> | null): {
    scopeKey: string;
    orgId: string | null;
  } {
    const orgId = user?.orgId ? String(user.orgId) : null;
    return { scopeKey: orgId || 'default', orgId };
  }

  private get pythonApiUrl(): string {
    return (this.config.get<string>('PYTHON_API_URL') || 'http://127.0.0.1:8000')
      .trim()
      .replace(/\/+$/, '');
  }

  private get pythonApiKey(): string {
    return (this.config.get<string>('PYTHON_API_KEY') || '').trim();
  }

  private get recordingsRoot(): string {
    const configured = (this.config.get<string>('SCREENING_RECORDINGS_DIR') || '').trim();
    if (configured) {
      return path.isAbsolute(configured)
        ? configured
        : path.resolve(process.cwd(), '..', 'python-api', configured);
    }
    return path.resolve(process.cwd(), '..', 'python-api', 'data', 'recordings');
  }

  private buildQuestionSnapshot(settings: ScreeningSettings | null) {
    const src = settings?.questions?.length ? settings.questions : DEFAULT_SCREENING_QUESTIONS;
    return [...src]
      .filter((q) => q.enabled !== false)
      .sort((a, b) => (a.order || 0) - (b.order || 0))
      .map((q, idx) => ({
        id: q.id || `q${idx + 1}`,
        order: idx + 1,
        label: q.label || `Question ${idx + 1}`,
        fieldKey: q.fieldKey || `custom_q${idx + 1}`,
        prompt: q.prompt || '',
      }));
  }

  private async runSchedulerTick(forceScopeKey?: string): Promise<{
    processed: number;
    skippedReason?: string;
    callId?: string;
  }> {
    if (this.isTicking) {
      return { processed: 0, skippedReason: 'Scheduler tick already running.' };
    }
    this.isTicking = true;
    try {
      const query = forceScopeKey ? { scopeKey: forceScopeKey } : { enabled: true };
      const settingsList = await this.settingsModel.find(query).lean().exec();
      if (!settingsList.length) {
        return {
          processed: 0,
          skippedReason: forceScopeKey
            ? 'Save Bonvoice Settings first.'
            : 'No organizations have outbound calling enabled.',
        };
      }

      let processed = 0;
      let lastReason: string | undefined;
      let lastCallId: string | undefined;

      for (const settings of settingsList) {
        const res = await this.processOrgTick(settings);
        if (res.processed > 0) {
          processed += res.processed;
          lastCallId = res.callId;
        } else if (res.skippedReason) {
          lastReason = res.skippedReason;
        }
      }

      return { processed, skippedReason: lastReason, callId: lastCallId };
    } catch (err) {
      this.logger.error(`Scheduler tick error: ${(err as Error).message}`);
      return { processed: 0, skippedReason: (err as Error).message };
    } finally {
      this.isTicking = false;
    }
  }

  private async processOrgTick(settings: ScreeningSettings): Promise<{
    processed: number;
    skippedReason?: string;
    callId?: string;
  }> {
    const now = new Date();
    const check = evaluateScheduleWindow(settings, now);
    if (!check.allowed) {
      return { processed: 0, skippedReason: check.reason };
    }

    const scopeKey = settings.scopeKey;
    const dayKey = check.local.dateKey;

    // 1. Strict one-by-one rule: wait if another call is currently active.
    const staleCutoff = new Date(now.getTime() - STALE_INFLIGHT_MS);
    const activeCall = await this.callModel
      .findOne({
        scopeKey,
        status: { $in: ['dialing', 'ringing', 'answered'] },
        startedAt: { $gte: staleCutoff },
      })
      .lean()
      .exec();
    if (activeCall) {
      return {
        processed: 0,
        skippedReason: `Waiting for active call (${activeCall.candidateName}) to finish.`,
      };
    }

    // 2. Respect callGapSeconds between sequential calls.
    const gapSeconds = Math.max(5, Number(settings.callGapSeconds ?? 30));
    const lastCall = await this.callModel
      .findOne({
        scopeKey,
        startedAt: { $ne: null },
      })
      .sort({ startedAt: -1 })
      .lean()
      .exec();
    if (lastCall?.startedAt) {
      const refTime = lastCall.endedAt ? new Date(lastCall.endedAt) : new Date(lastCall.startedAt);
      const elapsedSec = (now.getTime() - refTime.getTime()) / 1000;
      if (elapsedSec < gapSeconds) {
        return {
          processed: 0,
          skippedReason: `Waiting ${Math.ceil(gapSeconds - elapsedSec)}s gap before next call.`,
        };
      }
    }

    // 3. Respect daily call limit.
    const dailyLimit = Math.max(1, Number(settings.dailyCallLimit ?? 25));
    const todaysCount = await this.callModel.countDocuments({
      scopeKey,
      scheduledDayKey: dayKey,
      status: { $ne: 'cancelled' },
    });
    if (todaysCount >= dailyLimit) {
      return {
        processed: 0,
        skippedReason: `Daily call limit reached (${todaysCount}/${dailyLimit}).`,
      };
    }

    // 4. Pick oldest due queued call.
    let nextCall: any = await this.callModel
      .findOne({
        scopeKey,
        status: 'queued',
        $or: [{ nextAttemptAt: null }, { nextAttemptAt: { $lte: now } }],
      })
      .sort({ nextAttemptAt: 1, createdAt: 1 })
      .exec();

    // 5. If queue is empty and autoQueueExisting is enabled, pick next uncalled candidate.
    if (!nextCall && settings.autoQueueExisting) {
      nextCall = await this.autoEnqueueNextCandidate(settings);
    }

    if (!nextCall) {
      return { processed: 0, skippedReason: 'No queued or eligible uncalled candidates found.' };
    }

    // 6. Dispatch the single call (live or dry-run).
    await this.dispatchSingleCall(nextCall, settings, dayKey, now);
    return { processed: 1, callId: String(nextCall._id) };
  }

  private async autoEnqueueNextCandidate(
    settings: ScreeningSettings,
  ): Promise<ScreeningCallDocument | null> {
    const scopeKey = settings.scopeKey;
    const alreadyCalledIds = await this.callModel.distinct('candidateId', { scopeKey });

    const candidateFilter: Record<string, any> = {
      deletedAt: null,
      phone: { $exists: true, $nin: [null, ''] },
      _id: { $nin: alreadyCalledIds },
    };
    if (settings.orgId && Types.ObjectId.isValid(settings.orgId)) {
      candidateFilter.orgId = new Types.ObjectId(settings.orgId);
    }
    if (settings.eligibleFromDate) {
      candidateFilter.createdAt = { $gte: new Date(`${settings.eligibleFromDate}T00:00:00Z`) };
    }

    const candidate = await this.candidateModel
      .findOne(candidateFilter)
      .sort({ createdAt: 1 })
      .lean()
      .exec();

    if (!candidate) return null;

    const questionsSnapshot = this.buildQuestionSnapshot(settings);
    const created = await this.callModel.create({
      scopeKey,
      orgId: settings.orgId || (candidate.orgId ? String(candidate.orgId) : null),
      candidateId: candidate._id,
      candidateRef: candidate.candidateId || null,
      candidateName: candidate.name || 'Candidate',
      candidateEmail: candidate.email || null,
      phone: String(candidate.phone).trim(),
      triggeredBy: 'auto',
      triggeredByEmail: null,
      mode: settings.dryRunMode !== false || !this.bonvoice.isLiveConfigured() ? 'dry_run' : 'live',
      status: 'queued',
      attemptNumber: 0,
      maxRetries: typeof settings.maxRetries === 'number' ? settings.maxRetries : 2,
      nextAttemptAt: new Date(),
      openingScriptSnapshot: settings.openingScript || DEFAULT_OPENING_SCRIPT,
      closingScriptSnapshot: settings.closingScript || DEFAULT_CLOSING_SCRIPT,
      questionsSnapshot,
    });

    return created;
  }

  private async dispatchSingleCall(
    callDoc: ScreeningCallDocument,
    settings: ScreeningSettings,
    dayKey: string,
    now: Date,
  ) {
    const dryRun = settings.dryRunMode !== false || !this.bonvoice.isLiveConfigured();
    const vars = {
      candidateName: callDoc.candidateName,
      roleTitle: callDoc.roleTitle || 'open role',
      companyName: 'Metaforge',
    };

    const openingText = renderScriptPlaceholders(
      callDoc.openingScriptSnapshot || settings.openingScript || DEFAULT_OPENING_SCRIPT,
      vars,
    );
    const closingText = renderScriptPlaceholders(
      callDoc.closingScriptSnapshot || settings.closingScript || DEFAULT_CLOSING_SCRIPT,
      vars,
    );
    const questions = (callDoc.questionsSnapshot?.length
      ? callDoc.questionsSnapshot
      : this.buildQuestionSnapshot(settings)
    ).map((q) => ({
      id: q.id,
      order: q.order,
      label: q.label,
      fieldKey: q.fieldKey,
      prompt: renderScriptPlaceholders(q.prompt, vars),
    }));

    callDoc.attemptNumber = (callDoc.attemptNumber || 0) + 1;
    callDoc.startedAt = now;
    callDoc.scheduledDayKey = dayKey;
    callDoc.status = 'dialing';
    callDoc.mode = dryRun ? 'dry_run' : 'live';
    callDoc.openingScriptSnapshot = openingText;
    callDoc.closingScriptSnapshot = closingText;
    callDoc.questionsSnapshot = questions;
    callDoc.errorReason = null;
    await callDoc.save();

    try {
      const result = await this.bonvoice.placeOutboundCall({
        internalRecordId: String(callDoc._id),
        phone: callDoc.phone,
        candidateName: callDoc.candidateName,
        roleTitle: callDoc.roleTitle,
        openingScript: openingText,
        questions,
        closingScript: closingText,
        dryRun,
      });

      callDoc.callId = result.providerCallId;
      callDoc.mode = result.mode;

      if (result.mode === 'dry_run') {
        callDoc.status = 'completed';
        callDoc.endedAt = new Date();
        callDoc.durationSec = 42;
        callDoc.transcript = `[DRY RUN SIMULATION] Call to ${callDoc.candidateName} (${callDoc.phone}) was simulated without dialing Bonvoice.\nOpening: ${openingText}\nQuestions asked: ${questions.length}\nClosing: ${closingText}`;
        callDoc.answers = questions.map((q) => ({
          questionId: q.id,
          order: q.order,
          label: q.label,
          fieldKey: q.fieldKey,
          prompt: q.prompt,
          answer: '[Dry-run — no real audio recorded]',
        }));
        callDoc.summaryNotes =
          'Simulated dry-run call completed. Connect BONVOICE_* credentials and disable Dry-Run Mode to place live calls.';
      } else {
        callDoc.status = result.status || 'dialing';
        callDoc.rawWebhookPayload = result.raw || null;
      }

      await callDoc.save();
    } catch (err) {
      const msg = (err as Error).message || 'Failed to place outbound call.';
      this.logger.error(`Call ${callDoc._id} failed: ${msg}`);
      callDoc.status = 'failed';
      callDoc.endedAt = new Date();
      callDoc.errorReason = msg;
      await callDoc.save();
    }
  }

  async triggerSchedulerNow(user: CurrentUserPayload) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);
    return this.runSchedulerTick(scopeKey);
  }

  async enqueueCandidateCall(
    dto: { candidateId: string; requirementId?: string; roleTitle?: string },
    user: CurrentUserPayload,
  ) {
    this.assertAllowedRole(user);
    const { scopeKey, orgId } = this.resolveScope(user);
    if (!dto?.candidateId || !Types.ObjectId.isValid(dto.candidateId)) {
      throw new BadRequestException('A valid candidateId is required.');
    }

    const candidate = await this.candidateModel
      .findById(new Types.ObjectId(dto.candidateId))
      .lean()
      .exec();
    if (!candidate) {
      throw new NotFoundException('Candidate not found.');
    }
    if (!candidate.phone || !String(candidate.phone).trim()) {
      throw new BadRequestException('Candidate does not have a phone number.');
    }

    const settings = await this.settingsModel.findOne({ scopeKey }).lean().exec();
    const questionsSnapshot = this.buildQuestionSnapshot(settings);
    const mode =
      !settings || settings.dryRunMode !== false || !this.bonvoice.isLiveConfigured()
        ? 'dry_run'
        : 'live';

    const doc = await this.callModel.create({
      scopeKey,
      orgId: orgId || (candidate.orgId ? String(candidate.orgId) : null),
      candidateId: candidate._id,
      candidateRef: candidate.candidateId || null,
      candidateName: candidate.name || 'Candidate',
      candidateEmail: candidate.email || null,
      phone: String(candidate.phone).trim(),
      requirementId: dto.requirementId || null,
      roleTitle: dto.roleTitle || null,
      triggeredBy: String(user.userId || 'manual'),
      triggeredByEmail: user.email || null,
      mode,
      status: 'queued',
      attemptNumber: 0,
      maxRetries: typeof settings?.maxRetries === 'number' ? settings.maxRetries : 2,
      nextAttemptAt: new Date(),
      openingScriptSnapshot: settings?.openingScript || DEFAULT_OPENING_SCRIPT,
      closingScriptSnapshot: settings?.closingScript || DEFAULT_CLOSING_SCRIPT,
      questionsSnapshot,
    });

    return doc.toObject();
  }

  async handleWebhook(
    body: Record<string, any>,
    headerSecret?: string,
    querySecret?: string,
  ) {
    if (!this.bonvoice.verifyWebhookSecret(headerSecret, querySecret)) {
      throw new UnauthorizedException('Invalid or missing Bonvoice webhook secret.');
    }

    const parsed = this.bonvoice.parseWebhookPayload(body);
    let callDoc: ScreeningCallDocument | null = null;
    if (parsed.callId) {
      callDoc = await this.callModel.findOne({ callId: parsed.callId }).exec();
    }
    if (!callDoc && parsed.internalRecordId && Types.ObjectId.isValid(parsed.internalRecordId)) {
      callDoc = await this.callModel.findById(new Types.ObjectId(parsed.internalRecordId)).exec();
    }
    if (!callDoc) {
      this.logger.warn(`Webhook ignored: no matching screening call for callId=${parsed.callId}`);
      return { ok: true, matched: false };
    }

    if (parsed.callId && !callDoc.callId) {
      callDoc.callId = parsed.callId;
    }

    const settings = await this.settingsModel.findOne({ scopeKey: callDoc.scopeKey }).lean().exec();
    const retryGapMin =
      typeof settings?.retryIntervalMinutes === 'number' ? settings.retryIntervalMinutes : 120;

    callDoc.rawWebhookPayload = parsed.raw;
    if (parsed.durationSec !== null) callDoc.durationSec = parsed.durationSec;
    if (parsed.recordingUrl) callDoc.recordingUrl = parsed.recordingUrl;
    if (parsed.errorReason) callDoc.errorReason = parsed.errorReason;

    if (
      (parsed.status === 'no-answer' || parsed.status === 'busy') &&
      callDoc.attemptNumber <= callDoc.maxRetries
    ) {
      callDoc.status = 'queued';
      callDoc.endedAt = new Date();
      callDoc.nextAttemptAt = new Date(Date.now() + retryGapMin * 60_000);
    } else {
      callDoc.status = parsed.status;
      if (['completed', 'no-answer', 'busy', 'failed', 'opted-out'].includes(parsed.status)) {
        callDoc.endedAt = new Date();
      }
    }

    await callDoc.save();

    if (parsed.recordingUrl && parsed.status === 'completed') {
      void this.processRecordingViaPython(callDoc);
    }

    return { ok: true, matched: true, status: callDoc.status };
  }

  private async processRecordingViaPython(callDoc: ScreeningCallDocument) {
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (this.pythonApiKey) headers['X-API-Key'] = this.pythonApiKey;

      const res = await fetch(`${this.pythonApiUrl}/v1/screening/process-recording`, {
        method: 'POST',
        headers,
        body: JSON.stringify({
          callId: callDoc.callId || String(callDoc._id),
          recordingUrl: callDoc.recordingUrl,
          questions: callDoc.questionsSnapshot || [],
          candidateName: callDoc.candidateName,
          roleTitle: callDoc.roleTitle || '',
        }),
      });

      const data = await res.json();
      if (!res.ok) {
        throw new Error(data?.detail || `python-api HTTP ${res.status}`);
      }

      await this.callModel.findByIdAndUpdate(callDoc._id, {
        $set: {
          recordingPath: data.recordingPath || null,
          recordingMimeType: data.mimeType || 'audio/mpeg',
          transcript: data.transcript || '',
          answers: Array.isArray(data.answers) ? data.answers : [],
          extracted: data.extracted || null,
          summaryNotes: data.summaryNotes || '',
          ...(data.warning ? { errorReason: data.warning } : {}),
        },
      });
    } catch (err) {
      const msg = `Recording processing failed: ${(err as Error).message}`;
      this.logger.error(msg);
      await this.callModel.findByIdAndUpdate(callDoc._id, {
        $set: { errorReason: msg },
      });
    }
  }

  async listCalls(
    query: {
      search?: string;
      status?: string;
      mode?: string;
      page?: string;
      limit?: string;
    },
    user: CurrentUserPayload,
  ) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);

    const filter: Record<string, any> = { scopeKey };
    if (query.status && query.status !== 'ALL') {
      filter.status = query.status;
    }
    if (query.mode && query.mode !== 'ALL') {
      filter.mode = query.mode;
    }
    if (query.search?.trim()) {
      const rx = new RegExp(query.search.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
      filter.$or = [
        { candidateName: rx },
        { phone: rx },
        { candidateEmail: rx },
        { candidateRef: rx },
        { roleTitle: rx },
      ];
    }

    const page = Math.max(1, Number(query.page) || 1);
    const limit = Math.min(100, Math.max(1, Number(query.limit) || 25));
    const skip = (page - 1) * limit;

    const [items, total, statusAgg, settings] = await Promise.all([
      this.callModel.find(filter).sort({ createdAt: -1 }).skip(skip).limit(limit).lean().exec(),
      this.callModel.countDocuments(filter),
      this.callModel.aggregate([
        { $match: { scopeKey } },
        { $group: { _id: '$status', count: { $sum: 1 } } },
      ]),
      this.settingsModel.findOne({ scopeKey }).lean().exec(),
    ]);

    const counts: Record<string, number> = {
      total: 0,
      queued: 0,
      inProgress: 0,
      completed: 0,
      noAnswerOrBusy: 0,
      failed: 0,
    };
    for (const row of statusAgg) {
      counts.total += row.count;
      if (row._id === 'queued') counts.queued += row.count;
      else if (['dialing', 'ringing', 'answered'].includes(row._id)) counts.inProgress += row.count;
      else if (row._id === 'completed') counts.completed += row.count;
      else if (['no-answer', 'busy'].includes(row._id)) counts.noAnswerOrBusy += row.count;
      else if (row._id === 'failed') counts.failed += row.count;
    }

    const windowCheck = settings
      ? evaluateScheduleWindow(settings, new Date())
      : {
          allowed: false,
          reason: 'Bonvoice Settings not saved yet.',
          local: getLocalDateParts(new Date(), 'Asia/Kolkata'),
        };

    return {
      items,
      total,
      page,
      limit,
      counts,
      schedulerStatus: {
        enabled: Boolean(settings?.enabled),
        dryRunMode: settings ? settings.dryRunMode !== false : true,
        autoQueueExisting: Boolean(settings?.autoQueueExisting),
        apiConfigured: this.bonvoice.isLiveConfigured(),
        inWindow: windowCheck.allowed,
        windowReason: windowCheck.reason,
      },
    };
  }

  async getCall(id: string, user: CurrentUserPayload) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(id)) throw new BadRequestException('Invalid call id.');
    const doc = await this.callModel.findOne({ _id: new Types.ObjectId(id), scopeKey }).lean().exec();
    if (!doc) throw new NotFoundException('Screening call not found.');
    return doc;
  }

  async updateNotes(
    id: string,
    body: { recruiterNotes?: string; summaryNotes?: string },
    user: CurrentUserPayload,
  ) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(id)) throw new BadRequestException('Invalid call id.');
    const update: Record<string, any> = {};
    if (body.recruiterNotes !== undefined) update.recruiterNotes = String(body.recruiterNotes);
    if (body.summaryNotes !== undefined) update.summaryNotes = String(body.summaryNotes);
    const doc = await this.callModel
      .findOneAndUpdate(
        { _id: new Types.ObjectId(id), scopeKey },
        { $set: update },
        { new: true },
      )
      .lean()
      .exec();
    if (!doc) throw new NotFoundException('Screening call not found.');
    return doc;
  }

  async cancelCall(id: string, user: CurrentUserPayload) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(id)) throw new BadRequestException('Invalid call id.');
    const doc = await this.callModel
      .findOneAndUpdate(
        { _id: new Types.ObjectId(id), scopeKey, status: 'queued' },
        { $set: { status: 'cancelled', endedAt: new Date() } },
        { new: true },
      )
      .lean()
      .exec();
    if (!doc) throw new NotFoundException('Queued screening call not found or already started.');
    return doc;
  }

  async retryCall(id: string, user: CurrentUserPayload) {
    this.assertAllowedRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(id)) throw new BadRequestException('Invalid call id.');
    const doc = await this.callModel
      .findOneAndUpdate(
        {
          _id: new Types.ObjectId(id),
          scopeKey,
          status: { $in: ['no-answer', 'busy', 'failed', 'cancelled'] },
        },
        { $set: { status: 'queued', nextAttemptAt: new Date(), errorReason: null } },
        { new: true },
      )
      .lean()
      .exec();
    if (!doc) throw new NotFoundException('Call cannot be retried in its current state.');
    return doc;
  }

  async searchCandidatesForCall(search: string | undefined, user: CurrentUserPayload) {
    this.assertAllowedRole(user);
    const filter: Record<string, any> = {
      deletedAt: null,
      phone: { $exists: true, $nin: [null, ''] },
    };
    if (user?.orgId && Types.ObjectId.isValid(String(user.orgId))) {
      filter.orgId = new Types.ObjectId(String(user.orgId));
    }
    if (search?.trim()) {
      const rx = new RegExp(search.trim().replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
      filter.$or = [{ name: rx }, { email: rx }, { phone: rx }, { candidateId: rx }];
    }
    const items = await this.candidateModel
      .find(filter)
      .select({ name: 1, email: 1, phone: 1, candidateId: 1, status: 1 })
      .sort({ createdAt: -1 })
      .limit(20)
      .lean()
      .exec();
    return { items };
  }

  async getLatestByCandidates(idsRaw: string | undefined, user: CurrentUserPayload) {
    this.assertViewerRole(user);
    const { scopeKey } = this.resolveScope(user);
    const validIds = Array.from(
      new Set(
        String(idsRaw || '')
          .split(',')
          .map((s) => s.trim())
          .filter((s) => Types.ObjectId.isValid(s)),
      ),
    ).slice(0, 100);

    if (!validIds.length) return { items: {} };

    const objectIds = validIds.map((id) => new Types.ObjectId(id));
    const rows = await this.callModel
      .aggregate([
        { $match: { scopeKey, candidateId: { $in: objectIds } } },
        { $sort: { createdAt: -1 } },
        {
          $group: {
            _id: '$candidateId',
            doc: {
              $first: {
                _id: '$_id',
                status: '$status',
                mode: '$mode',
                durationSec: '$durationSec',
                endedAt: '$endedAt',
                createdAt: '$createdAt',
                recordingPath: '$recordingPath',
              },
            },
          },
        },
      ])
      .exec();

    const items: Record<
      string,
      {
        _id: string;
        status: ScreeningCallStatus;
        mode: 'live' | 'dry_run';
        durationSec: number | null;
        endedAt: Date | null;
        createdAt: Date | null;
        hasRecording: boolean;
      }
    > = {};
    for (const r of rows) {
      const key = String(r._id);
      items[key] = {
        _id: String(r.doc._id),
        status: r.doc.status,
        mode: r.doc.mode,
        durationSec: r.doc.durationSec ?? null,
        endedAt: r.doc.endedAt ?? null,
        createdAt: r.doc.createdAt ?? null,
        hasRecording: Boolean(r.doc.recordingPath),
      };
    }
    return { items };
  }

  async getLatestForCandidate(candidateId: string, user: CurrentUserPayload) {
    this.assertViewerRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(candidateId)) {
      return { call: null };
    }
    const doc = await this.callModel
      .findOne({ scopeKey, candidateId: new Types.ObjectId(candidateId) })
      .sort({ createdAt: -1 })
      .lean()
      .exec();
    return { call: doc || null };
  }

  async getRecordingFile(id: string, user: CurrentUserPayload): Promise<{
    filePath: string;
    mimeType: string;
  }> {
    this.assertViewerRole(user);
    const { scopeKey } = this.resolveScope(user);
    if (!Types.ObjectId.isValid(id)) throw new BadRequestException('Invalid call id.');
    const doc = await this.callModel.findOne({ _id: new Types.ObjectId(id), scopeKey }).lean().exec();
    if (!doc) throw new NotFoundException('Screening call not found.');
    if (!doc.recordingPath) {
      throw new NotFoundException('No saved recording available for this call.');
    }
    const rootResolved = path.resolve(this.recordingsRoot);
    const candidatePath = path.isAbsolute(doc.recordingPath)
      ? path.resolve(doc.recordingPath)
      : path.resolve(rootResolved, doc.recordingPath);
    if (!candidatePath.startsWith(rootResolved) && !fs.existsSync(candidatePath)) {
      throw new NotFoundException('Recording file not found on server.');
    }
    if (!fs.existsSync(candidatePath)) {
      throw new NotFoundException('Recording file missing from storage.');
    }
    return {
      filePath: candidatePath,
      mimeType: doc.recordingMimeType || 'audio/mpeg',
    };
  }

  // Expose status enum cleanly for reference
  static readonly TERMINAL_STATUSES: ScreeningCallStatus[] = [
    'completed',
    'no-answer',
    'busy',
    'failed',
    'opted-out',
    'cancelled',
  ];
}
