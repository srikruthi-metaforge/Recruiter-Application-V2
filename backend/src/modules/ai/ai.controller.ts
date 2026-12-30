import {
  BadRequestException,
  Body,
  Controller,
  Get,
  Post,
  Query,
  Req,
  UploadedFile,
  UploadedFiles,
  UseGuards,
  UseInterceptors,
} from '@nestjs/common';
import { FileFieldsInterceptor, FileInterceptor } from '@nestjs/platform-express';
import { memoryStorage } from 'multer';
import { AIService } from './ai.service';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { MAX_UPLOAD_BYTES } from '../../common/security/upload-validation.util';

@Controller('ai')
@UseGuards(JwtAuthGuard)
export class AIController {
  constructor(private readonly aiService: AIService) {}

  /** POST /api/v1/ai/match */
  @Post('match')
  async matchCandidateWithRequirement(
    @Req() req: any,
    @Body() dto: { candidateId: string; requirementId: string },
  ) {
    return this.aiService.matchCandidateWithRequirement(req.user, dto);
  }

  /** POST /api/v1/ai/search */
  @Post('search')
  async searchCandidates(
    @Req() req: any,
    @Body()
    dto: {
      query?: string;
      skills?: string[];
      minExperience?: number;
      maxExperience?: number;
      limit?: number;
    },
  ) {
    return this.aiService.searchCandidates(req.user, dto);
  }

  /** POST /api/v1/ai/parse-resume */
  @Post('parse-resume')
  async parseResume(
    @Req() req: any,
    @Body() dto: { resumeText?: string; fileId?: string },
  ) {
    return this.aiService.parseResume(req.user, dto);
  }

  /** POST /api/v1/ai/enrich */
  @Post('enrich')
  async enrichCandidate(
    @Req() req: any,
    @Body() dto: { candidateId: string; resumeText?: string },
  ) {
    return this.aiService.enrichCandidate(req.user, dto);
  }

  /** POST /api/v1/ai/final-ats/extract-text — Extract text from JD/Resume file (PDF/DOCX/DOC/TXT) */
  @Post('final-ats/extract-text')
  @UseInterceptors(
    FileInterceptor('file', {
      storage: memoryStorage(),
      limits: { fileSize: MAX_UPLOAD_BYTES },
    }),
  )
  async extractFinalAtsText(
    @UploadedFile() file?: { buffer: Buffer; originalname: string; mimetype?: string; size: number },
  ) {
    if (!file?.buffer?.length) {
      throw new BadRequestException('Upload a PDF, DOCX, DOC, or TXT file under field "file".');
    }
    return this.aiService.extractFinalAtsText(file);
  }

  /** POST /api/v1/ai/final-ats/score — Run Final-ATS engine directly on resume + JD file/text */
  @Post('final-ats/score')
  @UseInterceptors(
    FileFieldsInterceptor(
      [
        { name: 'resume', maxCount: 1 },
        { name: 'jdFile', maxCount: 1 },
      ],
      {
        storage: memoryStorage(),
        limits: { fileSize: MAX_UPLOAD_BYTES },
      },
    ),
  )
  async scoreWithFinalAts(
    @UploadedFiles()
    files: {
      resume?: Array<{ buffer: Buffer; originalname: string; mimetype?: string; size: number }>;
      jdFile?: Array<{ buffer: Buffer; originalname: string; mimetype?: string; size: number }>;
    },
    @Body()
    body: {
      resumeText?: string;
      jdText?: string;
      jobTitleKeywords?: string;
      useLlm?: string;
    },
  ) {
    return this.aiService.scoreWithFinalAts({
      resumeFile: files?.resume?.[0],
      jdFile: files?.jdFile?.[0],
      resumeText: body?.resumeText,
      jdText: body?.jdText,
      jobTitleKeywords: body?.jobTitleKeywords,
      useLlm: body?.useLlm,
    });
  }

  /** GET /api/v1/ai/match-scores */
  @Get('match-scores')
  async getMatchScores(
    @Req() req: any,
    @Query('page') page?: string,
    @Query('limit') limit?: string,
  ) {
    return this.aiService.getMatchScores(req.user, page, limit);
  }
}
