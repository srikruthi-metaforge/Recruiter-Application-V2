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
import { Requirement, RequirementDocument } from '../requirements/schemas/requirement.schema';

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

    // Super Admin sees ALL; Recruiter Manager sees ONLY their own dispatches and replies to them.
    const dispatches = isSuperAdmin
      ? rawDispatches
      : rawDispatches.filter((d) => {
          const c = commMap.get(Number(d.comm_log_id));
          const fromE = String(c?.from_email || d.sent_by || '').trim().toLowerCase();
          const byE = String(d.sent_by || c?.sent_by || '').trim().toLowerCase();
          return Boolean(userEmail) && (fromE === userEmail || byE === userEmail);
        });

    const allowedDispatchIds = new Set(dispatches.map((d) => Number(d.id)));
    const allowedConvIds = new Set(
      dispatches
        .map((d) => String(d.conversation_id || commMap.get(Number(d.comm_log_id))?.conversation_id || '').trim())
        .filter(Boolean),
    );
    const replies = isSuperAdmin
      ? rawReplies
      : rawReplies.filter((r) => {
          if (r.dispatch_id != null && allowedDispatchIds.has(Number(r.dispatch_id))) return true;
          if (r.conversation_id && allowedConvIds.has(String(r.conversation_id).trim())) return true;
          return false;
        });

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

    // Base scope filter: superadmin sees ALL; recruiter_manager sees ONLY own mails (server-enforced).
    const scopeFilter: Record<string, any> = {};
    if (!isSuperAdmin) {
      if (!userEmail) {
        return {
          items: [],
          total: 0,
          page,
          limit,
          counts: { total: 0, sent: 0, failed: 0, pending: 0 },
          senders: [],
          vendors: [],
          isSuperAdmin: false,
        };
      }
      const rx = new RegExp(`^${this.escapeRegex(userEmail)}$`, 'i');
      scopeFilter.$or = [{ from_email: rx }, { sent_by: rx }];
    }

    // Fetch all scoped communication_logs (counts + filter metadata) then apply optional filters.
    const allScopedLogs = await this.col('communication_logs')
      .find(scopeFilter)
      .sort({ id: -1 })
      .toArray();

    const commIds = allScopedLogs.map((l) => l.id).filter((id) => id != null);
    const [allVendors, dispatches, allReplies] = await Promise.all([
      this.col('vendors').find({}).sort({ company_name: 1 }).toArray(),
      commIds.length
        ? this.col('vendor_dispatches').find({ comm_log_id: { $in: commIds } }).toArray()
        : Promise.resolve([]),
      this.col('vendor_replies').find({}).toArray(),
    ]);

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
        from_email: String(c.from_email || disp?.sent_by || ''),
        sent_by: String(c.sent_by || disp?.sent_by || c.from_email || ''),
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
    const fromEmailFilter = isSuperAdmin ? String(query?.fromEmail || '').trim().toLowerCase() : '';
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
      senders: isSuperAdmin ? Array.from(senderSet).sort() : [userEmail].filter(Boolean),
      vendors: allVendors
        .filter((v) => vendorIdSet.has(Number(v.id)))
        .map((v) => ({ id: Number(v.id), company_name: String(v.company_name || 'Vendor') })),
      isSuperAdmin,
    };
  }

  async retryDispatch(commLogId: number, user: any) {
    const role = String(user?.role || '').trim().toLowerCase();
    const userEmail = String(user?.email || '').trim().toLowerCase();
    if (role !== 'superadmin') {
      const log = await this.col('communication_logs').findOne({ id: Number(commLogId) });
      if (!log) throw new NotFoundException('Sent mail record not found.');
      const ownerFrom = String(log.from_email || '').trim().toLowerCase();
      const ownerBy = String(log.sent_by || '').trim().toLowerCase();
      if (userEmail !== ownerFrom && userEmail !== ownerBy) {
        throw new ForbiddenException('You can only retry mails that you sent.');
      }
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
      return await this.callVendorApi('/replies/sync', { method: 'POST' });
    } finally {
      this.isSyncingReplies = false;
    }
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
