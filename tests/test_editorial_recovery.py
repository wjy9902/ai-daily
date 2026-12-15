"""Editorial preferences may change placement, never the evidence requirements."""

from pathlib import Path

import factories
import pytest
from pydantic import HttpUrl, ValidationError
from test_content import PlanningGateway, numbered_event, valid_global_plan
from test_pipeline import _audit_event

from ai_daily.composer import build_full_publication
from ai_daily.config import load_config
from ai_daily.degradation import DegradationTracker, FailureClass
from ai_daily.models import EditorialPlan, EditorialTier, SourceChannel, SourceTier
from ai_daily.pipeline import _detail_evidence_audit, _prepare_details
from ai_daily.planning import EditorialPlanOutput, plan_digest, validate_editorial_plan
from ai_daily.publication import PublicationLevel

LEAD = EditorialTier.LEAD
FOLLOW = EditorialTier.FOLLOW
BRIEF = EditorialTier.BRIEF


@pytest.mark.parametrize("count", [1, 2, 12, 31])
async def test_single_topic_and_missing_sections_are_valid(count: int) -> None:
    selections = [factories.selection(i, tier=FOLLOW, importance=i) for i in range(count)]
    plan = EditorialPlan(selections=selections)
    result = await plan_digest(
        PlanningGateway(plan),  # type: ignore[arg-type]
        [numbered_event(i) for i in range(count)],
        [factories.judge_decision(i) for i in range(count)],
        load_config().pipeline,
    )
    assert [s.importance for s in result.selections] == list(reversed(range(count)))
    assert not result.today_highlight and not result.editor_viewpoint


@pytest.mark.parametrize("category", ["前沿研究", "前瞻与传闻"])
async def test_category_targets_do_not_reject_or_erase_important_stories(category: str) -> None:
    plan = valid_global_plan()
    for selection in plan.selections:
        selection.category = category
        selection.headline = "据报道，" + selection.headline
    result = await plan_digest(
        PlanningGateway(plan),  # type: ignore[arg-type]
        [numbered_event(i) for i in range(17)],
        [factories.judge_decision(i) for i in range(17)],
        load_config().pipeline,
    )
    assert len(result.selections) == 17
    if category == "前瞻与传闻":
        assert all(s.tier != LEAD for s in result.selections)


@pytest.mark.parametrize("envelope", ["json", "arguments"])
def test_shorten_at_sentence_boundary_drop_only_unusable_copy(envelope: str) -> None:
    choice = factories.selection().model_dump(exclude={"tier"})
    answer = {
        "follow": [
            {**choice, "brief": "更新已上线。" + "文" * 320},
            {**choice, "event_id": "event-1", "brief": "文" * 321},
        ],
        "editor_viewpoint": [{"text": "没有引用的观点"}],
    }
    output = EditorialPlanOutput.model_validate({envelope: answer})
    assert [s.brief for s in output.follow] == ["更新已上线。"]
    assert not output.editor_viewpoint
    with pytest.raises(ValidationError):
        EditorialPlanOutput.model_validate({"follow": [{**choice, "evidence_ids": []}]})


def test_empty_or_unverified_selections_cannot_pass() -> None:
    with pytest.raises(ValidationError):
        EditorialPlan(selections=[])
    plan = EditorialPlan(selections=[factories.selection()])
    plan.selections[0].evidence_ids = ["event-1-1"]
    with pytest.raises(ValueError, match="unknown evidence"):
        validate_editorial_plan(plan, [numbered_event(0)])


@pytest.mark.parametrize(
    ("second_url", "second_text", "passed"),
    [
        ("https://other.org/a", "y" * 400, True),
        ("https://other.org/a", "y" * 399, False),
        ("https://other.org/a", "x" * 400, False),
        ("https://news.example.com/a", "y" * 400, False),
    ],
)
def test_count_distinct_evidence_once(second_url: str, second_text: str, passed: bool) -> None:
    event = _audit_event(0, [400, 400])
    event.items[1].url = HttpUrl(second_url)
    event.items[1].summary = second_text
    plan = EditorialPlan(selections=[factories.selection()])
    assert _detail_evidence_audit(plan, [event])[0]["passed"] is passed


@pytest.mark.parametrize("replacements", [1, 2])
def test_multiple_weak_details_do_not_block_each_other(tmp_path: Path, replacements: int) -> None:
    plan = valid_global_plan()
    available = {9, 10} if replacements == 2 else {9}
    strong = {0, 1, 2, 3, 6, 7, 8} | available
    events = [_audit_event(i, [900 if i in strong else 100]) for i in range(17)]
    tracker = DegradationTracker()
    result = _prepare_details(plan, events, tracker, tmp_path)
    ids = {s.event_id for s in result.selections if s.tier != BRIEF}
    assert ids == {f"event-{i}" for i in strong}
    assert len(result.selections) == 17
    assert all(item["passed"] for item in _detail_evidence_audit(result, events))
    assert (FailureClass.DETAIL_EVIDENCE_THIN in tracker.failures) == (replacements == 1)


@pytest.mark.parametrize("eligible", [True, False])
def test_lead_replacement_checks_corroboration_and_rumors(tmp_path: Path, eligible: bool) -> None:
    events = [_audit_event(i, [900 if i else 100]) for i in range(4)]
    events[1].items[0].source_tier = SourceTier.B
    events[1].items[0].source_channel = SourceChannel.NEWS
    plan = EditorialPlan(
        selections=[
            factories.selection(i, tier=BRIEF if i else LEAD, importance=95 - i)
            for i in range(4 if eligible else 3)
        ]
    )
    plan.selections[2].category = "前瞻与传闻"
    plan.selections[2].headline = "据报道，厂商正在测试新版本"
    result = _prepare_details(plan, events, DegradationTracker(), tmp_path)
    assert [s.event_id for s in result.selections if s.tier == LEAD] == (
        ["event-3"] if eligible else []
    )
    assert result.selections[0].tier == (LEAD if eligible else FOLLOW)
    assert result.selections[0].event_id == ("event-3" if eligible else "event-1")


@pytest.mark.parametrize("survivors", [[1], [], [0, 1]])
def test_highlights_only_include_final_leads(survivors: list[int]) -> None:
    plan = factories.plan([factories.selection(i) for i in range(2)])
    issue = build_full_publication(
        factories.TARGET_DATE,
        plan,
        [factories.draft(i) for i in survivors],
        [factories.event(i) for i in range(2)],
        DegradationTracker(),
    )
    assert issue.marker_is_valid()
    if survivors:
        assert issue.highlight == "；".join(s.headline for s in issue.details)
    else:
        assert issue.level == PublicationLevel.L2A
        assert len(issue.briefs) == 2


def test_cited_sources_are_never_cut_off_at_three_links() -> None:
    event = factories.event()
    event.items.extend(factories.raw_item(i) for i in range(1, 5))
    draft = factories.draft()
    draft.facts = [
        draft.facts[0].model_copy(update={"evidence_id": f"event-0-{i}"}) for i in range(2, 6)
    ]
    draft.evidence_ids = [f"event-0-{i}" for i in range(1, 6)]
    issue = build_full_publication(
        factories.TARGET_DATE,
        factories.plan([factories.selection()]),
        [draft],
        [event],
        DegradationTracker(),
    )
    assert [ref.url for ref in issue.details[0].sources] == [item.url for item in event.items]


async def test_enrichment_uses_all_five_evidence_candidates() -> None:
    from ai_daily.sources import Collector

    event = _audit_event(0, [2100] * 6)
    collector = Collector()
    try:
        audit = await collector.enrich_event_content([event], [], {event.event_id})
    finally:
        await collector.aclose()
    assert len(audit) == 5
    assert all(row["status"] == "existing_full_text" for row in audit)


@pytest.mark.parametrize("reverse", [True, False])
def test_whitespace_in_repost_does_not_inflate_evidence(reverse: bool) -> None:
    event = _audit_event(0, [410, 399])
    event.items[1].url = HttpUrl("https://other.org/repost")
    event.items[1].summary = "x" * 200 + "\n" * 25 + "x" * 199
    if reverse:
        event.items.reverse()
    plan = EditorialPlan(selections=[factories.selection()])
    audit = _detail_evidence_audit(plan, [event])[0]
    assert audit["passed"] is False
    assert audit["usable_chars"] == 410


@pytest.mark.parametrize("tier", [BRIEF, FOLLOW])
def test_editorial_briefs_keep_the_cited_fifth_source(tier: EditorialTier) -> None:
    event = factories.event()
    event.items.extend(factories.raw_item(i) for i in range(1, 5))
    selection = factories.selection(tier=tier)
    selection.evidence_ids = ["event-0-5"]
    plan = EditorialPlan(selections=[selection])
    issue = build_full_publication(factories.TARGET_DATE, plan, [], [event], DegradationTracker())
    assert [ref.url for ref in issue.briefs[0].sources] == [event.items[4].url]
