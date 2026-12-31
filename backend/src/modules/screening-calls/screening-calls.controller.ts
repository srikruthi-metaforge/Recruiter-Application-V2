import {
  Body,
  Controller,
  Get,
  HttpCode,
  HttpStatus,
  Param,
  Patch,
  Post,
  Query,
  Req,
  Res,
  UseGuards,
} from '@nestjs/common';
import type { Response } from 'express';
import * as fs from 'fs';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { ScreeningCallsService } from './screening-calls.service';

@Controller('screening-calls')
@UseGuards(JwtAuthGuard)
export class ScreeningCallsController {
  constructor(private readonly service: ScreeningCallsService) {}

  @Get()
  async listCalls(
    @Query('search') search: string | undefined,
    @Query('status') status: string | undefined,
    @Query('mode') mode: string | undefined,
    @Query('page') page: string | undefined,
    @Query('limit') limit: string | undefined,
    @Req() req: any,
  ) {
    return this.service.listCalls({ search, status, mode, page, limit }, req.user);
  }

  @Get('candidates')
  async searchCandidates(@Query('search') search: string | undefined, @Req() req: any) {
    return this.service.searchCandidatesForCall(search, req.user);
  }

  @Get('latest-by-candidates')
  async latestByCandidates(@Query('ids') ids: string | undefined, @Req() req: any) {
    return this.service.getLatestByCandidates(ids, req.user);
  }

  @Get('candidate/:candidateId')
  async latestForCandidate(@Param('candidateId') candidateId: string, @Req() req: any) {
    return this.service.getLatestForCandidate(candidateId, req.user);
  }

  @Post('queue')
  async enqueue(
    @Body() body: { candidateId: string; requirementId?: string; roleTitle?: string },
    @Req() req: any,
  ) {
    return this.service.enqueueCandidateCall(body, req.user);
  }

  @Post('run-tick')
  @HttpCode(HttpStatus.OK)
  async runTick(@Req() req: any) {
    return this.service.triggerSchedulerNow(req.user);
  }

  @Get(':id')
  async getCall(@Param('id') id: string, @Req() req: any) {
    return this.service.getCall(id, req.user);
  }

  @Patch(':id/notes')
  async updateNotes(
    @Param('id') id: string,
    @Body() body: { recruiterNotes?: string; summaryNotes?: string },
    @Req() req: any,
  ) {
    return this.service.updateNotes(id, body, req.user);
  }

  @Post(':id/cancel')
  @HttpCode(HttpStatus.OK)
  async cancelCall(@Param('id') id: string, @Req() req: any) {
    return this.service.cancelCall(id, req.user);
  }

  @Post(':id/retry')
  @HttpCode(HttpStatus.OK)
  async retryCall(@Param('id') id: string, @Req() req: any) {
    return this.service.retryCall(id, req.user);
  }

  @Get(':id/recording')
  async streamRecording(@Param('id') id: string, @Req() req: any, @Res() res: Response) {
    const { filePath, mimeType } = await this.service.getRecordingFile(id, req.user);
    res.setHeader('Content-Type', mimeType);
    fs.createReadStream(filePath).pipe(res);
  }
}
