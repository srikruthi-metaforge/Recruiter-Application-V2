import { Body, Controller, HttpCode, HttpStatus, Post, UseGuards } from '@nestjs/common';
import { ApiExcludeController } from '@nestjs/swagger';
import { InternalApiKeyGuard } from '../../common/guards/internal-api-key.guard';
import { CandidatesService } from './candidates.service';

@ApiExcludeController()
@Controller('candidates')
@UseGuards(InternalApiKeyGuard)
export class CandidatesOutlookIngestController {
  constructor(private readonly candidatesService: CandidatesService) {}

  /**
   * POST /api/v1/candidates/outlook-import
   * Insert-only endpoint invoked by python-api's Outlook Resume Automation service.
   * Requires X-Internal-Api-Key matching INTERNAL_AUTOMATION_API_KEY.
   */
  @Post('outlook-import')
  @HttpCode(HttpStatus.OK)
  async outlookImport(@Body() payload: any) {
    return this.candidatesService.importFromOutlook(payload);
  }
}
