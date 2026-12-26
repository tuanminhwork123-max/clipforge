from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.alias_generators import to_camel


class AppError(Exception):
    """Domain/HTTP error mapped to the unified APIErrorResponse JSON envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class CamelModel(BaseModel):
    """Base Pydantic model emitting camelCase JSON while keeping snake_case in Python."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class APIErrorDetail(CamelModel):
    code: str
    message: str
    details: Any = None


class APIErrorResponse(CamelModel):
    error: APIErrorDetail


class WordTiming(CamelModel):
    word: str
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    probability: float | None = None


class SubtitleCue(CamelModel):
    id: str
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    text: str
    words: list[WordTiming] = Field(default_factory=list)


class HeatmapPoint(CamelModel):
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    value: float


FrameRatio = Literal["16:9", "1:1", "9:16"]


class Clip(CamelModel):
    id: str
    title: str
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)
    viral_score: int = 0
    reason: str = ""
    hook_options: list[str] = Field(default_factory=list)
    hook_text: str = ""
    frame_ratio: FrameRatio = "16:9"
    subtitles: list[SubtitleCue] = Field(default_factory=list)
    output_filename: str | None = None


class VideoSource(CamelModel):
    id: str
    youtube_url: str
    video_id: str
    title: str
    duration_sec: float = Field(default=0.0, ge=0)
    heatmap: list[HeatmapPoint] = Field(default_factory=list)
    clips: list[Clip] = Field(default_factory=list)


class Project(CamelModel):
    id: str
    name: str = ""
    sources: list[VideoSource] = Field(default_factory=list)
    youtube_url: str = ""
    video_id: str = ""
    title: str = ""
    duration_sec: float = Field(default=0.0, ge=0)
    heatmap: list[HeatmapPoint] = Field(default_factory=list)
    clips: list[Clip] = Field(default_factory=list)
    created_at: str
    updated_at: str

    def sync_from_sources(self) -> None:
        """Keep legacy compatibility root fields synchronized with sources."""
        if not self.name and self.title:
            self.name = self.title
        if not self.title and self.name:
            self.title = self.name
        if self.sources:
            first = self.sources[0]
            self.youtube_url = first.youtube_url
            self.video_id = first.video_id
            if not self.name:
                self.name = first.title
            if not self.title:
                self.title = self.name
            self.duration_sec = first.duration_sec
            self.heatmap = list(first.heatmap)
            if len(self.sources) == 1:
                self.clips = first.clips
            else:
                self.clips = [clip for src in self.sources for clip in src.clips]
        else:
            self.youtube_url = ""
            self.video_id = ""
            self.duration_sec = 0.0
            self.heatmap = []
            self.clips = []

    @model_validator(mode="after")
    def _migrate_v1_or_sync(self) -> Project:
        if not self.sources and (self.youtube_url or self.video_id or self.clips):
            src_title = self.title or self.name or "Untitled Video"
            self.sources = [
                VideoSource(
                    id=f"src-{self.video_id or 'legacy'}",
                    youtube_url=self.youtube_url,
                    video_id=self.video_id,
                    title=src_title,
                    duration_sec=self.duration_sec,
                    heatmap=list(self.heatmap),
                    clips=list(self.clips),
                )
            ]
        self.sync_from_sources()
        return self


class CreateProjectRequest(CamelModel):
    name: str = Field(min_length=1, max_length=120)


class ProjectSummary(CamelModel):
    id: str
    name: str = ""
    youtube_url: str = ""
    video_id: str = ""
    title: str = ""
    duration_sec: float = Field(default=0.0, ge=0)
    source_count: int = 0
    clip_count: int = 0
    created_at: str
    updated_at: str


class PaginationMeta(CamelModel):
    page: int
    page_size: int
    total_items: int
    total_pages: int


class PaginatedProjectsResponse(CamelModel):
    data: list[ProjectSummary]
    pagination: PaginationMeta


class JobState(CamelModel):
    id: str
    type: str
    status: Literal["IN_PROGRESS", "COMPLETED", "FAILED"] = "IN_PROGRESS"
    progress: int = Field(default=0, ge=0, le=100)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class AnalyzeProjectRequest(CamelModel):
    youtube_url: str = Field(min_length=1)
    gemini_api_key: str | None = None
    max_clips: int = Field(default=8, ge=1, le=20)


class CreateClipRequest(CamelModel):
    source_id: str | None = None
    title: str | None = None
    start_sec: float = Field(ge=0)
    end_sec: float = Field(gt=0)
    hook_text: str | None = None
    frame_ratio: FrameRatio | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> CreateClipRequest:
        if self.end_sec <= self.start_sec:
            raise ValueError("endSec must be greater than startSec")
        return self


class UpdateClipRequest(CamelModel):
    title: str | None = None
    start_sec: float | None = Field(default=None, ge=0)
    end_sec: float | None = Field(default=None, gt=0)
    hook_text: str | None = None
    frame_ratio: FrameRatio | None = None
    subtitles: list[SubtitleCue] | None = None

    @model_validator(mode="after")
    def _validate_range(self) -> UpdateClipRequest:
        if (
            self.start_sec is not None
            and self.end_sec is not None
            and self.end_sec <= self.start_sec
        ):
            raise ValueError("endSec must be greater than startSec")
        return self


class BatchExportRequest(CamelModel):
    clip_ids: list[str] = Field(min_length=1)


SocialPlatform = Literal["youtube", "tiktok", "facebook", "instagram"]
PrivacyMode = Literal["PUBLIC", "PRIVATE", "DRAFT"]


class AccountCapabilities(CamelModel):
    supports_direct_public: bool
    supports_draft: bool
    notes: str = ""


class SocialAccountStatus(CamelModel):
    account_id: str | None = None
    platform: SocialPlatform
    connected: bool
    account_name: str | None = None
    label: str | None = None
    expires_at: str | None = None
    capabilities: AccountCapabilities


class SocialAccountsResponse(CamelModel):
    accounts: list[SocialAccountStatus]


class SocialConnectRequest(CamelModel):
    redirect_uri: str | None = None
    label: str | None = None


class SocialConnectResponse(CamelModel):
    auth_url: str
    state: str


class PublishRequest(CamelModel):
    platforms: list[SocialPlatform] = Field(default_factory=list)
    account_ids: list[str] = Field(default_factory=list)
    title: str = Field(min_length=1)
    description: str = ""
    privacy: PrivacyMode = "PRIVATE"

    @model_validator(mode="after")
    def _validate_targets(self) -> PublishRequest:
        if not self.platforms and not self.account_ids:
            raise ValueError("Either platforms or accountIds must be non-empty")
        return self


class PublishOutcome(CamelModel):
    status: Literal["SUCCEEDED", "FAILED"]
    post_id: str | None = None
    post_url: str | None = None
    error: str | None = None
