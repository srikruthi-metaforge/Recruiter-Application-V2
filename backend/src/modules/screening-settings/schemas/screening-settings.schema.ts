import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { HydratedDocument } from 'mongoose';

export type ScreeningSettingsDocument = HydratedDocument<ScreeningSettings>;

@Schema({ _id: false })
export class ScreeningQuestion {
  @Prop({ required: true, trim: true })
  id: string;

  @Prop({ required: true, min: 1 })
  order: number;

  @Prop({ required: true, trim: true })
  label: string;

  @Prop({ required: true, trim: true })
  fieldKey: string;

  @Prop({ required: true, trim: true })
  prompt: string;

  @Prop({ default: true })
  enabled: boolean;
}

export const ScreeningQuestionSchema = SchemaFactory.createForClass(ScreeningQuestion);

@Schema({ collection: 'screening_settings', timestamps: true })
export class ScreeningSettings {
  @Prop({ required: true, unique: true, trim: true })
  scopeKey: string;

  @Prop({ type: String, default: null })
  orgId: string | null;

  @Prop({ default: false })
  enabled: boolean;

  @Prop({ type: String, default: null })
  fromDate: string | null;

  @Prop({ type: String, default: null })
  toDate: string | null;

  @Prop({ required: true, default: '10:00' })
  fromTime: string;

  @Prop({ required: true, default: '19:00' })
  toTime: string;

  @Prop({ required: true, default: 'Asia/Kolkata' })
  timezone: string;

  @Prop({ type: [String], default: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat'] })
  workingDays: string[];

  @Prop({ type: [String], default: [] })
  excludedDates: string[];

  @Prop({ type: Number, default: 2, min: 0, max: 5 })
  maxRetries: number;

  @Prop({ type: Number, default: 120, min: 15, max: 1440 })
  retryIntervalMinutes: number;

  @Prop({ default: true })
  dryRunMode: boolean;

  @Prop({ default: false })
  autoQueueExisting: boolean;

  @Prop({ type: String, default: null })
  eligibleFromDate: string | null;

  @Prop({ type: Number, default: 25, min: 1, max: 500 })
  dailyCallLimit: number;

  @Prop({ type: Number, default: 30, min: 5, max: 3600 })
  callGapSeconds: number;

  @Prop({ type: String, required: true, default: '' })
  openingScript: string;

  @Prop({ type: String, required: true, default: '' })
  closingScript: string;

  @Prop({ type: [ScreeningQuestionSchema], default: [] })
  questions: ScreeningQuestion[];

  @Prop({ type: String, default: null })
  updatedBy: string | null;

  @Prop({ type: String, default: null })
  updatedByEmail: string | null;

  createdAt?: Date;
  updatedAt?: Date;
}

export const ScreeningSettingsSchema = SchemaFactory.createForClass(ScreeningSettings);
