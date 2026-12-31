import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { AuthModule } from '../auth/auth.module';
import { Candidate, CandidateSchema } from '../candidates/schemas/candidate.schema';
import {
  ScreeningSettings,
  ScreeningSettingsSchema,
} from '../screening-settings/schemas/screening-settings.schema';
import { BonvoiceAdapter } from './bonvoice.adapter';
import { ScreeningCallsController } from './screening-calls.controller';
import { ScreeningCallsService } from './screening-calls.service';
import { ScreeningWebhookController } from './screening-webhook.controller';
import { ScreeningCall, ScreeningCallSchema } from './schemas/screening-call.schema';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: ScreeningCall.name, schema: ScreeningCallSchema },
      { name: ScreeningSettings.name, schema: ScreeningSettingsSchema },
      { name: Candidate.name, schema: CandidateSchema },
    ]),
    AuthModule,
  ],
  controllers: [ScreeningCallsController, ScreeningWebhookController],
  providers: [ScreeningCallsService, BonvoiceAdapter],
  exports: [ScreeningCallsService],
})
export class ScreeningCallsModule {}
