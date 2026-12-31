import { Body, Controller, Headers, HttpCode, HttpStatus, Post, Query } from '@nestjs/common';
import { ScreeningCallsService } from './screening-calls.service';

@Controller('screening-calls/webhook')
export class ScreeningWebhookController {
  constructor(private readonly service: ScreeningCallsService) {}

  @Post('bonvoice')
  @HttpCode(HttpStatus.OK)
  async handleBonvoiceWebhook(
    @Body() body: Record<string, any>,
    @Headers('x-bonvoice-secret') headerSecret?: string,
    @Headers('x-webhook-secret') altHeaderSecret?: string,
    @Query('secret') querySecret?: string,
  ) {
    return this.service.handleWebhook(body, headerSecret || altHeaderSecret, querySecret);
  }
}
