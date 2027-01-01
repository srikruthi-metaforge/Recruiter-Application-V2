import { Injectable, Logger, OnModuleInit, ServiceUnavailableException } from '@nestjs/common';

/** Uploaded file as provided by multer (memory storage). */
export interface UploadedResume {
  buffer: Buffer;
  originalname: string;
  size: number;
  mimetype?: string;
}

/** Normalized candidate fields returned to the Candidate Search & Entry page. */
export interface ParsedResume {
  candidateName: string | null;
  email: string | null;
  contactNumber: string | null;
  linkedInUrl: string | null;
  qualification: string | null;
  skills: string | null;
  technologies: string | null;
  totalExperience: string | null;
  relevantExperience: string | null;
  currentCompany: string | null;
  currentLocation: string | null;
  sourceFile: string;
  parser: 'metaforge' | 'legacy' | string;
}

export interface BulkParseResult {
  sourceFile: string;
  status: 'done' | 'error';
  data?: ParsedResume;
  error?: string;
}

export {
  RESUME_ALLOWED_EXTENSIONS as RESUME_EXTENSIONS,
  MAX_UPLOAD_BYTES as MAX_RESUME_BYTES,
} from '../../common/security/upload-validation.util';
export const MAX_BULK_RESUMES = 5;

/**
 * Proxies resume parsing exclusively to the Python FastAPI service
 * configured via RESUME_PARSER_API_URL.
 */
@Injectable()
export class ResumeParserService implements OnModuleInit {
  private readonly logger = new Logger(ResumeParserService.name);
  private resumeParserApiUrl = '';

  onModuleInit() {
    this.resumeParserApiUrl = String(
      process.env.RESUME_PARSER_API_URL || process.env.PYTHON_API_URL || '',
    )
      .trim()
      .replace(/\/$/, '');
    if (this.resumeParserApiUrl) {
      this.logger.log(`Resume parser via Python FastAPI at ${this.resumeParserApiUrl}`);
    } else {
      this.logger.error('RESUME_PARSER_API_URL is not configured.');
    }
  }

  private ensureConfigured(): string {
    if (!this.resumeParserApiUrl) {
      throw new ServiceUnavailableException(
        'RESUME_PARSER_API_URL is not configured. Start python-api and set RESUME_PARSER_API_URL in backend/.env.',
      );
    }
    return this.resumeParserApiUrl;
  }

  private parserHeaders(): Record<string, string> {
    const headers: Record<string, string> = {};
    const key = String(
      process.env.RESUME_PARSER_API_KEY || process.env.PYTHON_API_KEY || '',
    ).trim();
    if (key) headers['X-API-Key'] = key;
    return headers;
  }

  health() {
    if (!this.resumeParserApiUrl) {
      return {
        status: 'unavailable',
        mode: 'unconfigured',
        error: 'RESUME_PARSER_API_URL is not set',
      };
    }
    return {
      status: 'ok',
      mode: 'python-api',
      parserApiUrl: this.resumeParserApiUrl,
      aiParserAvailable: true,
      aiSuspendedNotice: null,
    };
  }

  async parseOne(file: UploadedResume): Promise<ParsedResume> {
    const baseUrl = this.ensureConfigured();
    const form = new FormData();
    form.append(
      'resume',
      new Blob([Uint8Array.from(file.buffer)], { type: file.mimetype || 'application/octet-stream' }),
      file.originalname || 'resume.pdf',
    );
    const res = await fetch(`${baseUrl}/v1/resume/parse`, {
      method: 'POST',
      headers: this.parserHeaders(),
      body: form,
    });
    const payload: any = await res.json().catch(() => null);
    if (!res.ok) {
      throw new ServiceUnavailableException(
        payload?.error || payload?.message || `resume parser failed (${res.status})`,
      );
    }
    return normalize(payload?.data, file.originalname || 'resume.pdf');
  }

  async parseMany(files: UploadedResume[]): Promise<BulkParseResult[]> {
    const baseUrl = this.ensureConfigured();
    const form = new FormData();
    for (const file of files) {
      form.append(
        'resumes',
        new Blob([Uint8Array.from(file.buffer)], { type: file.mimetype || 'application/octet-stream' }),
        file.originalname || 'resume.pdf',
      );
    }
    const res = await fetch(`${baseUrl}/v1/resume/parse/bulk`, {
      method: 'POST',
      headers: this.parserHeaders(),
      body: form,
    });
    const payload: any = await res.json().catch(() => null);
    if (!res.ok) {
      throw new ServiceUnavailableException(
        payload?.error || payload?.message || `bulk resume parse failed (${res.status})`,
      );
    }
    const results = (payload?.results || []) as any[];
    return results.map((r) =>
      r.status === 'done'
        ? { sourceFile: r.sourceFile, status: 'done' as const, data: normalize(r.data, r.sourceFile) }
        : { sourceFile: r.sourceFile, status: 'error' as const, error: r.error || 'Failed to parse resume' },
    );
  }
}

function text(v: unknown): string | null {
  const s = String(v ?? '').trim();
  return s && !['null', 'undefined', 'n/a', 'na'].includes(s.toLowerCase()) ? s : null;
}

/** "+91 98765 43210" -> "+919876543210" (the module's documented format). */
function normalizePhone(v: unknown): string | null {
  const s = text(v);
  if (!s) return null;
  const firstPart = s.split(/[\/,|\n]|(?:\bor\b)/i)[0].trim();
  const digits = firstPart.replace(/[^\d+]/g, '').replace(/(?!^)\+/g, '');
  if (!digits) return null;
  if (digits.startsWith('+91') && digits.length > 13) {
    return digits.slice(0, 13);
  }
  if (digits.length > 15) {
    return digits.slice(0, 12);
  }
  return digits || null;
}

function normalize(raw: any, filename: string): ParsedResume {
  return {
    candidateName: text(raw?.candidateName),
    email: text(raw?.email),
    contactNumber: normalizePhone(raw?.contactNumber),
    linkedInUrl: text(raw?.linkedinUrl ?? raw?.linkedInUrl),
    qualification: text(raw?.highestQualification),
    skills: text(raw?.skillsRaw),
    technologies: text(raw?.technologiesRaw ?? raw?.role ?? raw?.technologies),
    totalExperience: text(raw?.totalExperience),
    relevantExperience: text(raw?.relevantExperience),
    currentCompany: text(raw?.currentEmployer),
    currentLocation: text(raw?.currentLocation ?? raw?.location),
    sourceFile: text(raw?.sourceFile) || filename,
    parser: raw?.parser || 'legacy',
  };
}
