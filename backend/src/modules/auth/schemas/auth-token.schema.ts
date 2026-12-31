import { Prop, Schema, SchemaFactory } from '@nestjs/mongoose';
import { HydratedDocument } from 'mongoose';

export type AuthTokenDocument = HydratedDocument<AuthToken>;
export type AuthTokenKind = 'forgot_otp' | 'reset_token' | 'refresh_token';

@Schema({ collection: 'auth_tokens', timestamps: true })
export class AuthToken {
  @Prop({ required: true, enum: ['forgot_otp', 'reset_token', 'refresh_token'] })
  kind: AuthTokenKind;

  /** SHA-256 hash of email (for forgot_otp) or raw token (for reset_token / refresh_token). */
  @Prop({ required: true })
  keyHash: string;

  @Prop({ type: String, default: null })
  email: string | null;

  /** SHA-256 hash of OTP code (used only when kind === 'forgot_otp'). */
  @Prop({ type: String, default: null })
  otpHash: string | null;

  @Prop({ type: String, default: null })
  userId: string | null;

  @Prop({ type: String, default: null })
  sessionId: string | null;

  @Prop({ type: Date, required: true })
  expiresAt: Date;
}

export const AuthTokenSchema = SchemaFactory.createForClass(AuthToken);

AuthTokenSchema.index({ kind: 1, keyHash: 1 }, { unique: true });
// MongoDB automatically purges expired OTPs, reset tokens, and refresh tokens.
AuthTokenSchema.index({ expiresAt: 1 }, { expireAfterSeconds: 0 });
