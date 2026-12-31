import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import * as crypto from 'crypto';
import { ScreeningCallStatus } from './schemas/screening-call.schema';

export interface OutboundCallRequest {
  internalRecordId: string;
  phone: string;
  candidateName: string;
  roleTitle?: string | null;
  openingScript: string;
  questions: Array<{
    id: string;
    order: number;
    label: string;
    fieldKey: string;
    prompt: string;
  }>;
  closingScript: string;
  dryRun: boolean;
}

export interface OutboundCallResult {
  mode: 'live' | 'dry_run';
  providerCallId: string;
  status: ScreeningCallStatus;
  raw?: Record<string, any> | null;
}

export interface NormalizedWebhookPayload {
  callId: string | null;
  internalRecordId: string | null;
  status: ScreeningCallStatus;
  durationSec: number | null;
  recordingUrl: string | null;
  errorReason: string | null;
  raw: Record<string, any>;
}

@Injectable()
export class BonvoiceAdapter {
  private readonly logger = new Logger(BonvoiceAdapter.name);

  constructor(private readonly config: ConfigService) {}

  private get baseUrl(): string {
    return (this.config.get<string>('BONVOICE_API_BASE_URL') || '').trim().replace(/\/+$/, '');
  }

  private get apiKey(): string {
    return (this.config.get<string>('BONVOICE_API_KEY') || '').trim();
  }

  private get accountId(): string {
    return (this.config.get<string>('BONVOICE_ACCOUNT_ID') || '').trim();
  }

  private get callerId(): string {
    return (this.config.get<string>('BONVOICE_CALLER_ID') || '').trim();
  }

  private get webhookSecret(): string {
    return (this.config.get<string>('BONVOICE_WEBHOOK_SECRET') || '').trim();
  }

  isLiveConfigured(): boolean {
    return Boolean(this.baseUrl && this.apiKey && this.accountId && this.callerId);
  }

  verifyWebhookSecret(headerSecret?: string, querySecret?: string): boolean {
    const expected = this.webhookSecret;
    if (!expected) return false;
    const provided = (headerSecret || querySecret || '').trim();
    if (!provided) return false;
    const a = Buffer.from(expected, 'utf8');
    const b = Buffer.from(provided, 'utf8');
    if (a.length !== b.length) return false;
    return crypto.timingSafeEqual(a, b);
  }

  async placeOutboundCall(req: OutboundCallRequest): Promise<OutboundCallResult> {
    if (req.dryRun || !this.isLiveConfigured()) {
      const reason = req.dryRun
        ? 'dryRunMode enabled in Bonvoice Settings'
        : 'BONVOICE_* env credentials not configured';
      const fakeId = `dryrun-${req.internalRecordId}-${Date.now()}`;
      this.logger.log(`[DRY RUN] Skipping live dial to ${req.phone} (${reason}) -> ${fakeId}`);
      return {
        mode: 'dry_run',
        providerCallId: fakeId,
        status: 'dialing',
        raw: { simulated: true, reason },
      };
    }

    // TODO(bonvoice-docs): Replace endpoint path, auth header, and payload keys
    // with the exact Outbound Call / IVR API specification from Bonvoice support.
    const endpoint = `${this.baseUrl}/calls/outbound`;
    const payload = {
      accountId: this.accountId,
      from: this.callerId,
      to: req.phone,
      record: true,
      metadata: {
        internalRecordId: req.internalRecordId,
        candidateName: req.candidateName,
        roleTitle: req.roleTitle || '',
      },
      script: {
        opening: req.openingScript,
        questions: req.questions.map((q) => ({
          id: q.id,
          order: q.order,
          text: q.prompt,
        })),
        closing: req.closingScript,
      },
    };

    const res = await fetch(endpoint, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${this.apiKey}`,
        'X-API-Key': this.apiKey,
      },
      body: JSON.stringify(payload),
    });

    const text = await res.text();
    let json: Record<string, any> = {};
    try {
      json = text ? JSON.parse(text) : {};
    } catch {
      json = { rawText: text };
    }

    if (!res.ok) {
      throw new Error(`Bonvoice API HTTP ${res.status}: ${text.slice(0, 300)}`);
    }

    const providerCallId = String(
      json.callID || json.call_id || json.callId || json.id || `bv-${req.internalRecordId}-${Date.now()}`,
    );

    return {
      mode: 'live',
      providerCallId,
      status: 'dialing',
      raw: json,
    };
  }

  parseWebhookPayload(body: Record<string, any>): NormalizedWebhookPayload {
    const raw = body && typeof body === 'object' ? body : {};
    const callIdRaw = raw.callID ?? raw.call_id ?? raw.callId ?? raw.CallSid ?? null;
    const internalRaw =
      raw.internalRecordId ??
      raw.metadata?.internalRecordId ??
      raw.custom_field ??
      raw.reference_id ??
      null;

    const statusStr = String(raw.status ?? raw.call_status ?? raw.CallStatus ?? '').trim().toLowerCase();
    let status: ScreeningCallStatus = 'completed';
    if (statusStr.includes('no-answer') || statusStr.includes('no_answer') || statusStr === 'unanswered') {
      status = 'no-answer';
    } else if (statusStr.includes('busy')) {
      status = 'busy';
    } else if (statusStr.includes('fail') || statusStr.includes('error')) {
      status = 'failed';
    } else if (statusStr.includes('ring')) {
      status = 'ringing';
    } else if (statusStr.includes('answer') || statusStr === 'in-progress') {
      status = 'answered';
    } else if (statusStr.includes('cancel') || statusStr.includes('opt')) {
      status = 'opted-out';
    } else if (statusStr.includes('complete') || statusStr === 'ended') {
      status = 'completed';
    }

    const durationRaw = raw.durationSec ?? raw.duration ?? raw.billsec ?? raw.RecordingDuration ?? null;
    const durationSec =
      durationRaw !== null && durationRaw !== undefined && Number.isFinite(Number(durationRaw))
        ? Math.max(0, Math.round(Number(durationRaw)))
        : null;

    const recordingUrl =
      raw.RecordingUrl ?? raw.recording_url ?? raw.recordingUrl ?? raw.audio_url ?? null;

    const errorReason =
      raw.errorReason ?? raw.error ?? raw.hangup_cause ?? raw.failure_reason ?? null;

    return {
      callId: callIdRaw ? String(callIdRaw) : null,
      internalRecordId: internalRaw ? String(internalRaw) : null,
      status,
      durationSec,
      recordingUrl: recordingUrl ? String(recordingUrl).trim() : null,
      errorReason: errorReason ? String(errorReason) : null,
      raw,
    };
  }
}
