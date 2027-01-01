import { Module } from '@nestjs/common';
import { MongooseModule } from '@nestjs/mongoose';
import { SavedDraftsController } from './saved-drafts.controller';
import { SavedDraftsService } from './saved-drafts.service';
import { SavedDraft, SavedDraftSchema } from './schemas/saved-draft.schema';

@Module({
  imports: [
    MongooseModule.forFeature([{ name: SavedDraft.name, schema: SavedDraftSchema }]),
  ],
  controllers: [SavedDraftsController],
  providers: [SavedDraftsService],
  exports: [SavedDraftsService],
})
export class SavedDraftsModule {}
