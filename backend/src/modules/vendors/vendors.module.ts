import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { Requirement, RequirementSchema } from '../requirements/schemas/requirement.schema';
import { VendorsController } from './vendors.controller';
import { VendorsService } from './vendors.service';

@Module({
  imports: [
    MongooseModule.forFeature([{ name: Requirement.name, schema: RequirementSchema }]),
  ],
  controllers: [VendorsController],
  providers: [VendorsService],
  exports: [VendorsService],
})
export class VendorsModule {}
