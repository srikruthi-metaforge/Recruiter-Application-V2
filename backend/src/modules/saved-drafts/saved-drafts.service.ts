import {
  BadRequestException,
  ForbiddenException,
  Injectable,
  NotFoundException,
} from '@nestjs/common';
import { InjectModel } from '@nestjs/mongoose';
import { Model, Types } from 'mongoose';
import { requireOrgId } from '../../common/security/resource-access.util';
import { SavedDraft, SavedDraftDocument } from './schemas/saved-draft.schema';

export interface CreateSavedDraftInput {
  type?: string;
  title?: string;
  subtitle?: string;
  createdBy?: string;
  status?: string;
  data?: Record<string, any>;
}

export interface SavedDraftDto {
  id: string;
  type: 'candidate' | 'requirement';
  title: string;
  subtitle: string;
  savedAt: string;
  createdBy: string;
  status: string;
  data: Record<string, any>;
}

@Injectable()
export class SavedDraftsService {
  constructor(
    @InjectModel(SavedDraft.name)
    private readonly draftModel: Model<SavedDraftDocument>,
  ) {}

  private resolveUserId(currentUser: any): string {
    const raw =
      currentUser?.userId ||
      currentUser?.id ||
      currentUser?._id ||
      currentUser?.sub ||
      '';
    const id = String(raw).trim();
    if (!id) {
      throw new ForbiddenException('Authenticated user identity is required');
    }
    return id;
  }

  private formatSavedAt(value: unknown): string {
    const dt = value ? new Date(value as any) : new Date();
    const safe = Number.isNaN(dt.getTime()) ? new Date() : dt;
    return safe.toLocaleString('en-US', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  }

  private toDto(doc: any): SavedDraftDto {
    return {
      id: String(doc._id),
      type: doc.type === 'requirement' ? 'requirement' : 'candidate',
      title: String(doc.title || 'Draft'),
      subtitle: String(doc.subtitle || ''),
      savedAt: this.formatSavedAt(doc.createdAt),
      createdBy: String(doc.createdBy || ''),
      status: String(doc.status || 'Saved for Later'),
      data: doc.data && typeof doc.data === 'object' ? doc.data : {},
    };
  }

  async findAll(currentUser: any, type?: string): Promise<SavedDraftDto[]> {
    const orgId = requireOrgId(currentUser);
    const userId = this.resolveUserId(currentUser);
    const filter: Record<string, any> = { orgId, userId, deletedAt: null };
    if (type === 'candidate' || type === 'requirement') {
      filter.type = type;
    }
    const docs = await this.draftModel
      .find(filter)
      .sort({ createdAt: -1 })
      .limit(200)
      .lean()
      .exec();
    return docs.map((d) => this.toDto(d));
  }

  async create(currentUser: any, body: CreateSavedDraftInput): Promise<SavedDraftDto> {
    const orgId = requireOrgId(currentUser);
    const userId = this.resolveUserId(currentUser);

    const draftType = body?.type === 'requirement' ? 'requirement' : body?.type === 'candidate' ? 'candidate' : null;
    if (!draftType) {
      throw new BadRequestException('Draft type must be "candidate" or "requirement"');
    }

    const title = String(body?.title || '').trim();
    if (!title) {
      throw new BadRequestException('Draft title is required');
    }

    const createdBy =
      String(body?.createdBy || '').trim() ||
      String(currentUser?.name || currentUser?.email || '').trim();

    const doc = await this.draftModel.create({
      orgId,
      userId,
      type: draftType,
      title,
      subtitle: String(body?.subtitle || '').trim(),
      createdBy,
      status: String(body?.status || 'Saved for Later').trim() || 'Saved for Later',
      data: body?.data && typeof body.data === 'object' ? body.data : {},
      deletedAt: null,
    });
    return this.toDto(doc.toObject());
  }

  async remove(currentUser: any, id: string): Promise<{ deleted: boolean; id: string }> {
    const orgId = requireOrgId(currentUser);
    const userId = this.resolveUserId(currentUser);
    if (!id || !Types.ObjectId.isValid(id)) {
      throw new NotFoundException('Saved draft not found');
    }
    const updated = await this.draftModel
      .findOneAndUpdate(
        { _id: new Types.ObjectId(id), orgId, userId, deletedAt: null },
        { $set: { deletedAt: new Date() } },
        { new: true },
      )
      .lean()
      .exec();
    if (!updated) {
      throw new NotFoundException('Saved draft not found');
    }
    return { deleted: true, id };
  }
}
