import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { HydratedDocument, Schema as MongooseSchema, Types } from 'mongoose';

export type ScreeningCallDocument = HydratedDocument<ScreeningCall>;

export type ScreeningCallStatus =
  | 'queued'
  | 'dialing'
  | 'ringing'
  | 'answered'
  | 'completed'
  | 'no-answer'
  | 'busy'
  | 'failed'
  | 'opted-out'
  | 'cancelled';

@Schema({ _id: false })
export class ScreeningCallQuestionSnapshot {
  @Prop({ required: true })
  id: string;

  @Prop({ required: true })
  order: number;

  @Prop({ required: true })
  label: string;

  @Prop({ required: true })
  fieldKey: string;

  @Prop({ required: true })
  prompt: string;
}

export const ScreeningCallQuestionSnapshotSchema = SchemaFactory.createForClass(
  ScreeningCallQuestionSnapshot,
);

@Schema({ _id: false })
export class ScreeningCallAnswer {
  @Prop({ required: true })
  questionId: string;

  @Prop({ required: true })
  order: number;

  @Prop({ required: true })
  label: string;

  @Prop({ required: true })
  fieldKey: string;

  @Prop({ required: true })
  prompt: string;

  @Prop({ default: '' })
  answer: string;
}

export const ScreeningCallAnswerSchema = SchemaFactory.createForClass(ScreeningCallAnswer);

@Schema({ collection: 'screening_calls', timestamps: true })
export class ScreeningCall {
  @Prop({ required: true, index: true })
  scopeKey: string;

  @Prop({ type: String, default: null, index: true })
  orgId: string | null;

  @Prop({ type: String, default: null })
  callId: string | null;

  @Prop({ type: MongooseSchema.Types.ObjectId, ref: 'Candidate', required: true, index: true })
  candidateId: Types.ObjectId;

  @Prop({ type: String, default: null })
  candidateRef: string | null;

  @Prop({ required: true, trim: true })
  candidateName: string;

  @Prop({ type: String, default: null })
  candidateEmail: string | null;

  @Prop({ required: true, trim: true })
  phone: string;

  @Prop({ type: String, default: null })
  requirementId: string | null;

  @Prop({ type: String, default: null })
  roleTitle: string | null;

  @Prop({ type: String, default: 'auto' })
  triggeredBy: string;

  @Prop({ type: String, default: null })
  triggeredByEmail: string | null;

  @Prop({ type: String, enum: ['live', 'dry_run'], default: 'dry_run' })
  mode: 'live' | 'dry_run';

  @Prop({
    type: String,
    enum: [
      'queued',
      'dialing',
      'ringing',
      'answered',
      'completed',
      'no-answer',
      'busy',
      'failed',
      'opted-out',
      'cancelled',
    ],
    default: 'queued',
    index: true,
  })
  status: ScreeningCallStatus;

  @Prop({ type: Number, default: 0 })
  attemptNumber: number;

  @Prop({ type: Number, default: 2 })
  maxRetries: number;

  @Prop({ type: Date, default: null, index: true })
  nextAttemptAt: Date | null;

  @Prop({ type: String, default: null })
  scheduledDayKey: string | null;

  @Prop({ type: Date, default: null })
  startedAt: Date | null;

  @Prop({ type: Date, default: null })
  endedAt: Date | null;

  @Prop({ type: Number, default: null })
  durationSec: number | null;

  @Prop({ type: String, default: null })
  recordingUrl: string | null;

  @Prop({ type: String, default: null })
  recordingPath: string | null;

  @Prop({ type: String, default: null })
  recordingMimeType: string | null;

  @Prop({ type: String, default: '' })
  openingScriptSnapshot: string;

  @Prop({ type: String, default: '' })
  closingScriptSnapshot: string;

  @Prop({ type: [ScreeningCallQuestionSnapshotSchema], default: [] })
  questionsSnapshot: ScreeningCallQuestionSnapshot[];

  @Prop({ type: String, default: '' })
  transcript: string;

  @Prop({ type: [ScreeningCallAnswerSchema], default: [] })
  answers: ScreeningCallAnswer[];

  @Prop({ type: Object, default: null })
  extracted: {
    available?: string | null;
    callbackTime?: string | null;
    noticePeriodDays?: number | null;
    currentCtc?: string | null;
    expectedCtc?: string | null;
    preferredLocation?: string | null;
    workModeOk?: boolean | null;
  } | null;

  @Prop({ type: String, default: '' })
  summaryNotes: string;

  @Prop({ type: String, default: '' })
  recruiterNotes: string;

  @Prop({ type: String, default: null })
  errorReason: string | null;

  @Prop({ type: Object, default: null })
  rawWebhookPayload: Record<string, any> | null;

  createdAt?: Date;
  updatedAt?: Date;
}

export const ScreeningCallSchema = SchemaFactory.createForClass(ScreeningCall);

ScreeningCallSchema.index({ callId: 1 }, { unique: true, sparse: true });
ScreeningCallSchema.index({ scopeKey: 1, status: 1, nextAttemptAt: 1, createdAt: 1 });
ScreeningCallSchema.index({ scopeKey: 1, scheduledDayKey: 1 });
ScreeningCallSchema.index({ scopeKey: 1, candidateId: 1 });
