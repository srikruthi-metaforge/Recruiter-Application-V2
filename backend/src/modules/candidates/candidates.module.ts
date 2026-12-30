import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { CandidatesController } from './candidates.controller';
import { CandidatesOutlookIngestController } from './candidates-outlook-ingest.controller';
import { CandidatesService } from './candidates.service';
import { CandidateRepository } from './repositories/candidate.repository';
import { Candidate, CandidateSchema } from './schemas/candidate.schema';
import {
  CandidateDocumentRecord,
  CandidateDocumentRecordSchema,
} from './schemas/candidate-document.schema';
import { User, UserSchema } from '../users/schemas/user.schema';
import { OutlookResumeSchedulerService } from './outlook-resume-scheduler.service';

import { NotificationsModule } from '../notifications/notifications.module';
import { AuditModule } from '../audit/audit.module';
import { FilesModule } from '../files/files.module';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: Candidate.name, schema: CandidateSchema },
      { name: CandidateDocumentRecord.name, schema: CandidateDocumentRecordSchema },
      { name: User.name, schema: UserSchema },
    ]),
    NotificationsModule,
    AuditModule,
    FilesModule,
  ],
  controllers: [CandidatesController, CandidatesOutlookIngestController],
  providers: [CandidatesService, CandidateRepository, OutlookResumeSchedulerService],
  exports: [CandidatesService, CandidateRepository, OutlookResumeSchedulerService],
})
export class CandidatesModule {}
