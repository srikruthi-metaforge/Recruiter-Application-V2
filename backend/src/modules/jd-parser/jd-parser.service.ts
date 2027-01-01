import { BadRequestException, Injectable, Logger, OnModuleInit, ServiceUnavailableException } from '@nestjs/common';
import { mapRequirementToFormFields } from './lib/analyser/mapToFormFields';
import { EMPTY_REQUIREMENT, type RequirementData } from './lib/analyser/types/requirement';
import type { JdExtractFormFields } from './lib/jd-form-fields.type';
import { extractJdTextFromBuffer } from './extract-jd-text';

const MIN_JD_CHARS = 50;

export type JdExtractResponse = JdExtractFormFields & {
  extractionSource?: string;
  totalRolesDetected?: number;
  roleTitle?: string;
  usedFallbackParser?: boolean;
};

/**
 * Proxies JD extraction exclusively to the Python FastAPI service
 * configured via JD_PARSER_API_URL.
 */
@Injectable()
export class JdParserService implements OnModuleInit {
  private readonly logger = new Logger(JdParserService.name);
  private jdParserApiUrl = '';

  onModuleInit() {
    this.jdParserApiUrl = String(
      process.env.JD_PARSER_API_URL || process.env.PYTHON_API_URL || '',
    )
      .trim()
      .replace(/\/$/, '');
    if (this.jdParserApiUrl) {
      this.logger.log(`JD parser via Python FastAPI at ${this.jdParserApiUrl}`);
    } else {
      this.logger.error('JD_PARSER_API_URL is not configured.');
    }
  }

  private ensureConfigured(): string {
    if (!this.jdParserApiUrl) {
      throw new ServiceUnavailableException(
        'JD_PARSER_API_URL is not configured. Start jd-parser-fastapi and set JD_PARSER_API_URL in backend/.env.',
      );
    }
    return this.jdParserApiUrl;
  }

  private parserHeaders(): Record<string, string> {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    const key = String(
      process.env.JD_PARSER_API_KEY || process.env.PYTHON_API_KEY || '',
    ).trim();
    if (key) headers['X-API-Key'] = key;
    return headers;
  }

  health() {
    if (!this.jdParserApiUrl) {
      return {
        status: 'unavailable',
        mode: 'unconfigured',
        error: 'JD_PARSER_API_URL is not set',
        minChars: MIN_JD_CHARS,
      };
    }
    return {
      status: 'ok',
      mode: 'jd-parser-fastapi',
      parserApiUrl: this.jdParserApiUrl,
      geminiConfigured: true,
      minChars: MIN_JD_CHARS,
    };
  }

  private async callJdFastApi(jdText: string, subjectHint?: string): Promise<JdExtractResponse> {
    const baseUrl = this.ensureConfigured();
    const rawJdText = subjectHint ? `${subjectHint}\n\n${jdText}` : jdText;
    const res = await fetch(`${baseUrl}/api/analyze`, {
      method: 'POST',
      headers: this.parserHeaders(),
      body: JSON.stringify({ rawJdText }),
    });
    const payload: any = await res.json().catch(() => null);
    if (!res.ok) {
      const msg = payload?.error || `jd-parser-fastapi failed (${res.status})`;
      if (res.status === 400) throw new BadRequestException(msg);
      throw new ServiceUnavailableException(msg);
    }

    const reqs: any[] = Array.isArray(payload?.requirements) ? payload.requirements : [];
    const first = reqs[0];
    if (!first) {
      throw new ServiceUnavailableException('jd-parser-fastapi returned no requirements.');
    }

    const toArray = (v: unknown): string[] => {
      if (Array.isArray(v)) return v.map((x) => String(x || '').trim()).filter(Boolean);
      if (typeof v === 'string') return v.split(',').map((x) => x.trim()).filter(Boolean);
      return [];
    };

    const reqData: RequirementData = {
      ...EMPTY_REQUIREMENT,
      ...first,
      numberOfPositions:
        first.numberOfPositions != null ? String(first.numberOfPositions) : EMPTY_REQUIREMENT.numberOfPositions,
      overallExperience: String(first.overallExperience || first.experience || EMPTY_REQUIREMENT.overallExperience),
      qualificationCriteria: String(
        first.qualificationCriteria || first.qualification || EMPTY_REQUIREMENT.qualificationCriteria,
      ),
      mandatorySkills: toArray(first.mandatorySkills ?? first.primarySkills ?? first.primarySkillSet),
      secondarySkills: toArray(first.secondarySkills ?? first.secondarySkillSet),
      skills: toArray(first.skills),
      jobDescription: String(first.jobDescription || jdText.trim()),
      rolesAndResponsibilities: String(first.rolesAndResponsibilities || ''),
    };

    const fields = mapRequirementToFormFields(reqData, { jdText });
    return {
      ...fields,
      jdDescription: fields.jdDescription ?? jdText.trim(),
      rolesAndResponsibilities: fields.rolesAndResponsibilities,
      extractionSource: first.extractionSource || 'jd-parser-fastapi',
      totalRolesDetected: first.totalRoles || reqs.length || 1,
      roleTitle: fields.jobTitle || first.requirementTitle || first.jobTitle,
      usedFallbackParser: false,
    };
  }

  async extractFromText(text: string, subjectHint?: string): Promise<JdExtractResponse> {
    const jdText = String(text || '').trim();
    if (jdText.length < MIN_JD_CHARS) {
      throw new BadRequestException(
        `Job description is too short (minimum ${MIN_JD_CHARS} characters).`,
      );
    }
    return this.callJdFastApi(jdText, subjectHint);
  }

  async extractFromFile(
    file: { buffer: Buffer; originalname: string; mimetype?: string },
    subjectHint?: string,
  ): Promise<JdExtractResponse> {
    if (!file?.buffer?.length) {
      throw new BadRequestException('Upload a JD file under the form field "file".');
    }
    const { text, error } = await extractJdTextFromBuffer(file.buffer, file.originalname || 'jd.pdf');
    if (!text.trim()) {
      throw new BadRequestException(error || 'Could not read text from this document. Try PDF or DOCX.');
    }
    if (text.trim().length < MIN_JD_CHARS) {
      throw new BadRequestException(
        `Job description is too short (minimum ${MIN_JD_CHARS} characters).`,
      );
    }
    return this.callJdFastApi(text.trim(), subjectHint);
  }
}
