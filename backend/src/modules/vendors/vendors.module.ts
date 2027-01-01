import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { Requirement, RequirementSchema } from '../requirements/schemas/requirement.schema';
import { Candidate, CandidateSchema } from '../candidates/schemas/candidate.schema';
import { FilesModule } from '../files/files.module';
import { VendorsController } from './vendors.controller';
import { VendorsService } from './vendors.service';

@Module({
  imports: [
    MongooseModule.forFeature([
      { name: Requirement.name, schema: RequirementSchema },
      { name: Candidate.name, schema: CandidateSchema },
    ]),
    FilesModule,
  ],
  controllers: [VendorsController],
  providers: [VendorsService],
  exports: [VendorsService],
})
export class VendorsModule {}
