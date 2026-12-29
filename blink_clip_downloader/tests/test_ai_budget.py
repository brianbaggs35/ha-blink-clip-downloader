"""The monthly AI budget: spending, notices, pausing and the API."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from blink_downloader import ai_budget
from blink_downloader.ai_budget import (
    LIMIT_ID,
    WARNING_ID,
    AIBudget,
    BudgetError,
    BudgetSettings,
    current_month,
    parse_settings,
    price_lookup,
)
from blink_downloader.analysis_queue import AnalysisQueue
from blink_downloader.analyzer import AnalysisResult, MoondreamCloudAnalyzer
from blink_downloader.database import ClipDatabase
from blink_downloader.media_server import MediaServer

# $3 per 1M input tokens and $15 per 1M output tokens.
_PAID_MODEL = "claude-sonnet-4-6"


class _Analyzer:
    """Only what the budget asks an analyzer for."""

    def __init__(
        self,
        provider: str = "anthropic",
        model: str = _PAID_MODEL,
        escalation: _Analyzer | None = None,
    ) -> None:
        self.provider_name = provider
        self._model = model
        self.escalation_analyzer = escalation
        self.rate_limited = False
        self.transient_error = False

    def model_name(self) -> str:
        return self._model

    async def refresh_pricing(self) -> None:
        return None

    def price_for_model(self, model: str) -> tuple[float, float] | None:
        return ai_budget.lookup_model_pricing(model)


def _budget(db: ClipDatabase, analyzer: Any = None, **kwargs: Any) -> AIBudget:
    return AIBudget(db, analyzer or _Analyzer(), **kwargs)  # type: ignore[arg-type]


def _notifying(db: ClipDatabase, analyzer: Any = None) -> tuple[AIBudget, Any]:
    heard = MagicMock()
    heard.announce = AsyncMock(return_value=True)
    heard.dismiss = AsyncMock(return_value=True)
    heard.send = AsyncMock()
    budget = _budget(
        db,
        analyzer,
        announce=heard.announce,
        dismiss=heard.dismiss,
        send_to_channels=heard.send,
    )
    return budget, heard


async def _spend(db: ClipDatabase, dollars: float, provider: str = "anthropic") -> None:
    """Record input tokens worth *dollars* at Sonnet's $3 per 1M."""
    await db.add_ai_spend(provider, _PAID_MODEL, round(dollars / 3 * 1_000_000), 0)


async def _queue_clip(db: ClipDatabase, clip_id: str, age_hours: float = 0) -> None:
    await db.add_clip(
        {"id": clip_id, "camera": "Front Door", "path": f"/clips/{clip_id}.mp4"}
    )
    await db.enqueue_for_analysis(clip_id, "Front Door", f"/clips/{clip_id}.mp4")
    queued = datetime.now(UTC) - timedelta(hours=age_hours)
    assert db._pool is not None
    await db._pool.execute(
        "UPDATE analysis_queue SET queued_at=$1 WHERE clip_id=$2",
        queued.isoformat(),
        clip_id,
    )


# -- settings ----------------------------------------------------------


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        {},
        {"monthly_usd": "10", "at_limit": "warn"},
        {"monthly_usd": True, "at_limit": "warn"},
        {"monthly_usd": -1, "at_limit": "warn"},
        {"monthly_usd": 100_001, "at_limit": "warn"},
        {"monthly_usd": float("nan"), "at_limit": "warn"},
        {"monthly_usd": 10, "at_limit": "stop"},
    ],
)
def test_settings_that_cannot_be_used_are_refused(data: Any) -> None:
    with pytest.raises(BudgetError):
        parse_settings(data)


def test_settings_round_to_cents() -> None:
    parsed = parse_settings({"monthly_usd": 10.005001, "at_limit": "pause"})
    assert parsed == BudgetSettings(10.01, "pause")


async def test_no_file_and_a_damaged_file_both_mean_no_budget(db: ClipDatabase) -> None:
    budget = _budget(db)
    assert budget.settings() == BudgetSettings(0.0, "warn")
    ai_budget.BUDGET_FILE.parent.mkdir(parents=True, exist_ok=True)
    ai_budget.BUDGET_FILE.write_text("{not json")
    assert budget.settings() == BudgetSettings(0.0, "warn")
    ai_budget.BUDGET_FILE.write_text(json.dumps({"monthly_usd": -5}))
    assert budget.settings() == BudgetSettings(0.0, "warn")


async def test_saved_settings_are_read_back(db: ClipDatabase) -> None:
    assert _budget(db).save(BudgetSettings(25.0, "pause"))
    assert _budget(db).settings() == BudgetSettings(25.0, "pause")


async def test_saving_reports_a_file_that_cannot_be_written(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    blocked = tmp_path / "a-file"
    blocked.write_text("")
    monkeypatch.setattr(ai_budget, "BUDGET_FILE", blocked / "ai_budget.json")
    assert not _budget(db).save(BudgetSettings(5.0, "warn"))


# -- the month ---------------------------------------------------------


def test_the_month_is_the_local_one() -> None:
    month = current_month(datetime(2026, 12, 15, 12, tzinfo=UTC))
    assert (month.key, month.name, month.next_start) == (
        "2026-12",
        "December",
        "2027-01-01",
    )
    assert datetime.fromisoformat(month.start).astimezone().day == 1
    assert datetime.fromisoformat(month.end).astimezone().month == 1


def test_a_month_in_the_middle_of_the_year_ends_at_the_next() -> None:
    month = current_month(datetime(2026, 5, 15, tzinfo=UTC))
    assert month.next_start == "2026-06-01"


# -- what was spent ----------------------------------------------------


async def test_spending_is_priced_once_and_keeps_that_price(db: ClipDatabase) -> None:
    await db.add_ai_spend("anthropic", _PAID_MODEL, 1_000_000, 100_000)
    status = await _budget(db).status()
    assert status["spent_usd"] == pytest.approx(3.0 + 1.5)
    # The provider changed since: the row is not priced again.
    later = await _budget(db, _Analyzer("ollama", "llava")).status()
    assert later["spent_usd"] == pytest.approx(4.5)


async def test_local_providers_cost_nothing(db: ClipDatabase) -> None:
    await db.add_ai_spend("ollama", "llava", 1_000_000, 1_000_000)
    await db.add_ai_spend("moondream_local", "moondream", 1_000_000, 0)
    status = await _budget(db, _Analyzer("ollama", "llava")).status()
    assert status["spent_usd"] == 0
    assert status["paid"] is False
    assert status["unpriced_models"] == []


async def test_a_model_without_a_price_is_named_rather_than_counted_as_free(
    db: ClipDatabase,
) -> None:
    await db.add_ai_spend("ollama_cloud", "gpt-oss:120b", 1_000_000, 0)
    status = await _budget(db, _Analyzer("ollama_cloud", "gpt-oss:120b")).status()
    assert status["unpriced_models"] == ["gpt-oss:120b"]
    assert status["can_budget"] is False
    assert status["paid"] is True


async def test_nothing_is_recorded_without_tokens(db: ClipDatabase) -> None:
    await db.add_ai_spend("anthropic", _PAID_MODEL, 0, 0)
    month = current_month()
    assert await db.get_unpriced_ai_spend(month.start, month.end) == []


async def test_last_months_spending_is_not_this_months(db: ClipDatabase) -> None:
    await _spend(db, 3.0)
    assert db._pool is not None
    await db._pool.execute("UPDATE ai_spend SET recorded_at='2000-01-01T00:00:00'")
    assert (await _budget(db).status())["spent_usd"] == 0


def _result(**changes: Any) -> AnalysisResult:
    fields: dict[str, Any] = {
        "clip_id": "c1",
        "camera": "Front Door",
        "model": _PAID_MODEL,
        "provider": "anthropic",
        "response_text": "{}",
        "is_suspicious": False,
        "confidence": 0.1,
        "summary": "",
        "frame_count": 0,
        "analysis_duration": 0.1,
        "analyzed_at": datetime.now(UTC).isoformat(),
        "tokens_prompt": 1_000_000,
    }
    return AnalysisResult(**(fields | changes))


async def test_both_tiers_of_an_analysis_count_and_outlive_the_clip(
    db: ClipDatabase,
) -> None:
    await db.add_clip({"id": "c1", "camera": "Front Door", "path": "/clips/c1.mp4"})
    await db.save_analysis(
        _result(
            escalation_provider="anthropic",
            escalation_model=_PAID_MODEL,
            escalation_tokens_prompt=1_000_000,
        )
    )
    await db.delete_clip("c1")
    await db.clear_ai_usage_stats()
    assert (await _budget(db).status())["spent_usd"] == pytest.approx(6.0)


async def test_assistant_questions_count(db: ClipDatabase) -> None:
    await db.add_assistant_usage("anthropic", _PAID_MODEL, 1_000_000, 0)
    await db.add_assistant_usage("anthropic", _PAID_MODEL, 0, 0)
    assert (await _budget(db).status())["spent_usd"] == pytest.approx(3.0)


async def test_an_upgrade_counts_what_was_already_spent_this_month(
    db: ClipDatabase,
) -> None:
    await db.add_clip({"id": "c1", "camera": "Front Door", "path": "/clips/c1.mp4"})
    await db.add_analysis_result(_result().to_dict())
    assert db._pool is not None
    await db._pool.execute(
        "INSERT INTO assistant_usage "
        "(provider, model, tokens_prompt, tokens_completion, recorded_at) "
        "VALUES ('anthropic', $1, 1000000, 0, $2)",
        _PAID_MODEL,
        datetime.now(UTC).isoformat(),
    )
    for _start_up in range(2):
        upgraded = ClipDatabase(db._dsn)
        await upgraded.init()
        await upgraded.close()
    assert (await _budget(db).status())["spent_usd"] == pytest.approx(6.0)


async def test_a_seeded_row_of_the_local_model_costs_nothing(
    db: ClipDatabase,
) -> None:
    await db.add_ai_spend("", "llava", 1_000_000, 0)
    analyzer = _Analyzer("ollama", "llava", escalation=_Analyzer())
    status = await _budget(db, analyzer).status()
    assert status["spent_usd"] == 0
    assert status["unpriced_models"] == []


async def test_every_configured_tier_is_asked_for_prices() -> None:
    second = _Analyzer("huggingface", "org/model")
    second.price_for_model = lambda model: (  # type: ignore[method-assign]
        (1.0, 2.0) if model == "org/model" else None
    )
    first = _Analyzer(escalation=second)
    first.refresh_pricing = AsyncMock(side_effect=OSError("offline"))  # type: ignore[method-assign]
    lookup = await price_lookup(first)  # type: ignore[arg-type]
    assert lookup("org/model") == (1.0, 2.0)
    assert lookup(_PAID_MODEL) == (3.0, 15.0)
    assert (await price_lookup(None))("unheard-of") is None


# -- levels and pausing ------------------------------------------------


@pytest.mark.parametrize(
    ("spent", "level"), [(1.0, "ok"), (8.5, "warning"), (10.5, "limit")]
)
async def test_levels(db: ClipDatabase, spent: float, level: str) -> None:
    budget = _budget(db)
    budget.save(BudgetSettings(10.0, "warn"))
    await _spend(db, spent)
    status = await budget.status()
    assert status["level"] == level
    assert status["paused"] is False


async def test_pausing_must_be_chosen(db: ClipDatabase) -> None:
    budget = _budget(db)
    budget.save(BudgetSettings(10.0, "pause"))
    await _spend(db, 11.0)
    await _queue_clip(db, "c1")
    status = await budget.status()
    assert status["paused"] is True
    assert status["waiting"] == 1
    assert status["escalation_paused"] is False


async def test_a_free_first_model_keeps_running_and_holds_the_paid_second(
    db: ClipDatabase,
) -> None:
    analyzer = _Analyzer("ollama", "llava", escalation=_Analyzer())
    budget = _budget(db, analyzer)
    budget.save(BudgetSettings(10.0, "pause"))
    await _spend(db, 11.0)
    status = await budget.status()
    assert status["paused"] is False
    assert status["escalation_paused"] is True


# -- notices -----------------------------------------------------------


async def test_each_notice_goes_out_once_even_after_a_restart(
    db: ClipDatabase,
) -> None:
    budget, heard = _notifying(db)
    budget.save(BudgetSettings(10.0, "warn"))
    await budget.check()
    heard.announce.assert_not_awaited()

    await _spend(db, 8.1)
    await budget.check()
    await budget.check()
    restarted, again = _notifying(db)
    await restarted.check()
    assert heard.announce.await_count == 1
    assert heard.send.await_count == 1
    assert heard.announce.await_args.args[2] == WARNING_ID
    again.announce.assert_not_awaited()
    again.send.assert_not_awaited()


async def test_the_limit_notice_takes_the_warnings_place(db: ClipDatabase) -> None:
    budget, heard = _notifying(db)
    budget.save(BudgetSettings(10.0, "warn"))
    await _spend(db, 8.5)
    await budget.check()
    await _spend(db, 3.0)
    await budget.check()
    heard.dismiss.assert_awaited_once_with(WARNING_ID)
    message, _title, notification_id = heard.announce.await_args.args
    assert notification_id == LIMIT_ID
    assert "still being analyzed" in message


async def test_a_pause_is_announced_and_taken_down_when_the_budget_is_raised(
    db: ClipDatabase,
) -> None:
    budget, heard = _notifying(db)
    budget.save(BudgetSettings(10.0, "pause"))
    await _spend(db, 11.0)
    await budget.check()
    message, title, _notification_id = heard.announce.await_args.args
    assert title == "Blink Downloader: AI Analysis Paused"
    assert "not marked clear" in message

    budget.save(BudgetSettings(100.0, "pause"))
    await budget.check()
    heard.dismiss.assert_awaited_with(LIMIT_ID)


async def test_a_held_back_second_model_is_announced(db: ClipDatabase) -> None:
    budget, heard = _notifying(db, _Analyzer("ollama", "llava", escalation=_Analyzer()))
    budget.save(BudgetSettings(10.0, "pause"))
    await _spend(db, 11.0)
    await budget.check()
    assert "escalation" in heard.announce.await_args.args[0]


async def test_what_cannot_be_delivered_is_tried_again(db: ClipDatabase) -> None:
    budget, heard = _notifying(db)
    heard.announce.return_value = False
    heard.send.side_effect = OSError("down")
    budget.save(BudgetSettings(10.0, "warn"))
    await _spend(db, 9.0)
    await budget.check()
    await budget.check()
    assert heard.announce.await_count == 2
    assert heard.send.await_count == 1

    heard.announce.return_value = True
    heard.dismiss.return_value = False
    await budget.check()
    budget.save(BudgetSettings(0.0, "warn"))
    await budget.check()
    await budget.check()
    # A dismissal that failed is repeated.
    assert heard.dismiss.await_count == 2


async def test_resuming_sets_aside_clips_that_waited_over_a_day(
    db: ClipDatabase,
) -> None:
    budget = _budget(db)
    budget.save(BudgetSettings(10.0, "pause"))
    await _spend(db, 11.0)
    await budget.check()
    for clip_id, age in (("old", 30), ("new", 1)):
        await _queue_clip(db, clip_id, age)

    budget.save(BudgetSettings(100.0, "pause"))
    await budget.check()
    assert [r["clip_id"] for r in await db.get_pending_analysis()] == ["new"]
    failed = await db.get_failed_analysis_queue()
    assert [r["clip_id"] for r in failed] == ["old"]
    assert failed[0]["error_message"] == ai_budget.BACKLOG_REASON


async def test_a_queue_that_never_paused_keeps_its_backlog(db: ClipDatabase) -> None:
    budget = _budget(db)
    await _queue_clip(db, "old", 100)
    await budget.check()
    assert len(await db.get_pending_analysis()) == 1


# -- the analysis queue ------------------------------------------------


def _queue(db: ClipDatabase, analyzer: Any, budget: AIBudget) -> AnalysisQueue:
    queue = AnalysisQueue(analyzer, db, None, budget=budget)
    queue._running = True
    return queue


def _analyzing(analyzer: _Analyzer, **changes: Any) -> AsyncMock:
    async def analyze_clip(**kwargs: Any) -> AnalysisResult:
        return _result(clip_id=kwargs["clip_id"], **changes)

    analyze = AsyncMock(side_effect=analyze_clip)
    analyzer.analyze_clip = analyze  # type: ignore[attr-defined]
    return analyze


async def test_the_queue_stops_at_the_limit_part_way_through_a_batch(
    db: ClipDatabase,
) -> None:
    analyzer = _Analyzer()
    budget = _budget(db, analyzer)
    budget.save(BudgetSettings(5.0, "pause"))
    for clip_id in ("a", "b", "c"):
        await _queue_clip(db, clip_id)
    # $3 a clip: the second takes the month past $5.
    analyze = _analyzing(analyzer)
    await _queue(db, analyzer, budget)._process_pending()
    assert analyze.await_count == 2
    assert (await db.get_queue_counts())["pending"] == 1
    assert await db.get_analysis_for_clip("a") is None
    assert analyze.await_args is not None
    assert "allow_escalation" not in analyze.await_args.kwargs


async def test_the_queue_holds_back_only_the_paid_second_model(
    db: ClipDatabase,
) -> None:
    analyzer = _Analyzer("ollama", "llava", escalation=_Analyzer())
    budget = _budget(db, analyzer)
    budget.save(BudgetSettings(5.0, "pause"))
    await _spend(db, 6.0)
    await _queue_clip(db, "a")
    analyze = _analyzing(analyzer, provider="ollama", model="llava")
    await _queue(db, analyzer, budget)._process_pending()
    assert analyze.await_args is not None
    assert analyze.await_args.kwargs["allow_escalation"] is False


async def test_the_queue_loop_checks_the_budget_and_analyzes_nothing_paused(
    db: ClipDatabase,
) -> None:
    analyzer = _Analyzer()
    analyzer.health_check = AsyncMock(return_value=True)  # type: ignore[attr-defined]
    budget, heard = _notifying(db, analyzer)
    budget.save(BudgetSettings(5.0, "pause"))
    await _spend(db, 6.0)
    await _queue_clip(db, "a")
    queue = AnalysisQueue(analyzer, db, None, check_interval=0, budget=budget)  # type: ignore[arg-type]

    async def stop_after_one(*_args: Any) -> None:
        queue.stop()

    heard.send.side_effect = stop_after_one
    await queue.start()
    analyzer.health_check.assert_not_awaited()  # type: ignore[attr-defined]
    assert (await db.get_queue_counts())["pending"] == 1


# -- the API -----------------------------------------------------------


async def _client(db: ClipDatabase, **kwargs: Any) -> TestClient:
    client = TestClient(TestServer(MediaServer(db=db, port=0, **kwargs)._build_app()))
    await client.start_server()
    return client


async def test_without_ai_there_is_no_budget(db: ClipDatabase) -> None:
    client = await _client(db)
    try:
        assert await (await client.get("/api/ai/budget")).json() == {"enabled": False}
        refused = await client.put("/api/ai/budget", json={})
        assert refused.status == 400
    finally:
        await client.close()


async def test_the_budget_is_read_and_saved_over_the_api(
    db: ClipDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    budget = _budget(db)
    client = await _client(db, ai_budget=budget)
    try:
        first = await (await client.get("/api/ai/budget")).json()
        assert (first["level"], first["monthly_usd"]) == ("off", 0)

        await _spend(db, 9.0)
        saved = await client.put(
            "/api/ai/budget", json={"monthly_usd": 10, "at_limit": "pause"}
        )
        assert saved.status == 200
        assert (await saved.json())["level"] == "warning"
        assert budget.settings() == BudgetSettings(10.0, "pause")

        bad = await client.put("/api/ai/budget", json={"monthly_usd": "lots"})
        assert bad.status == 400
        assert "lots" not in await bad.text()
        not_json = await client.put("/api/ai/budget", data=b"{")
        assert not_json.status == 400
        # Nested too deeply for Python's JSON parser.
        too_deep = await client.put("/api/ai/budget", data=b"[" * 100_000)
        assert too_deep.status == 400

        monkeypatch.setattr(budget, "save", lambda _settings: False)
        failed = await client.put(
            "/api/ai/budget", json={"monthly_usd": 10, "at_limit": "warn"}
        )
        assert failed.status == 500
    finally:
        await client.close()


async def test_a_database_that_is_not_connected_has_nothing_to_report() -> None:
    offline = ClipDatabase("postgresql://unused")
    await offline.add_ai_spend("anthropic", _PAID_MODEL, 1, 1)
    await offline.set_ai_spend_costs([(1, 1.0)])
    assert await offline.get_unpriced_ai_spend("a", "b") == []
    assert await offline.get_ai_spend_total("a", "b") == 0.0
    assert await offline.set_aside_waiting_analyses(24, "why") == 0


# -- the providers -----------------------------------------------------


def test_moondream_cloud_prices_its_own_models_only() -> None:
    analyzer = MoondreamCloudAnalyzer(api_key="key", prompt="p")
    assert analyzer.price_for_model(analyzer.model_name()) == analyzer.model_pricing()
    assert analyzer.price_for_model(_PAID_MODEL) == (3.0, 15.0)


async def test_the_second_model_is_not_asked_when_it_is_held_back() -> None:
    analyzer = MoondreamCloudAnalyzer(api_key="key", prompt="p")
    second = MagicMock()
    analyzer.set_escalation_analyzer(second)
    analyzer._allow_escalation = False
    verdict = '{"suspicious": true, "confidence": 0.9, "summary": "x"}'
    assert await analyzer._maybe_escalate([b"frame"], "prompt", verdict) == verdict
    second.run_tier_call.assert_not_called()
