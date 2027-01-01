import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { Document, Schema as MongooseSchema, Types } from 'mongoose';

export type SavedDraftDocument = SavedDraft & Document;

@Schema({ timestamps: true, collection: 'saved_drafts' })
export class SavedDraft {
  @Prop({ type: MongooseSchema.Types.ObjectId, ref: 'Organization', required: true, index: true })
  orgId: Types.ObjectId;

  @Prop({ required: true, trim: true, index: true })
  userId: string;

  @Prop({ required: true, enum: ['candidate', 'requirement'] })
  type: 'candidate' | 'requirement';

  @Prop({ required: true, trim: true })
  title: string;

  @Prop({ default: '', trim: true })
  subtitle: string;

  @Prop({ default: '', trim: true })
  createdBy: string;

  @Prop({ default: 'Saved for Later', trim: true })
  status: string;

  @Prop({ type: MongooseSchema.Types.Mixed, default: {} })
  data: Record<string, any>;

  @Prop({ type: Date, default: null })
  deletedAt: Date | null;
}

export const SavedDraftSchema = SchemaFactory.createForClass(SavedDraft);
SavedDraftSchema.index({ orgId: 1, userId: 1, deletedAt: 1, createdAt: -1 });
