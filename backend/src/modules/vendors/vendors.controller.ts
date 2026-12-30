import {
  Body,
  Controller,
  Get,
  HttpCode,
  HttpStatus,
  Param,
  Post,
  Put,
  Query,
  Req,
  Res,
  UseGuards,
} from '@nestjs/common';
import type { Response } from 'express';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { RequirePermission } from '../../common/decorators/require-permission.decorator';
import { VendorPayload, VendorsService } from './vendors.service';

@Controller('vendors')
@UseGuards(JwtAuthGuard)
export class VendorsController {
  constructor(private readonly vendorsService: VendorsService) {}

  @Get()
  @RequirePermission('vendor_manage')
  async listVendors(@Req() req: any) {
    return this.vendorsService.listVendors(req.user);
  }

  @Post()
  @RequirePermission('vendor_manage')
  async createVendor(@Body() body: VendorPayload, @Req() req: any) {
    return this.vendorsService.createVendor(body, req.user);
  }

  @Put(':id')
  @RequirePermission('vendor_manage')
  async updateVendor(
    @Param('id') id: string,
    @Body() body: Partial<VendorPayload>,
    @Req() req: any,
  ) {
    return this.vendorsService.updateVendor(Number(id), body, req.user);
  }

  @Put('requirements/:reqKey/budget')
  @RequirePermission('vendor_dispatch')
  async saveVendorBudget(
    @Param('reqKey') reqKey: string,
    @Body() body: { vendorBudget: string; currency?: string },
    @Req() req: any,
  ) {
    return this.vendorsService.saveVendorBudget(reqKey, body?.vendorBudget, body?.currency, req.user);
  }

  @Get('requirements/:reqKey/summary')
  @RequirePermission('vendor_review')
  async getSummary(@Param('reqKey') reqKey: string, @Req() req: any) {
    return this.vendorsService.getRequirementVendorSummary(reqKey, req.user);
  }

  @Post('requirements/:reqKey/preview')
  @RequirePermission('vendor_dispatch')
  @HttpCode(HttpStatus.OK)
  async previewDispatch(
    @Param('reqKey') reqKey: string,
    @Body() body: { vendorIds: number[]; overrides?: Record<string, any> },
    @Req() req: any,
  ) {
    return this.vendorsService.previewDispatch(reqKey, body, req.user);
  }

  @Post('requirements/:reqKey/send')
  @RequirePermission('vendor_dispatch')
  @HttpCode(HttpStatus.OK)
  async sendDispatch(
    @Param('reqKey') reqKey: string,
    @Body() body: { vendorIds: number[]; overrides?: Record<string, any> },
    @Req() req: any,
  ) {
    return this.vendorsService.sendDispatch(reqKey, body, req.user);
  }

  @Get('dispatches')
  async listDispatches(
    @Query('search') search: string | undefined,
    @Query('status') status: string | undefined,
    @Query('vendorId') vendorId: string | undefined,
    @Query('fromEmail') fromEmail: string | undefined,
    @Query('dateFrom') dateFrom: string | undefined,
    @Query('dateTo') dateTo: string | undefined,
    @Query('page') page: string | undefined,
    @Query('limit') limit: string | undefined,
    @Req() req: any,
  ) {
    return this.vendorsService.listSentMails(
      { search, status, vendorId, fromEmail, dateFrom, dateTo, page, limit },
      req.user,
    );
  }

  @Post('dispatches/:commLogId/retry')
  @RequirePermission('vendor_dispatch')
  @HttpCode(HttpStatus.OK)
  async retryDispatch(@Param('commLogId') commLogId: string, @Req() req: any) {
    return this.vendorsService.retryDispatch(Number(commLogId), req.user);
  }

  @Post('replies/sync')
  @RequirePermission('vendor_review')
  @HttpCode(HttpStatus.OK)
  async syncReplies() {
    return this.vendorsService.syncReplies();
  }

  @Get('requirements/:reqKey/candidates')
  @RequirePermission('vendor_review')
  async listReviewCandidates(@Param('reqKey') reqKey: string, @Req() req: any) {
    return this.vendorsService.listReviewCandidates(reqKey, req.user);
  }

  @Put('candidates/:rcId')
  @RequirePermission('vendor_review')
  async editCandidate(
    @Param('rcId') rcId: string,
    @Body() body: { updates: Record<string, any> },
    @Req() req: any,
  ) {
    return this.vendorsService.editCandidate(Number(rcId), body?.updates || {}, req.user);
  }

  @Post('candidates/:rcId/confirm')
  @RequirePermission('vendor_review')
  @HttpCode(HttpStatus.OK)
  async confirmCandidate(@Param('rcId') rcId: string, @Req() req: any) {
    return this.vendorsService.confirmCandidate(Number(rcId), req.user);
  }

  @Post('candidates/:rcId/reject')
  @RequirePermission('vendor_review')
  @HttpCode(HttpStatus.OK)
  async rejectCandidate(
    @Param('rcId') rcId: string,
    @Body() body: { reason: string },
    @Req() req: any,
  ) {
    return this.vendorsService.rejectCandidate(Number(rcId), body?.reason, req.user);
  }

  @Post('candidates/:rcId/duplicate')
  @RequirePermission('vendor_review')
  @HttpCode(HttpStatus.OK)
  async resolveDuplicate(
    @Param('rcId') rcId: string,
    @Body() body: { decision: 'merge' | 'different' },
    @Req() req: any,
  ) {
    return this.vendorsService.resolveDuplicate(Number(rcId), body?.decision, req.user);
  }

  @Post('resumes/:resumeId/manual-entry')
  @RequirePermission('vendor_review')
  @HttpCode(HttpStatus.OK)
  async manualEntry(
    @Param('resumeId') resumeId: string,
    @Body() body: { fields: Record<string, any> },
    @Req() req: any,
  ) {
    return this.vendorsService.manualEntry(Number(resumeId), body?.fields || {}, req.user);
  }

  @Get('resumes/:attachmentId/download')
  @RequirePermission('vendor_review')
  async downloadResume(@Param('attachmentId') attachmentId: string, @Res() res: Response) {
    const upstream = await this.vendorsService.fetchResumeDownload(Number(attachmentId));
    const ct = upstream.headers.get('content-type') || 'application/octet-stream';
    const disp = upstream.headers.get('content-disposition');
    res.setHeader('Content-Type', ct);
    if (disp) res.setHeader('Content-Disposition', disp);
    const buf = Buffer.from(await upstream.arrayBuffer());
    res.send(buf);
  }
}
