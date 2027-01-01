import {
  BadRequestException,
  ForbiddenException,
  HttpException,
  Injectable,
  Logger,
  NotFoundException,
  OnModuleDestroy,
  OnModuleInit,
  ServiceUnavailableException,
} from '@nestjs/common';
import { InjectConnection, InjectModel } from '@nestjs/mongoose';
import { Connection, Model, Types } from 'mongoose';
import * as crypto from 'crypto';
import * as fs from 'fs';
import * as path from 'path';
import { Requirement, RequirementDocument } from '../requirements/schemas/requirement.schema';
import { Candidate, CandidateDocument } from '../candidates/schemas/candidate.schema';
import { FilesService } from '../files/files.service';

export interface VendorPayload {
  company_name: string;
  primary_email: string;
  location?: string;
  contact_name?: string;
  phone?: string;
  cc_emails?: string;
  is_active?: boolean | number;
}

@Injectable()
export class VendorsService implements OnModuleInit, OnModuleDestroy {
  private readonly logger = new Logger(VendorsService.name);
  private replySyncTimer: NodeJS.Timeout | null = null;
  private replySyncInitialTimer: NodeJS.Timeout | null = null;
  private isSyncingReplies = false;

  constructor(
    @InjectConnection() private readonly connection: Connection,
    @InjectModel(Requirement.name) private readonly reqModel: Model<RequirementDocument>,
    @InjectModel(Candidate.name) private readonly candidateModel: Model<CandidateDocument>,
    private readonly filesService: FilesService,
  ) {}

  onModuleInit() {
    if (String(process.env.PROCESS_ROLE || '').toLowerCase() === 'worker') {
      return;
    }
    if (String(process.env.VENDOR_REPLY_SYNC_ENABLED || 'true').toLowerCase() === 'false') {
      this.logger.log('Vendor reply auto-sync scheduler disabled via VENDOR_REPLY_SYNC_ENABLED=false');
      return;
    }
    const rawMs = Number(process.env.VENDOR_REPLY_SYNC_INTERVAL_MS || 120_000);
    const intervalMs = Number.isFinite(rawMs) && rawMs >= 30_000 ? rawMs : 120_000;

    // Kick off first sync shortly after boot, then every intervalMs (default 2 minutes).
    this.replySyncInitialTimer = setTimeout(() => {
      void this.runScheduledReplySync();
    }, 15_000);
    this.replySyncTimer = setInterval(() => {
      void this.runScheduledReplySync();
    }, intervalMs);
    this.logger.log(`Vendor reply auto-sync scheduler initialized (${Math.round(intervalMs / 1000)}s interval).`);
  }

  onModuleDestroy() {
    if (this.replySyncInitialTimer) {
      clearTimeout(this.replySyncInitialTimer);
      this.replySyncInitialTimer = null;
    }
    if (this.replySyncTimer) {
      clearInterval(this.replySyncTimer);
      this.replySyncTimer = null;
    }
  }

  private async runScheduledReplySync() {
    if (this.isSyncingReplies) return;
    this.isSyncingReplies = true;
    try {
      const res = await this.callVendorApi('/replies/sync', { method: 'POST' });
      const newCount = Number(res?.new_replies ?? res?.replies_synced ?? res?.matched ?? 0);
      if (newCount > 0) {
        this.logger.log(`Scheduled vendor reply sync completed: ${newCount} new/updated.`);
      }
      await this.syncVendorCandidatesToRepository().catch((syncErr) => {
        this.logger.warn(`Vendor-to-repository candidate sync failed: ${(syncErr as Error).message}`);
      });
    } catch (err) {
      this.logger.warn(`Scheduled vendor reply sync skipped/failed: ${(err as Error).message}`);
    } finally {
      this.isSyncingReplies = false;
    }
  }

  private get vendorApiUrl(): string {
    return (process.env.VENDOR_API_URL || 'http://127.0.0.1:8000/v1/vendor').replace(/\/+$/, '');
  }

  private get internalKey(): string {
    return String(process.env.INTERNAL_AUTOMATION_API_KEY || '').trim();
  }

  private col(name: string) {
    return this.connection.db!.collection(name);
  }

  private async nextSeq(name: string): Promise<number> {
    const res = await this.col('counters').findOneAndUpdate(
      { _id: name as any },
      { $inc: { seq: 1 } },
      { upsert: true, returnDocument: 'after' as any },
    );
    const doc = (res as any)?.value ?? res;
    return Number(doc?.seq || 1);
  }

  private stripId<T extends Record<string, any>>(doc: T | null): Omit<T, '_id'> | null {
    if (!doc) return null;
    const { _id, ...rest } = doc;
    return rest;
  }

  private async findRequirement(reqKey: string, user: any): Promise<any> {
    const key = String(reqKey || '').trim();
    const orgId = user?.orgId ? new Types.ObjectId(String(user.orgId)) : null;
    const baseFilter: Record<string, any> = { deletedAt: null };
    if (orgId) baseFilter.orgId = orgId;

    let doc: any = null;
    if (Types.ObjectId.isValid(key) && String(new Types.ObjectId(key)) === key) {
      doc = await this.reqModel.findOne({ ...baseFilter, _id: new Types.ObjectId(key) }).select('+sourceEmailBody').lean().exec();
    }
    if (!doc) {
      doc = await this.reqModel.findOne({ ...baseFilter, reqCode: key }).select('+sourceEmailBody').lean().exec();
    }
    if (!doc) {
      throw new NotFoundException(`Requirement '${key}' not found`);
    }
    return doc;
  }

  private mapRequirementToVendorReq(doc: any): Record<string, any> {
    const expMin = doc?.experienceRange?.min;
    const expMax = doc?.experienceRange?.max;
    const overallExp =
      expMin != null && expMin > 0
        ? expMax != null && expMax > 0
          ? `${expMin}-${expMax} years`
          : `${expMin}+ years`
        : '';

    const currency =
      doc?.vendorBudgetCurrency ||
      doc?.budgetRange?.currency ||
      'INR';

    return {
      job_id: String(doc.reqCode || doc._id),
      client_jd_id: String(doc.sourceClientJdId || ''),
      job_title: String(doc.title || 'Requirement'),
      skills: Array.isArray(doc.skillsRequired) ? doc.skillsRequired : [],
      mandatory_skills: Array.isArray(doc.mandatorySkills) ? doc.mandatorySkills : [],
      good_to_have_skills: Array.isArray(doc.goodToHaveSkills) ? doc.goodToHaveSkills : [],
      soft_skills: Array.isArray(doc.softSkills) ? doc.softSkills : [],
      preferred_certifications: Array.isArray(doc.preferredCertifications) ? doc.preferredCertifications : [],
      job_description: String(doc.description || doc.sourceEmailBody || ''),
      experience: overallExp,
      overall_experience: overallExp,
      relevant_experience: String(doc.relevantExperience || doc.experienceLevel || ''),
      location: String(doc.location || ''),
      work_mode: String(doc.workMode || ''),
      employment_type: String(doc.employmentType || ''),
      notice_period: String(doc.noticePeriod || ''),
      number_of_positions: doc.openings || 1,
      // STRICT: only the dedicated vendor budget is passed as vendor_budget.
      // Client budget/name/POC are passed solely so dispatch_service strips any leaks from JD bullets.
      vendor_budget: String(doc.vendorBudget || ''),
      monthly_budget: String(doc.budgetText || doc?.budgetRange?.min || ''),
      budget_currency: currency,
      client_poc: String(doc.clientEmail || ''),
      client_lead_poc: String(doc.clientEmail || ''),
      internal_poc: '',
      requirement_from: String(doc.clientName || ''),
      payload: {
        client_name: String(doc.clientName || ''),
        client_jd_id: String(doc.sourceClientJdId || ''),
        job_description: String(doc.description || ''),
        bodyText: String(doc.sourceEmailBody || doc.description || ''),
        relevant_experience: String(doc.relevantExperience || doc.experienceLevel || ''),
        qualification: String(doc.qualification || ''),
        domain: String(doc.domain || ''),
        customer_round: String(doc.customerRound || ''),
        comments_for_suppliers: String(doc.commentsForSuppliers || ''),
        good_to_have_skills: Array.isArray(doc.goodToHaveSkills) ? doc.goodToHaveSkills : [],
        preferred_certifications: Array.isArray(doc.preferredCertifications) ? doc.preferredCertifications : [],
        required_skills_bullets: Array.isArray(doc.requiredSkillsBullets) ? doc.requiredSkillsBullets : [],
      },
    };
  }

  private mapRoleForVendorApi(role: string): string {
    const r = String(role || '').trim().toLowerCase();
    if (r === 'devteam') return 'superadmin';
    if (r === 'recruiter_manager') return 'vendor_manager';
    return r;
  }

  private async callVendorApi<T = any>(
    path: string,
    options: { method?: string; body?: unknown } = {},
  ): Promise<T> {
    const url = `${this.vendorApiUrl}${path}`;
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (this.internalKey) {
      headers['X-Internal-API-Key'] = this.internalKey;
    }
    let resp: Response;
    try {
      resp = await fetch(url, {
        method: options.method || 'GET',
        headers,
        body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      });
    } catch {
      throw new ServiceUnavailableException(
        `Vendor automation API is unreachable at ${this.vendorApiUrl}. Start version_3_vendor_automation/api_server.py.`,
      );
    }
    if (!resp.ok) {
      let detail = `Vendor API error (${resp.status})`;
      try {
        const data = (await resp.json()) as any;
        detail = String(data?.detail || data?.message || detail);
      } catch {
        // ignore parse error
      }
      if (resp.status === 400) throw new BadRequestException(detail);
      if (resp.status === 403) throw new ForbiddenException(detail);
      if (resp.status === 404) throw new NotFoundException(detail);
      throw new HttpException(detail, resp.status);
    }
    return (await resp.json()) as T;
  }

  async listVendors(user: any) {
    const filter: Record<string, any> = {};
    if (user?.orgId) {
      filter.$or = [{ orgId: String(user.orgId) }, { orgId: { $exists: false } }, { orgId: null }];
    }
    const docs = await this.col('vendors').find(filter).sort({ id: 1 }).toArray();
    return docs.map((d) => this.stripId(d));
  }

  async createVendor(payload: VendorPayload, user: any) {
    const companyName = String(payload?.company_name || '').trim();
    const primaryEmail = String(payload?.primary_email || '').trim().toLowerCase();
    if (!companyName) throw new BadRequestException('Company name is required.');
    if (!primaryEmail || !primaryEmail.includes('@')) {
      throw new BadRequestException('Valid primary email is required.');
    }
    const now = new Date().toISOString();
    const id = await this.nextSeq('vendors');
    const doc = {
      id,
      orgId: user?.orgId ? String(user.orgId) : null,
      company_name: companyName,
      location: String(payload?.location || '').trim(),
      contact_name: String(payload?.contact_name || '').trim(),
      primary_email: primaryEmail,
      cc_emails: String(payload?.cc_emails || '').trim(),
      phone: String(payload?.phone || '').trim(),
      is_active: payload?.is_active === false || payload?.is_active === 0 ? 0 : 1,
      created_at: now,
      updated_at: now,
    };
    await this.col('vendors').insertOne(doc);
    return this.stripId(doc);
  }

  async updateVendor(vendorId: number, payload: Partial<VendorPayload>, user: any) {
    const existing = await this.col('vendors').findOne({ id: Number(vendorId) });
    if (!existing) throw new NotFoundException('Vendor not found.');
    const updates: Record<string, any> = { updated_at: new Date().toISOString() };
    if (payload.company_name !== undefined) {
      const name = String(payload.company_name || '').trim();
      if (!name) throw new BadRequestException('Company name is required.');
      updates.company_name = name;
    }
    if (payload.primary_email !== undefined) {
      const email = String(payload.primary_email || '').trim().toLowerCase();
      if (!email || !email.includes('@')) {
        throw new BadRequestException('Valid primary email is required.');
      }
      updates.primary_email = email;
    }
    if (payload.location !== undefined) updates.location = String(payload.location || '').trim();
    if (payload.contact_name !== undefined) updates.contact_name = String(payload.contact_name || '').trim();
    if (payload.phone !== undefined) updates.phone = String(payload.phone || '').trim();
    if (payload.cc_emails !== undefined) updates.cc_emails = String(payload.cc_emails || '').trim();
    if (payload.is_active !== undefined) {
      updates.is_active = payload.is_active === false || payload.is_active === 0 ? 0 : 1;
    }
    await this.col('vendors').updateOne({ id: Number(vendorId) }, { $set: updates });
    const updated = await this.col('vendors').findOne({ id: Number(vendorId) });
    return this.stripId(updated);
  }

  private extractBudgetNumbers(raw: unknown): number[] {
    const text = String(raw ?? '').replace(/,/g, '').trim();
    if (!text) return [];
    const matches = text.match(/\d+(?:\.\d+)?/g) || [];
    return matches.map(Number).filter((n) => Number.isFinite(n) && n >= 1000);
  }

  private checkVendorBudgetStatus(doc: any, candidateBudget?: string): { modified: boolean; reason: string | null } {
    const vb = String(candidateBudget !== undefined ? candidateBudget : doc?.vendorBudget || '').trim();
    if (!vb) {
      return {
        modified: false,
        reason: 'Modify and save the vendor budget first before forwarding to vendors.',
      };
    }
    const clientTexts = [
      doc?.budgetText,
      doc?.budget,
      doc?.budgetRange?.min > 0 ? String(doc.budgetRange.min) : '',
      doc?.budgetRange?.max > 0 ? String(doc.budgetRange.max) : '',
    ]
      .map((x) => String(x ?? '').trim())
      .filter(Boolean);

    const vbLow = vb.toLowerCase();
    const vbNums = this.extractBudgetNumbers(vb);
    for (const ct of clientTexts) {
      if (vbLow === ct.toLowerCase()) {
        return {
          modified: false,
          reason: 'Vendor budget must be different from the original client budget before forwarding.',
        };
      }
      const cNums = this.extractBudgetNumbers(ct);
      if (vbNums.length > 0 && cNums.some((cn) => vbNums.includes(cn))) {
        return {
          modified: false,
          reason: 'Vendor budget must be different from the original client budget before forwarding.',
        };
      }
    }
    return { modified: true, reason: null };
  }

  private assertVendorBudgetModified(doc: any, candidateBudget?: string): void {
    const status = this.checkVendorBudgetStatus(doc, candidateBudget);
    if (!status.modified) {
      throw new BadRequestException(status.reason || 'Modify and save the vendor budget first.');
    }
  }

  async saveVendorBudget(reqKey: string, vendorBudget: string, currency: string | undefined, user: any) {
    const doc = await this.findRequirement(reqKey, user);
    const cleanBudget = String(vendorBudget ?? '').trim();
    if (!cleanBudget) {
      throw new BadRequestException('Vendor budget value is required.');
    }
    this.assertVendorBudgetModified(doc, cleanBudget);
    const cleanCurrency = String(currency || doc?.budgetRange?.currency || 'INR').trim().toUpperCase();
    await this.reqModel
      .updateOne(
        { _id: doc._id },
        { $set: { vendorBudget: cleanBudget, vendorBudgetCurrency: cleanCurrency } },
      )
      .exec();
    return {
      ok: true,
      requirementId: String(doc._id),
      reqCode: doc.reqCode,
      vendorBudget: cleanBudget,
      vendorBudgetCurrency: cleanCurrency,
      vendorBudgetModified: true,
      vendorBudgetReason: null,
    };
  }

  async getRequirementVendorSummary(reqKey: string, user: any) {
    const { email: userEmail, isSuperAdmin } = this.assertSentMailsRole(user);
    const doc = await this.findRequirement(reqKey, user);
    const jobId = String(doc.reqCode || doc._id);

    const [vendors, rawDispatches, rawReplies] = await Promise.all([
      this.col('vendors').find({}).toArray(),
      this.col('vendor_dispatches').find({ requirement_id: jobId }).sort({ id: -1 }).toArray(),
      this.col('vendor_replies').find({ requirement_id: jobId }).sort({ id: -1 }).toArray(),
    ]);

    const vendorMap = new Map<number, any>();
    for (const v of vendors) vendorMap.set(Number(v.id), v);

    const commIds = rawDispatches.map((d) => d.comm_log_id).filter((id) => id != null);
    const commLogs = commIds.length
      ? await this.col('communication_logs').find({ id: { $in: commIds } }).toArray()
      : [];
    const commMap = new Map<number, any>();
    for (const c of commLogs) commMap.set(Number(c.id), c);

    // Both Super Admin and Recruiter Manager share the full org-wide vendor view.
    const dispatches = rawDispatches;

    const replies = rawReplies;

    const replyIds = replies.map((r) => r.id).filter((id) => id != null);
    const resumeFiles = replyIds.length
      ? await this.col('vendor_resume_files').find({ reply_id: { $in: replyIds } }).toArray()
      : [];
    const resumeByReply = new Map<number, any[]>();
    for (const rf of resumeFiles) {
      const rid = Number(rf.reply_id);
      if (!resumeByReply.has(rid)) resumeByReply.set(rid, []);
      resumeByReply.get(rid)!.push(this.stripId(rf));
    }

    const enrichedDispatches = dispatches.map((d) => {
      const v = vendorMap.get(Number(d.vendor_id));
      const c = commMap.get(Number(d.comm_log_id));
      let toEmails: string[] = [];
      let ccEmails: string[] = [];
      let bccEmails: string[] = [];
      try { toEmails = JSON.parse(c?.to_emails_json || '[]'); } catch { toEmails = []; }
      try { ccEmails = JSON.parse(c?.cc_emails_json || '[]'); } catch { ccEmails = []; }
      try { bccEmails = JSON.parse(c?.bcc_emails_json || '[]'); } catch { bccEmails = []; }
      return {
        ...this.stripId(d),
        company_name: v?.company_name || 'Vendor',
        to_emails: toEmails,
        cc_emails: ccEmails,
        bcc_emails: bccEmails,
        subject: c?.subject || '',
        status: c?.status || (d.sent_at ? 'SENT' : 'PENDING'),
        error_reason: c?.error_reason || null,
        from_email: c?.from_email || d.sent_by || '',
      };
    });

    const enrichedReplies = replies.map((r) => {
      const v = vendorMap.get(Number(r.vendor_id));
      return {
        ...this.stripId(r),
        company_name: v?.company_name || r.from_email || 'Vendor',
        attachments: resumeByReply.get(Number(r.id)) || [],
      };
    });

    const budgetStatus = this.checkVendorBudgetStatus(doc);

    return {
      requirementId: String(doc._id),
      reqCode: jobId,
      vendorBudget: doc.vendorBudget || '',
      vendorBudgetCurrency: doc.vendorBudgetCurrency || doc?.budgetRange?.currency || 'INR',
      vendorBudgetModified: budgetStatus.modified,
      vendorBudgetReason: budgetStatus.reason,
      dispatches: enrichedDispatches,
      replies: enrichedReplies,
      counts: {
        sent: enrichedDispatches.length,
        replies: enrichedReplies.length,
      },
    };
  }

  async previewDispatch(
    reqKey: string,
    body: { vendorIds: number[]; overrides?: Record<string, any> },
    user: any,
  ) {
    const doc = await this.findRequirement(reqKey, user);
    this.assertVendorBudgetModified(doc);
    const vendorIds = (body?.vendorIds || []).map((id) => Number(id)).filter((id) => !Number.isNaN(id));
    if (!vendorIds.length) throw new BadRequestException('Select at least one active vendor.');
    const vendors = (
      await this.col('vendors').find({ id: { $in: vendorIds } }).sort({ id: 1 }).toArray()
    ).map((v) => this.stripId(v));

    return this.callVendorApi('/dispatch/preview', {
      method: 'POST',
      body: {
        req: this.mapRequirementToVendorReq(doc),
        vendors,
        user_email: user.email,
        user_role: this.mapRoleForVendorApi(user.role),
        overrides: body.overrides || null,
      },
    });
  }

  async sendDispatch(
    reqKey: string,
    body: { vendorIds: number[]; overrides?: Record<string, any> },
    user: any,
  ) {
    const doc = await this.findRequirement(reqKey, user);
    this.assertVendorBudgetModified(doc);
    const vendorIds = (body?.vendorIds || []).map((id) => Number(id)).filter((id) => !Number.isNaN(id));
    if (!vendorIds.length) throw new BadRequestException('Select at least one active vendor.');
    const vendors = (
      await this.col('vendors').find({ id: { $in: vendorIds } }).sort({ id: 1 }).toArray()
    ).map((v) => this.stripId(v));

    return this.callVendorApi('/dispatch/send', {
      method: 'POST',
      body: {
        req: this.mapRequirementToVendorReq(doc),
        vendors,
        user_email: user.email,
        user_role: this.mapRoleForVendorApi(user.role),
        overrides: body.overrides || null,
      },
    });
  }

  private escapeRegex(raw: string): string {
    return raw.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  private assertSentMailsRole(user: any): { role: string; email: string; isSuperAdmin: boolean } {
    const role = String(user?.role || '').trim().toLowerCase();
    const email = String(user?.email || '').trim().toLowerCase();
    if (role !== 'superadmin' && role !== 'recruiter_manager') {
      throw new ForbiddenException('Sent Mails is restricted to Super Admin and Recruiter Manager.');
    }
    return { role, email, isSuperAdmin: role === 'superadmin' };
  }

  async listSentMails(
    query: {
      search?: string;
      status?: string;
      vendorId?: string;
      fromEmail?: string;
      dateFrom?: string;
      dateTo?: string;
      page?: string;
      limit?: string;
    },
    user: any,
  ) {
    const { email: userEmail, isSuperAdmin } = this.assertSentMailsRole(user);

    const page = Math.max(1, Number(query?.page) || 1);
    const limit = Math.min(100, Math.max(1, Number(query?.limit) || 25));

    // Both Super Admin and Recruiter Manager see ALL org vendor dispatches and replies.
    const scopeFilter: Record<string, any> = {};

    // Fetch all scoped communication_logs (counts + filter metadata) then apply optional filters.
    const allScopedLogs = await this.col('communication_logs')
      .find(scopeFilter)
      .sort({ id: -1 })
      .toArray();

    const commIds = allScopedLogs.map((l) => l.id).filter((id) => id != null);
    const [allVendors, dispatches, allReplies, allUsers] = await Promise.all([
      this.col('vendors').find({}).sort({ company_name: 1 }).toArray(),
      commIds.length
        ? this.col('vendor_dispatches').find({ comm_log_id: { $in: commIds } }).toArray()
        : Promise.resolve([]),
      this.col('vendor_replies').find({}).toArray(),
      this.col('users').find({ deletedAt: null }, { projection: { name: 1, email: 1, role: 1 } }).toArray(),
    ]);

    const formatSenderRole = (rawRole?: string): string => {
      const r = String(rawRole || '').trim().toLowerCase();
      if (r === 'superadmin') return 'Super Admin';
      if (r === 'devteam') return 'Dev Team';
      if (r === 'admin') return 'Admin';
      if (r === 'lead') return 'Team Lead';
      if (r === 'recruiter_manager') return 'Recruiter Manager';
      if (r === 'recruiter') return 'Recruiter';
      return r ? r.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase()) : '';
    };
    const userByEmail = new Map<string, { name: string; role: string }>();
    for (const u of allUsers) {
      const ue = String(u.email || '').trim().toLowerCase();
      if (ue) {
        userByEmail.set(ue, {
          name: String(u.name || '').trim(),
          role: formatSenderRole(u.role),
        });
      }
    }

    const vendorMap = new Map<number, any>();
    for (const v of allVendors) vendorMap.set(Number(v.id), v);

    const dispatchByComm = new Map<number, any>();
    for (const d of dispatches) dispatchByComm.set(Number(d.comm_log_id), d);

    // Fetch matching requirement titles for linking back to Requirement Detail
    const reqCodes = Array.from(
      new Set(
        allScopedLogs
          .map((l) => String(l.requirement_id || dispatchByComm.get(Number(l.id))?.requirement_id || '').trim())
          .filter(Boolean),
      ),
    );
    const reqFilter: Record<string, any> = { reqCode: { $in: reqCodes } };
    if (user?.orgId && Types.ObjectId.isValid(String(user.orgId))) {
      reqFilter.orgId = new Types.ObjectId(String(user.orgId));
    }
    const reqDocs = reqCodes.length
      ? await this.reqModel.find(reqFilter).select({ _id: 1, reqCode: 1, title: 1, vendorBudget: 1, vendorBudgetCurrency: 1 }).lean().exec()
      : [];
    const reqByCode = new Map<string, any>();
    for (const r of reqDocs) reqByCode.set(String((r as any).reqCode), r);

    // Count replies per conversation_id and per (requirement_id|vendor_id)
    const replyByConv = new Map<string, number>();
    const replyByReqVendor = new Map<string, number>();
    for (const rep of allReplies) {
      if (rep.conversation_id) {
        const ck = String(rep.conversation_id);
        replyByConv.set(ck, (replyByConv.get(ck) || 0) + 1);
      }
      if (rep.requirement_id && rep.vendor_id != null) {
        const rvk = `${String(rep.requirement_id)}|${Number(rep.vendor_id)}`;
        replyByReqVendor.set(rvk, (replyByReqVendor.get(rvk) || 0) + 1);
      }
    }

    const parseEmails = (raw: unknown): string[] => {
      if (Array.isArray(raw)) return raw.map((x) => String(x).trim()).filter(Boolean);
      try {
        const parsed = JSON.parse(String(raw || '[]'));
        return Array.isArray(parsed) ? parsed.map((x) => String(x).trim()).filter(Boolean) : [];
      } catch {
        return [];
      }
    };

    const parseJsonObj = (raw: unknown): Record<string, any> | null => {
      if (!raw) return null;
      if (typeof raw === 'object') return raw as Record<string, any>;
      try {
        const parsed = JSON.parse(String(raw));
        return parsed && typeof parsed === 'object' ? parsed : null;
      } catch {
        return null;
      }
    };

    const enriched = allScopedLogs.map((c) => {
      const disp = dispatchByComm.get(Number(c.id));
      const vid = Number(c.vendor_id ?? disp?.vendor_id);
      const vendor = Number.isFinite(vid) ? vendorMap.get(vid) : undefined;
      const reqCode = String(c.requirement_id || disp?.requirement_id || '').trim();
      const reqDoc = reqByCode.get(reqCode);
      const convId = String(c.conversation_id || disp?.conversation_id || '').trim();
      const repliesCount =
        (convId && replyByConv.get(convId)) ||
        (reqCode && Number.isFinite(vid) ? replyByReqVendor.get(`${reqCode}|${vid}`) || 0 : 0);

      const fromEmailVal = String(c.from_email || disp?.sent_by || '');
      const sentByVal = String(c.sent_by || disp?.sent_by || c.from_email || '');
      const senderUser =
        userByEmail.get(sentByVal.trim().toLowerCase()) ||
        userByEmail.get(fromEmailVal.trim().toLowerCase());
      const fallbackName = sentByVal.includes('@') ? sentByVal.split('@')[0] : sentByVal;

      const status = String(c.status || (c.sent_at ? 'SENT' : 'PENDING')).toUpperCase();
      return {
        comm_log_id: Number(c.id),
        dispatch_id: disp ? Number(disp.id) : null,
        requirement_id: reqDoc ? String(reqDoc._id) : null,
        req_code: reqCode,
        job_title: reqDoc?.title || parseJsonObj(disp?.jd_snapshot_json)?.job_title || '',
        vendor_id: Number.isFinite(vid) ? vid : null,
        company_name: vendor?.company_name || 'Vendor',
        vendor_location: vendor?.location || '',
        from_email: fromEmailVal,
        sent_by: sentByVal,
        sent_by_name: senderUser?.name || fallbackName || '',
        sent_by_role: senderUser?.role || '',
        to_emails: parseEmails(c.to_emails_json),
        cc_emails: parseEmails(c.cc_emails_json),
        bcc_emails: parseEmails(c.bcc_emails_json),
        subject: String(c.subject || ''),
        body_html: String(c.body_html || ''),
        vendor_budget_snapshot: String(disp?.vendor_budget_snapshot || ''),
        jd_snapshot: parseJsonObj(disp?.jd_snapshot_json),
        status,
        error_reason: c.error_reason || null,
        conversation_id: convId || null,
        subject_tag: disp?.subject_tag || null,
        replies_count: repliesCount,
        sent_at: c.sent_at || disp?.sent_at || null,
        created_at: c.created_at || disp?.created_at || null,
        updated_at: c.updated_at || null,
      };
    });

    // Summary counts over the user's entire scope
    const counts = { total: enriched.length, sent: 0, failed: 0, pending: 0 };
    const senderSet = new Set<string>();
    const vendorIdSet = new Set<number>();
    for (const item of enriched) {
      if (item.status === 'SENT') counts.sent += 1;
      else if (item.status === 'FAILED') counts.failed += 1;
      else counts.pending += 1;
      if (item.from_email) senderSet.add(item.from_email.toLowerCase());
      if (item.vendor_id != null) vendorIdSet.add(item.vendor_id);
    }

    // Apply optional query filters (after scoping)
    const statusFilter = String(query?.status || '').trim().toUpperCase();
    const vendorIdFilter = query?.vendorId && !Number.isNaN(Number(query.vendorId)) ? Number(query.vendorId) : null;
    const fromEmailFilter = String(query?.fromEmail || '').trim().toLowerCase();
    const searchLow = String(query?.search || '').trim().toLowerCase();
    const dateFromMs = query?.dateFrom ? Date.parse(`${query.dateFrom}T00:00:00Z`) : NaN;
    const dateToMs = query?.dateTo ? Date.parse(`${query.dateTo}T23:59:59.999Z`) : NaN;

    const filtered = enriched.filter((item) => {
      if (statusFilter && statusFilter !== 'ALL' && item.status !== statusFilter) return false;
      if (vendorIdFilter != null && item.vendor_id !== vendorIdFilter) return false;
      if (fromEmailFilter && item.from_email.toLowerCase() !== fromEmailFilter && item.sent_by.toLowerCase() !== fromEmailFilter) {
        return false;
      }
      if (!Number.isNaN(dateFromMs) || !Number.isNaN(dateToMs)) {
        const ts = Date.parse(String(item.sent_at || item.created_at || ''));
        if (Number.isNaN(ts)) return false;
        if (!Number.isNaN(dateFromMs) && ts < dateFromMs) return false;
        if (!Number.isNaN(dateToMs) && ts > dateToMs) return false;
      }
      if (searchLow) {
        const hay = [
          item.req_code,
          item.job_title,
          item.company_name,
          item.sent_by_name,
          item.sent_by_role,
          item.from_email,
          item.subject,
          ...item.to_emails,
          ...item.cc_emails,
          ...item.bcc_emails,
        ]
          .join(' ')
          .toLowerCase();
        if (!hay.includes(searchLow)) return false;
      }
      return true;
    });

    const start = (page - 1) * limit;
    const items = filtered.slice(start, start + limit);

    return {
      items,
      total: filtered.length,
      page,
      limit,
      counts,
      senders: Array.from(senderSet).sort(),
      vendors: allVendors
        .filter((v) => vendorIdSet.has(Number(v.id)))
        .map((v) => ({ id: Number(v.id), company_name: String(v.company_name || 'Vendor') })),
      isSuperAdmin,
    };
  }

  async retryDispatch(commLogId: number, user: any) {
    const role = String(user?.role || '').trim().toLowerCase();
    if (role !== 'superadmin' && role !== 'recruiter_manager') {
      throw new ForbiddenException('Only Super Admin and Recruiter Manager can retry vendor dispatches.');
    }
    return this.callVendorApi('/dispatch/retry', {
      method: 'POST',
      body: {
        comm_log_id: Number(commLogId),
        user_email: user.email,
        user_role: this.mapRoleForVendorApi(user.role),
      },
    });
  }

  async syncReplies() {
    if (this.isSyncingReplies) {
      return { ok: true, skipped: true, message: 'Vendor reply sync is already running.' };
    }
    this.isSyncingReplies = true;
    try {
      const res = await this.callVendorApi('/replies/sync', { method: 'POST' });
      const repoSync = await this.syncVendorCandidatesToRepository().catch((syncErr) => {
        this.logger.warn(`Vendor-to-repository candidate sync failed: ${(syncErr as Error).message}`);
        return null;
      });
      return repoSync ? { ...res, repository_sync: repoSync } : res;
    } finally {
      this.isSyncingReplies = false;
    }
  }

  private get vendorResumeRoot(): string {
    return process.env.VENDOR_RESUME_STORAGE_DIR
      ? path.resolve(process.env.VENDOR_RESUME_STORAGE_DIR)
      : path.resolve(process.cwd(), '..', 'python-api', 'services', 'vendor_automation', 'data', 'resumes');
  }

  private resolveVendorResumePath(rawStoredPath?: string | null, originalFilename?: string | null, sha256?: string | null): string | null {
    const root = this.vendorResumeRoot;
    if (rawStoredPath) {
      const abs = path.resolve(String(rawStoredPath));
      const rel = path.relative(root, abs);
      if (!rel.startsWith('..') && !path.isAbsolute(rel) && fs.existsSync(abs) && fs.statSync(abs).isFile()) {
        return abs;
      }
      const base = path.basename(String(rawStoredPath).replace(/\\/g, '/'));
      const candidate = path.join(root, base);
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
        return candidate;
      }
    }
    if (sha256 && originalFilename) {
      const ext = path.extname(String(originalFilename)).toLowerCase();
      const byHash = path.join(root, `${sha256}${ext}`);
      if (fs.existsSync(byHash) && fs.statSync(byHash).isFile()) {
        return byHash;
      }
    }
    if (originalFilename) {
      const byName = path.join(root, path.basename(String(originalFilename)));
      if (fs.existsSync(byName) && fs.statSync(byName).isFile()) {
        return byName;
      }
    }
    return null;
  }

  private async nextPortalCandidateId(orgId: Types.ObjectId): Promise<string> {
    const counters = this.col('counters');
    const counterKey = `candidateId:${orgId.toString()}`;
    const existing = await counters.findOne({ _id: counterKey as any });
    if (!existing) {
      const rows = await this.candidateModel
        .find({ orgId, deletedAt: null })
        .select('candidateId')
        .lean()
        .exec();
      let maxSeq = 0;
      for (const row of rows as Array<{ candidateId?: string }>) {
        const m = String(row.candidateId || '').match(/(\d+)$/);
        if (m) {
          const n = parseInt(m[1], 10);
          if (Number.isFinite(n) && n > maxSeq) maxSeq = n;
        }
      }
      await counters.updateOne(
        { _id: counterKey as any },
        { $setOnInsert: { seq: maxSeq } },
        { upsert: true },
      );
    }
    const res = await counters.findOneAndUpdate(
      { _id: counterKey as any },
      { $inc: { seq: 1 } },
      { upsert: true, returnDocument: 'after' as any },
    );
    const doc = (res as any)?.value ?? res;
    return String(Number(doc?.seq || 1));
  }

  private parseVendorSkills(raw: any): string[] {
    if (Array.isArray(raw)) return raw.map((x) => String(x).trim()).filter(Boolean).slice(0, 60);
    if (typeof raw === 'string' && raw.trim()) {
      try {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) return parsed.map((x) => String(x).trim()).filter(Boolean).slice(0, 60);
      } catch {
        return raw.split(/[,;\n|]/).map((s) => s.trim()).filter(Boolean).slice(0, 60);
      }
    }
    return [];
  }

  private last10Digits(phone?: string | null): string {
    const digits = String(phone || '').replace(/\D/g, '');
    return digits.length >= 10 ? digits.slice(-10) : digits;
  }

  /**
   * Idempotently syncs parsed vendor candidates (numeric `id`, no `orgId`) into
   * the portal Candidate Repository (`orgId`, `deletedAt: null`) using 3-layer
   * dedup: SHA-256 file hash -> normalized email -> last-10-digit phone.
   * Existing candidates are NEVER duplicated; only a reference note + vendorRefs
   * link is added once per replyId.
   */
  async syncVendorCandidatesToRepository(): Promise<{
    checked: number;
    created: number;
    linked: number;
    alreadySynced: number;
    skipped: number;
  }> {
    const stats = { checked: 0, created: 0, linked: 0, alreadySynced: 0, skipped: 0 };

    const vendorCandidates = await this.col('candidates')
      .find({ id: { $exists: true, $type: 'number' } })
      .sort({ id: 1 })
      .toArray();
    if (!vendorCandidates.length) return stats;

    // Build lookup maps using exact vendor pipeline join collections:
    // candidates.id -> requirement_candidates.candidate_id -> requirement_candidate_sources.requirement_candidate_id -> vendor_resume_files.id
    const [reqLinks, reqSources, vendors, resumeFiles] = await Promise.all([
      this.col('requirement_candidates').find({}).sort({ id: 1 }).toArray(),
      this.col('requirement_candidate_sources').find({}).sort({ id: -1 }).toArray(),
      this.col('vendors').find({}).toArray(),
      this.col('vendor_resume_files').find({}).sort({ id: -1 }).toArray(),
    ]);
    const vendorMap = new Map<number, string>();
    for (const v of vendors) vendorMap.set(Number(v.id), String(v.company_name || 'Vendor'));

    const rcByCand = new Map<number, any>();
    for (const rc of reqLinks) {
      const cid = Number(rc.candidate_id);
      if (!rcByCand.has(cid)) rcByCand.set(cid, rc);
    }

    const rcsByRcId = new Map<number, any>();
    for (const rcs of reqSources) {
      const rcid = Number(rcs.requirement_candidate_id);
      if (Number.isFinite(rcid) && !rcsByRcId.has(rcid)) rcsByRcId.set(rcid, rcs);
    }

    const rfById = new Map<number, any>();
    for (const rf of resumeFiles) {
      if (rf.id != null) rfById.set(Number(rf.id), rf);
    }

    // Resolve default org from existing requirements or first organization doc (no hardcoded orgId).
    const firstOrg = await this.col('organizations').findOne({}, { projection: { _id: 1 } });
    const defaultOrgId = firstOrg?._id ? new Types.ObjectId(String(firstOrg._id)) : null;

    // Cache one uploader user per orgId for filesService.uploadFile.
    const uploaderByOrg = new Map<string, Types.ObjectId>();
    const getUploader = async (orgId: Types.ObjectId): Promise<Types.ObjectId | null> => {
      const key = orgId.toString();
      if (uploaderByOrg.has(key)) return uploaderByOrg.get(key)!;
      const usr = await this.col('users').findOne(
        { orgId, role: { $in: ['superadmin', 'recruiter_manager', 'admin'] }, deletedAt: null },
        { projection: { _id: 1 } },
      );
      if (!usr?._id) return null;
      const uid = new Types.ObjectId(String(usr._id));
      uploaderByOrg.set(key, uid);
      return uid;
    };

    for (const vc of vendorCandidates) {
      stats.checked += 1;
      const vcId = Number(vc.id);
      const rc = rcByCand.get(vcId);
      const rcs = rc?.id != null ? rcsByRcId.get(Number(rc.id)) : undefined;
      const rf = rcs?.attachment_id != null ? rfById.get(Number(rcs.attachment_id)) : undefined;
      const reqCode = String(rc?.requirement_id || rf?.requirement_id || '').trim();
      const vendorId = rf?.vendor_id != null ? Number(rf.vendor_id) : null;
      const vendorName =
        (vendorId != null && vendorMap.get(vendorId)) ||
        String(rc?.source_label || '').trim() ||
        'Vendor';
      const replyId = rf?.reply_id != null ? Number(rf.reply_id) : null;

      // Resolve org from matching requirement, fallback to active organization.
      let orgId = defaultOrgId;
      if (reqCode) {
        const reqDoc = await this.reqModel
          .findOne({ reqCode, deletedAt: null })
          .select('orgId')
          .lean()
          .exec();
        if (reqDoc?.orgId) orgId = new Types.ObjectId(String(reqDoc.orgId));
      }
      if (!orgId) {
        stats.skipped += 1;
        continue;
      }

      // Resolve resume file metadata + disk path if available.
      const origFilename = String(rf?.original_filename || '').trim() || null;
      const diskPath = this.resolveVendorResumePath(
        rf?.stored_path,
        origFilename,
        rf?.sha256 || rf?.file_hash,
      );
      let fileBuffer: Buffer | null = null;
      let fileSha256: string | null = null;
      if (diskPath) {
        try {
          fileBuffer = fs.readFileSync(diskPath);
          fileSha256 = crypto.createHash('sha256').update(fileBuffer).digest('hex');
        } catch {
          fileBuffer = null;
          fileSha256 = null;
        }
      }

      const fullName = String(vc.full_name || vc.name || '').trim();
      const emailNorm = String(vc.email_normalized || vc.email || '').trim().toLowerCase();
      const phoneRaw = String(vc.phone_e164 || vc.phone || '').trim();
      const phone10 = this.last10Digits(phoneRaw);

      if (!fullName && !emailNorm && !phone10) {
        stats.skipped += 1;
        continue;
      }

      // 3-layer dedup strictly against portal candidates (orgId present, deletedAt: null).
      let existingPortal: any = null;
      let matchedBy: 'sha256' | 'email' | 'phone' | null = null;

      // 1) SHA-256 file hash
      if (fileSha256) {
        const meta = await this.col('file_metadata').findOne(
          { orgId, checksumSha256: fileSha256, deletedAt: null },
          { projection: { _id: 1 } },
        );
        if (meta?._id) {
          existingPortal = await this.candidateModel
            .findOne({ orgId, deletedAt: null, resumeFileId: meta._id })
            .exec();
          if (existingPortal) matchedBy = 'sha256';
        }
      }

      // 2) Normalized email
      if (!existingPortal && emailNorm) {
        existingPortal = await this.candidateModel
          .findOne({ orgId, deletedAt: null, email: emailNorm })
          .exec();
        if (existingPortal) matchedBy = 'email';
      }

      // 3) Last 10 digits of phone (ignores +91, spaces, dashes)
      if (!existingPortal && phone10 && phone10.length === 10) {
        const portalRows = await this.candidateModel
          .find({ orgId, deletedAt: null, phone: { $exists: true, $nin: ['', null] } })
          .select('_id candidateId name email phone notes legacy resumeFileId')
          .exec();
        for (const p of portalRows) {
          if (this.last10Digits((p as any).phone) === phone10) {
            existingPortal = p;
            matchedBy = 'phone';
            break;
          }
        }
      }

      const refKey = replyId != null ? `reply:${replyId}` : `vc:${vcId}:${reqCode}`;
      const refEntry = {
        refKey,
        vendorCandidateId: vcId,
        replyId,
        requirementId: reqCode || null,
        vendorName,
        matchedBy: matchedBy || 'new',
        linkedAt: new Date().toISOString(),
      };
      const noteTag = `Vendor Ref: CAND-${vcId}${reqCode ? `, Req ${reqCode}` : ''}`;

      if (existingPortal) {
        const legacy = existingPortal.legacy && typeof existingPortal.legacy === 'object'
          ? { ...existingPortal.legacy }
          : {};
        const refs: any[] = Array.isArray(legacy.vendorRefs) ? [...legacy.vendorRefs] : [];
        const alreadyLinked = refs.some((r) => r?.refKey === refKey);
        if (alreadyLinked) {
          // Ensure vendor candidate back-pointer is set even if already linked.
          if (String(vc.portalCandidateId || '') !== String(existingPortal._id)) {
            await this.col('candidates').updateOne(
              { id: vcId },
              { $set: { portalCandidateId: String(existingPortal._id), portalCandidateCode: String(existingPortal.candidateId || '') } },
            );
          }
          stats.alreadySynced += 1;
          continue;
        }
        refs.push(refEntry);
        legacy.vendorRefs = refs;
        const extraNote = `Also received from Vendor Reply (${vendorName}, ${noteTag}). Matched by ${matchedBy}.`;
        const currentNotes = String(existingPortal.notes || '').trim();
        const nextNotes = currentNotes.includes(noteTag)
          ? currentNotes
          : (currentNotes ? `${currentNotes}\n${extraNote}` : extraNote);

        await this.candidateModel.updateOne(
          { _id: existingPortal._id },
          { $set: { notes: nextNotes, legacy } },
        );
        await this.col('candidates').updateOne(
          { id: vcId },
          { $set: { portalCandidateId: String(existingPortal._id), portalCandidateCode: String(existingPortal.candidateId || '') } },
        );
        stats.linked += 1;
        continue;
      }

      // Brand new candidate -> upload resume once (SHA-256 deduplicated) and create portal candidate.
      let resumeFileId: Types.ObjectId | null = null;
      const uploaderId = await getUploader(orgId);
      if (fileBuffer && origFilename && uploaderId) {
        try {
          const uploaded = await this.filesService.uploadFile(
            { id: String(uploaderId), orgId: String(orgId) },
            {
              buffer: fileBuffer,
              originalname: origFilename,
              mimetype: String(rf?.content_type || rf?.mime_type || (origFilename.toLowerCase().endsWith('.docx')
                ? 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
                : origFilename.toLowerCase().endsWith('.doc')
                  ? 'application/msword'
                  : 'application/pdf')),
              size: fileBuffer.length,
            },
          );
          if (uploaded?.id && Types.ObjectId.isValid(String(uploaded.id))) {
            resumeFileId = new Types.ObjectId(String(uploaded.id));
          }
        } catch (err) {
          this.logger.warn(`Could not store vendor resume for ${fullName}: ${(err as Error).message}`);
        }
      }

      const candidateId = await this.nextPortalCandidateId(orgId);
      const skills = this.parseVendorSkills(vc.skills);
      const expYears = typeof vc.total_experience_years === 'number' && Number.isFinite(vc.total_experience_years)
        ? Math.max(0, vc.total_experience_years)
        : 0;
      const created = await this.candidateModel.create({
        orgId,
        candidateId,
        name: fullName || origFilename?.replace(/\.[^.]+$/, '') || `Vendor Candidate ${vcId}`,
        email: emailNorm || '',
        phone: phoneRaw || '',
        currentCompany: String(vc.current_company || '').trim() || null,
        qualification: String(vc.education || '').trim() || null,
        totalExperienceYears: expYears,
        relevantExperienceYears: expYears,
        currentLocation: String(vc.location || '').trim() || null,
        skills,
        resumeFileId,
        resumeFileName: origFilename || null,
        sourcedByRecruiterId: uploaderId || undefined,
        status: 'Parsed',
        notes: `Auto-imported from Vendor Reply (${vendorName}, ${noteTag}).`,
        legacy: {
          sourcePlatform: 'VENDOR_REPLY',
          vendorRefs: [refEntry],
          importedAt: new Date().toISOString(),
        },
        deletedAt: null,
      });

      await this.col('candidates').updateOne(
        { id: vcId },
        { $set: { portalCandidateId: String(created._id), portalCandidateCode: String(created.candidateId || candidateId) } },
      );
      stats.created += 1;
    }

    if (stats.created > 0 || stats.linked > 0) {
      this.logger.log(
        `Vendor-to-repo sync: checked=${stats.checked}, created=${stats.created}, linked=${stats.linked}, alreadySynced=${stats.alreadySynced}, skipped=${stats.skipped}`,
      );
    }
    return stats;
  }

  async listReviewCandidates(reqKey: string, user: any) {
    const doc = await this.findRequirement(reqKey, user);
    const jobId = String(doc.reqCode || doc._id);
    return this.callVendorApi(`/requirements/${encodeURIComponent(jobId)}/candidates`);
  }

  async editCandidate(rcId: number, updates: Record<string, any>, user: any) {
    return this.callVendorApi(`/candidates/${Number(rcId)}`, {
      method: 'PATCH',
      body: {
        updates,
        actor_email: user.email,
        actor_role: this.mapRoleForVendorApi(user.role),
      },
    });
  }

  async confirmCandidate(rcId: number, user: any) {
    return this.callVendorApi(`/candidates/${Number(rcId)}/confirm`, {
      method: 'POST',
      body: { actor_email: user.email, actor_role: this.mapRoleForVendorApi(user.role) },
    });
  }

  async rejectCandidate(rcId: number, reason: string, user: any) {
    return this.callVendorApi(`/candidates/${Number(rcId)}/reject`, {
      method: 'POST',
      body: {
        reason,
        actor_email: user.email,
        actor_role: this.mapRoleForVendorApi(user.role),
      },
    });
  }

  async resolveDuplicate(rcId: number, decision: 'merge' | 'different', user: any) {
    return this.callVendorApi(`/candidates/${Number(rcId)}/duplicate`, {
      method: 'POST',
      body: {
        decision,
        actor_email: user.email,
        actor_role: this.mapRoleForVendorApi(user.role),
      },
    });
  }

  async manualEntry(resumeId: number, fields: Record<string, any>, user: any) {
    return this.callVendorApi(`/resumes/${Number(resumeId)}/manual-entry`, {
      method: 'POST',
      body: {
        fields,
        actor_email: user.email,
        actor_role: this.mapRoleForVendorApi(user.role),
      },
    });
  }

  async fetchResumeDownload(attachmentId: number): Promise<Response> {
    const url = `${this.vendorApiUrl}/resumes/${Number(attachmentId)}/download`;
    const headers: Record<string, string> = {};
    if (this.internalKey) headers['X-Internal-API-Key'] = this.internalKey;
    let resp: Response;
    try {
      resp = await fetch(url, { headers });
    } catch {
      throw new ServiceUnavailableException(
        `Vendor automation API is unreachable at ${this.vendorApiUrl}.`,
      );
    }
    if (!resp.ok) {
      throw new HttpException(`Resume download failed (${resp.status})`, resp.status);
    }
    return resp;
  }
}
