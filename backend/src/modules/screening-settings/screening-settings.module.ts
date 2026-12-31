import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { AuthModule } from '../auth/auth.module';
import {
  ScreeningSettings,
  ScreeningSettingsSchema,
} from './schemas/screening-settings.schema';
import { ScreeningSettingsController } from './screening-settings.controller';
import { ScreeningSettingsService } from './screening-settings.service';

@Module({
  imports: [
    MongooseModule.forFeature([
      {
        name: ScreeningSettings.name,
        schema: ScreeningSettingsSchema,
      },
    ]),
    AuthModule,
  ],
  controllers: [ScreeningSettingsController],
  providers: [ScreeningSettingsService],
  exports: [ScreeningSettingsService],
})
export class ScreeningSettingsModule {}
