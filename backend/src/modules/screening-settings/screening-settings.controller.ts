import { Body, Controller, Get, Post, Put, Req, UseGuards } from '@nestjs/common';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import {
  ScreeningSettingsService,
  UpdateScreeningSettingsDto,
} from './screening-settings.service';

@Controller('screening-settings')
@UseGuards(JwtAuthGuard)
export class ScreeningSettingsController {
  constructor(private readonly service: ScreeningSettingsService) {}

  @Get()
  async getSettings(@Req() req: any) {
    return this.service.getSettings(req.user);
  }

  @Put()
  async updateSettings(@Body() body: UpdateScreeningSettingsDto, @Req() req: any) {
    return this.service.updateSettings(body, req.user);
  }

  @Post('reset-defaults')
  async resetDefaults(@Req() req: any) {
    return this.service.resetScriptDefaults(req.user);
  }
}
