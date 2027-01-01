import {
  Body,
  Controller,
  Delete,
  Get,
  Param,
  Post,
  Query,
  Req,
  UseGuards,
} from '@nestjs/common';
import { JwtAuthGuard } from '../auth/jwt-auth.guard';
import { CreateSavedDraftInput, SavedDraftsService } from './saved-drafts.service';

@Controller('saved-drafts')
@UseGuards(JwtAuthGuard)
export class SavedDraftsController {
  constructor(private readonly savedDraftsService: SavedDraftsService) {}

  /** GET /api/v1/saved-drafts */
  @Get()
  async findAll(@Req() req: any, @Query('type') type?: string) {
    return this.savedDraftsService.findAll(req.user, type);
  }

  /** POST /api/v1/saved-drafts */
  @Post()
  async create(@Req() req: any, @Body() body: CreateSavedDraftInput) {
    return this.savedDraftsService.create(req.user, body);
  }

  /** DELETE /api/v1/saved-drafts/:id */
  @Delete(':id')
  async remove(@Req() req: any, @Param('id') id: string) {
    return this.savedDraftsService.remove(req.user, id);
  }
}
