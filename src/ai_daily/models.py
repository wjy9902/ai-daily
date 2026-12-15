from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

type Category = Literal[
    "模型与平台", "前沿研究", "值得试的项目", "行业动态", "国内 AI", "前瞻与传闻", "快讯"
]
type EditorialCategory = Literal[
    "模型与平台", "前沿研究", "值得试的项目", "行业动态", "国内 AI", "前瞻与传闻"
]
type ModelRole = Literal["judge", "editor"]
JUDGE_BATCH_SIZE = 10


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceTier(StrEnum):
    A = "A"
    B = "B"
    C = "C"


class SourceChannel(StrEnum):
    OFFICIAL = "official"
    NEWS = "news"
    COMMUNITY = "community"
    RESEARCH = "research"
    RELEASE = "release"


class SourceRegion(StrEnum):
    GLOBAL = "global"
    CHINA = "china"


class SourceTimeKind(StrEnum):
    PUBLISHED = "published"
    REPOSITORY_UPDATED = "repository_updated"
    COMMUNITY_SUBMITTED = "community_submitted"


class EditorialTier(StrEnum):
    LEAD = "lead"
    FOLLOW = "follow"
    BRIEF = "brief"


class SourceConfig(StrictModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]+$")
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    kind: Literal[
        "rss",
        "hackernews",
        "github_releases",
        "arxiv",
        "huggingface",
        "huggingface_models",
        "html_index",
        "telegram_channel",
    ]
    url: HttpUrl
    tier: SourceTier
    channel: SourceChannel = SourceChannel.NEWS
    region: SourceRegion = SourceRegion.GLOBAL
    ai_focused: bool = True
    link_pattern: str | None = Field(default=None, max_length=300)
    namespace: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]+$", max_length=80)
    arxiv_categories: list[str] | None = Field(default=None, min_length=1, max_length=10)
    enabled: bool = True
    limit: int = Field(default=30, ge=1, le=100)
    timeout_seconds: float = Field(default=20, gt=0, le=60)
    retry_on_timeout: bool = False

    @model_validator(mode="after")
    def require_index_pattern(self) -> SourceConfig:
        if self.kind == "html_index" and not self.link_pattern:
            raise ValueError("html_index sources require link_pattern")
        if self.kind != "html_index" and self.link_pattern:
            raise ValueError("link_pattern is only valid for html_index sources")
        if self.kind == "huggingface_models" and not self.namespace:
            raise ValueError("huggingface_models sources require namespace")
        if self.kind != "huggingface_models" and self.namespace:
            raise ValueError("namespace is only valid for huggingface_models sources")
        if self.kind != "arxiv" and self.arxiv_categories:
            raise ValueError("arxiv_categories is only valid for arxiv sources")
        if self.arxiv_categories and any(
            not re.fullmatch(r"[a-z-]+\.[A-Za-z-]+", category) for category in self.arxiv_categories
        ):
            raise ValueError("arxiv_categories contains an invalid category")
        if self.url.scheme != "https":
            raise ValueError("sources require HTTPS")
        return self


class RawItem(StrictModel):
    source: str
    source_tier: SourceTier
    source_label: str = ""
    source_channel: SourceChannel = SourceChannel.NEWS
    source_region: SourceRegion = SourceRegion.GLOBAL
    source_ai_focused: bool = True
    source_item_id: str
    url: HttpUrl
    title: str = Field(min_length=1, max_length=500)
    summary: str = Field(default="", max_length=10000)
    published_at: datetime | None = None
    source_time_kind: SourceTimeKind = SourceTimeKind.PUBLISHED
    discovered_at: datetime
    author: str | None = None
    metrics: dict[str, int | float | str] = Field(default_factory=dict)


class SourceHistory(StrictModel):
    """Based on observed attempts, including the round being reported."""

    consecutive_failures: int = 0
    last_success_at: datetime | None = None
    attempts_7d: int = 0
    successes_7d: int = 0
    success_rate_7d: float | None = None


class SourceHealth(StrictModel):
    source: str
    tier: SourceTier
    status: Literal["ok", "partial", "not_modified", "failed"]
    item_count: int = Field(ge=0)
    latency_ms: int = Field(ge=0)
    error: str | None = None
    error_detail: str | None = None
    history: SourceHistory | None = None
    newest_item_at: datetime | None = None
    """When the newest item this source offered was published.

    ``status`` says the source answered; this says whether it is still
    publishing. A feed stuck on last year's posts answers ``ok`` forever and
    contributes nothing, because every item it carries fails the freshness
    window - which is how an outdated RSSHub image hid fourteen dead X feeds
    for days. ``None`` means the source offered nothing datable.
    """


class Event(StrictModel):
    event_id: str
    canonical_url: HttpUrl
    title: str
    summary: str
    published_at: datetime | None = None
    source_time_kind: SourceTimeKind = SourceTimeKind.PUBLISHED
    items: list[RawItem] = Field(min_length=1)
    score: float = Field(default=0, ge=0, le=100)

    @property
    def primary_item(self) -> RawItem:
        return self.items[0]


class Evidence(StrictModel):
    evidence_id: str
    url: HttpUrl
    title: str
    excerpt: str = Field(max_length=6000)
    source: str
    source_time_kind: SourceTimeKind = SourceTimeKind.PUBLISHED


class EvidenceBundle(StrictModel):
    event_id: str
    evidence: list[Evidence] = Field(min_length=1)
    #: Titles of the cluster members that did not fit into ``evidence``. A
    #: ten-item cluster used to show the model three excerpts and nothing
    #: else, so a digest or a distinct sub-story merged in at position seven
    #: was invisible to both the judge and the editor.
    also_reported: list[str] = Field(default_factory=list)


class JudgeDecision(StrictModel):
    event_id: str
    selected: bool
    category: Category
    relevance: int = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=600)
    evidence_ids: list[str] = Field(min_length=1)


class EditorialChoice(StrictModel):
    event_id: str
    category: EditorialCategory
    headline: str = Field(min_length=1, max_length=100)
    # Kept equal to publication.BriefCard.brief: the planner writes this field
    # and the published card carries it through unchanged, so a tighter limit
    # here would be the one that actually binds.
    brief: str = Field(min_length=1, max_length=320)
    importance: int = Field(ge=0, le=100)
    confidence: float = Field(ge=0, le=1)
    reason: str = Field(min_length=1, max_length=500)
    evidence_ids: list[str] = Field(min_length=1)


class EditorialSelection(EditorialChoice):
    tier: EditorialTier


class EditorialInsight(StrictModel):
    text: str = Field(min_length=1, max_length=300)
    evidence_ids: list[str] = Field(min_length=1)


class EditorialPlan(StrictModel):
    today_highlight: str = Field(default="", max_length=300)
    selections: list[EditorialSelection] = Field(min_length=1)
    editor_viewpoint: list[EditorialInsight] = Field(default_factory=list)


class FactClaim(StrictModel):
    """A factual sentence bound to the evidence sentence that supports it.

    ``quote`` must be copied verbatim from the excerpt of ``evidence_id``. The
    12-character floor is deliberate: a two-character quote matches almost any
    excerpt and therefore proves nothing.

    Mirrors :class:`ai_daily.publication.Claim`, which is what the rendered
    publication persists.
    """

    text: str = Field(min_length=1, max_length=500)
    evidence_id: str = Field(min_length=1, max_length=120)
    quote: str = Field(min_length=12, max_length=500)


class DraftItem(StrictModel):
    event_id: str
    tldr: str = Field(min_length=1, max_length=300)
    tldr_evidence_id: str = Field(min_length=1, max_length=120)
    tldr_quote: str = Field(min_length=12, max_length=500)
    facts: list[FactClaim] = Field(min_length=1, max_length=4)
    why_it_matters: str = Field(min_length=1, max_length=500)
    action: str | None = Field(default=None, max_length=400)
    caveat: str | None = Field(default=None, max_length=500)
    evidence_ids: list[str] = Field(min_length=1)


class ModelRun(StrictModel):
    role: ModelRole
    requested_provider: str
    requested_model: str
    actual_provider: str
    actual_model: str
    attempt: int = Field(ge=1)
    status: Literal["ok", "failed"]
    fallback_reason: str | None = None
    request_count: int = Field(default=1, ge=0)
    latency_ms: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cost_cny: float | None = Field(default=None, ge=0)
    error_type: str | None = None
    stage: str | None = None
    http_status: int | None = None
    actual_request_count: int | None = Field(default=None, ge=0)
    successful_response_count: int | None = Field(default=None, ge=0)
    failed_request_number: int | None = None
    provider_request_id: str | None = None
    error_code: str | None = None
    error_parameter: str | None = None
    error_category: str | None = None
    validation_categories: list[str] = Field(default_factory=list)
    validation_reasons: list[str] = Field(default_factory=list)


class Publication(StrictModel):
    target_date: date
    issue_number: int | None = None
    issue_url: HttpUrl | None = None
    page_url: HttpUrl | None = None
    rss_url: HttpUrl | None = None
    status: Literal["dry_run", "issue_published", "verified", "failed"]
    marker: str


class ModelEndpoint(StrictModel):
    provider: Literal["alibaba", "deepseek", "openai", "ollama"]
    model: str
    timeout_seconds: float = Field(gt=0, le=360)
    max_output_tokens: int = Field(gt=0, le=65536)
    temperature: float = Field(ge=0, lt=2)
    input_cost_cny_per_million: float = Field(ge=0)
    output_cost_cny_per_million: float = Field(ge=0)


class RoleModelConfig(StrictModel):
    primary: ModelEndpoint
    fallback: ModelEndpoint

    @model_validator(mode="after")
    def require_cross_provider_fallback(self) -> RoleModelConfig:
        if self.primary.provider == self.fallback.provider:
            raise ValueError("fallback must use a different provider")
        if self.fallback.provider == "ollama":
            raise ValueError("Ollama cannot be a production fallback")
        return self


class BudgetConfig(StrictModel):
    # The schema ceiling used to be 200, which was sized when the budget was an
    # operating limit. It is a runaway backstop now, and cost is the control
    # that matters; a request cap low enough to stop a working day is the
    # failure mode this whole block keeps producing.
    request_limit: int = Field(gt=0, le=2000)
    input_token_limit: int = Field(gt=0)
    output_token_limit: int = Field(gt=0)
    cost_cny_limit: float = Field(gt=0)


class ModelsConfig(StrictModel):
    budget: BudgetConfig
    roles: dict[ModelRole, RoleModelConfig]


class PipelineConfig(StrictModel):
    timezone: str
    site_base_url: HttpUrl
    repository: str = Field(pattern=r"^[^/]+/[^/]+$")
    artifacts_dir: str
    candidate_limit: int = Field(ge=20, le=200)
    max_research_candidates: int = Field(ge=0, le=30)
    max_release_candidates: int = Field(ge=0, le=30)
    lead_min: int = Field(ge=1, le=8)
    lead_max: int = Field(ge=1, le=8)
    follow_min: int = Field(ge=1, le=12)
    follow_max: int = Field(ge=1, le=12)
    brief_min: int = Field(ge=1, le=16)
    brief_max: int = Field(ge=1, le=16)
    max_research_details: int = Field(ge=0, le=5)
    max_rumor_details: int = Field(ge=0, le=5)
    max_source_details: int = Field(ge=1, le=5)
    tier_a_min_coverage: float = Field(ge=0, le=1)
    collection_window_hours: int = Field(gt=0, le=72)
    cluster_window_hours: int = Field(gt=0, le=96)
    history_window_days: int = Field(gt=0, le=90)

    @model_validator(mode="after")
    def validate_selection_ranges(self) -> PipelineConfig:
        ranges = (
            (self.lead_min, self.lead_max, "lead"),
            (self.follow_min, self.follow_max, "follow"),
            (self.brief_min, self.brief_max, "brief"),
        )
        for minimum, maximum, name in ranges:
            if minimum > maximum:
                raise ValueError(f"{name}_min cannot exceed {name}_max")
        if self.max_research_candidates + self.max_release_candidates >= self.candidate_limit:
            raise ValueError("candidate channel caps must leave room for general news")
        return self


class RunArtifact(StrictModel):
    run_id: str
    target_date: date
    items: list[RawItem]
    health: list[SourceHealth]
    events: list[Event]
    model_runs: list[ModelRun]
    publication: Publication | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
