import {
  BadRequestException,
  ForbiddenException,
  HttpException,
  Injectable,
  NotFoundException,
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
export class VendorsService {
  constructor(
    @InjectConnection() private readonly connection: Connection,
    @InjectModel(Requirement.name) private readonly reqModel: Model<RequirementDocument>,
  ) {}

  private get vendorApiUrl(): string {
    return (process.env.VENDOR_API_URL || 'http://127.0.0.1:8002').replace(/\/+$/, '');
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
      doc = await this.reqModel.findOne({ ...baseFilter, _id: new Types.ObjectId(key) }).lean().exec();
    }
    if (!doc) {
      doc = await this.reqModel.findOne({ ...baseFilter, reqCode: key }).lean().exec();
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
      good_to_have_skills: [],
      soft_skills: [],
      job_description: String(doc.description || ''),
      experience: overallExp,
      overall_experience: overallExp,
      relevant_experience: String(doc.experienceLevel || ''),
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
        relevant_experience: String(doc.experienceLevel || ''),
      },
    };
  }

  private mapRoleForVendorApi(role: string): string {
    const r = String(role || '').trim().toLowerCase();
    if (r === 'devteam') return 'superadmin';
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

  async saveVendorBudget(reqKey: string, vendorBudget: string, currency: string | undefined, user: any) {
    const doc = await this.findRequirement(reqKey, user);
    const cleanBudget = String(vendorBudget ?? '').trim();
    if (!cleanBudget) {
      throw new BadRequestException('Vendor budget value is required.');
    }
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
    };
  }

  async getRequirementVendorSummary(reqKey: string, user: any) {
    const doc = await this.findRequirement(reqKey, user);
    const jobId = String(doc.reqCode || doc._id);

    const [vendors, dispatches, replies] = await Promise.all([
      this.col('vendors').find({}).toArray(),
      this.col('vendor_dispatches').find({ requirement_id: jobId }).sort({ id: -1 }).toArray(),
      this.col('vendor_replies').find({ requirement_id: jobId }).sort({ id: -1 }).toArray(),
    ]);

    const vendorMap = new Map<number, any>();
    for (const v of vendors) vendorMap.set(Number(v.id), v);

    const commIds = dispatches.map((d) => d.comm_log_id).filter((id) => id != null);
    const commLogs = commIds.length
      ? await this.col('communication_logs').find({ id: { $in: commIds } }).toArray()
      : [];
    const commMap = new Map<number, any>();
    for (const c of commLogs) commMap.set(Number(c.id), c);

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

    return {
      requirementId: String(doc._id),
      reqCode: jobId,
      vendorBudget: doc.vendorBudget || '',
      vendorBudgetCurrency: doc.vendorBudgetCurrency || doc?.budgetRange?.currency || 'INR',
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

  async retryDispatch(commLogId: number, user: any) {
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
    return this.callVendorApi('/replies/sync', { method: 'POST' });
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
