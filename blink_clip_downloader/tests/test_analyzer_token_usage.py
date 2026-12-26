"""A clip's token usage is the total of every model call made for it.

The ``sequential`` strategy calls the model once per frame and an escalation
adds a second model, so each provider has to add to the counters rather than
overwrite them, and the counters have to start at zero for every clip. Only
the transport is faked here: each provider's own request and response handling
runs.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from blink_downloader.analyzer import (
    AnthropicAnalyzer,
    BaseAnalyzer,
    ClipAnalyzer,
    HuggingFaceAnalyzer,
    MoondreamCloudAnalyzer,
    OllamaCloudAnalyzer,
    OpenAIAnalyzer,
    ReplicateAnalyzer,
)
from blink_downloader.model_catalog import ReplicateInputPlan

_CLEAR = '{"suspicious": false, "confidence": 0.1, "description": "Empty scene"}'
_SUSPICIOUS = (
    '{"suspicious": true, "confidence": 0.9, "description": "Person at the door"}'
)
_FRAMES = [b"\xff\xd8" + bytes([shade]) * 30 + b"\xff\xd9" for shade in (0, 16, 32)]
#: (prompt, completion) reported for the first, second and third call.
_USAGE = [(100, 10), (200, 20), (400, 40)]
_TOTAL = (700, 70)


def _response(payload: dict[str, Any]) -> MagicMock:
    """An aiohttp response, usable as ``async with session.post(...)``."""
    resp = MagicMock()
    resp.status = 200
    resp.json = AsyncMock(return_value=payload)
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=resp)
    context.__aexit__ = AsyncMock(return_value=False)
    return context


def _ollama_reply(prompt: int, completion: int, content: str = _CLEAR) -> MagicMock:
    return _response(
        {
            "message": {"content": content},
            "prompt_eval_count": prompt,
            "eval_count": completion,
        }
    )


def _with_session(analyzer: BaseAnalyzer, post: Any) -> None:
    session = MagicMock()
    session.post = post
    analyzer._get_session = lambda: session  # type: ignore[attr-defined]


def _openai_reply(prompt: int, completion: int, text: str = _CLEAR) -> Any:
    usage = SimpleNamespace(
        prompt_tokens=prompt,
        completion_tokens=completion,
        prompt_tokens_details=SimpleNamespace(cached_tokens=0),
    )
    choice = SimpleNamespace(
        message=SimpleNamespace(content=text), finish_reason="stop"
    )
    return SimpleNamespace(usage=usage, choices=[choice])


def _anthropic_reply(
    prompt: int, completion: int, cache_read: int = 0, text: str = _CLEAR
) -> Any:
    usage = SimpleNamespace(
        input_tokens=prompt - cache_read,
        output_tokens=completion,
        cache_read_input_tokens=cache_read,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(
        usage=usage,
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason="end_turn",
    )


def _ollama(cls: type[ClipAnalyzer] = ClipAnalyzer) -> BaseAnalyzer:
    if cls is OllamaCloudAnalyzer:
        analyzer: ClipAnalyzer = OllamaCloudAnalyzer(
            api_key="key", model="qwen", prompt="p", frame_strategy="sequential"
        )
    else:
        analyzer = ClipAnalyzer(
            ollama_url="http://localhost:11434",
            model="llava",
            prompt="p",
            frame_strategy="sequential",
        )
    _with_session(analyzer, MagicMock(side_effect=[_ollama_reply(*u) for u in _USAGE]))
    return analyzer


def _ollama_cloud() -> BaseAnalyzer:
    return _ollama(OllamaCloudAnalyzer)


def _openai_compatible(
    cls: type[OpenAIAnalyzer | HuggingFaceAnalyzer], model: str
) -> BaseAnalyzer:
    analyzer = cls(api_key="key", model=model, prompt="p", frame_strategy="sequential")
    client = MagicMock()
    client.chat.completions.create = AsyncMock(
        side_effect=[_openai_reply(*u) for u in _USAGE]
    )
    analyzer._client = client
    return analyzer


def _openai() -> BaseAnalyzer:
    return _openai_compatible(OpenAIAnalyzer, "gpt-4o-mini")


def _huggingface() -> BaseAnalyzer:
    return _openai_compatible(HuggingFaceAnalyzer, "org/model")


def _anthropic() -> BaseAnalyzer:
    analyzer = AnthropicAnalyzer(
        api_key="key",
        model="claude-haiku-4-5",
        prompt="p",
        frame_strategy="sequential",
    )
    client = MagicMock()
    client.messages.create = AsyncMock(
        side_effect=[_anthropic_reply(*u) for u in _USAGE]
    )
    analyzer._client = client
    return analyzer


def _replicate() -> BaseAnalyzer:
    analyzer = ReplicateAnalyzer(
        api_key="key", model="owner/model", prompt="p", frame_strategy="sequential"
    )
    plan = ReplicateInputPlan(
        images_field="images",
        images_are_list=True,
        prompt_field="prompt",
        system_field="",
        max_tokens_field="",
    )
    analyzer._load_plan = AsyncMock(return_value=plan)  # type: ignore[method-assign]
    analyzer._create = AsyncMock(  # type: ignore[method-assign]
        side_effect=[_prediction(*u) for u in _USAGE]
    )
    return analyzer


def _prediction(prompt: int, completion: int, text: str = _CLEAR) -> dict[str, Any]:
    return {
        "status": "succeeded",
        "output": text,
        "metrics": {"input_token_count": prompt, "output_token_count": completion},
    }


async def _analyze(analyzer: BaseAnalyzer) -> Any:
    analyzer.extract_frames = AsyncMock(return_value=list(_FRAMES))  # type: ignore[method-assign]
    return await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")


@pytest.mark.parametrize(
    "build",
    [_ollama, _ollama_cloud, _openai, _huggingface, _anthropic, _replicate],
    ids=["ollama", "ollama_cloud", "openai", "huggingface", "anthropic", "replicate"],
)
async def test_a_sequential_clip_counts_every_frames_call(build: Any) -> None:
    result = await _analyze(build())
    used = (result.tokens_prompt, result.tokens_completion)

    assert used == _TOTAL


@pytest.mark.parametrize("build", [_ollama, _replicate], ids=["ollama", "replicate"])
async def test_one_clips_tokens_never_carry_into_the_next(build: Any) -> None:
    analyzer = build()
    first = await _analyze(analyzer)
    if isinstance(analyzer, ReplicateAnalyzer):
        analyzer._create.side_effect = [_prediction(1, 1)] * 3  # type: ignore[attr-defined]
    else:
        _with_session(
            analyzer, MagicMock(side_effect=[_ollama_reply(1, 1) for _ in _FRAMES])
        )
    second = await _analyze(analyzer)

    used_first = (first.tokens_prompt, first.tokens_completion)
    used_second = (second.tokens_prompt, second.tokens_completion)

    assert used_first == _TOTAL
    assert used_second == (3, 3)


async def test_moondream_cloud_estimates_add_up_over_every_frame() -> None:
    analyzer = MoondreamCloudAnalyzer(
        api_key="key", prompt="p", frame_strategy="sequential"
    )
    queries: list[str] = []

    def post(url: str, **kwargs: Any) -> MagicMock:
        if url.endswith("/detect"):
            return _response(
                {"objects": [{"x_min": 0.1, "x_max": 0.2, "y_min": 0.1, "y_max": 0.2}]}
            )
        if url.endswith("/caption"):
            return _response({"caption": "c" * 40})
        queries.append(kwargs["json"]["question"])
        return _response({"answer": _CLEAR})

    _with_session(analyzer, post)
    result = await _analyze(analyzer)

    image = analyzer._IMAGE_TOKENS_PER_FRAME
    assert len(queries) == len(_FRAMES)
    assert result.tokens_prompt == sum(
        2 * image + max(1, len(question) // 4) for question in queries
    )
    assert result.tokens_completion == len(_FRAMES) * (10 + len(_CLEAR) // 4)


async def test_an_escalation_models_tokens_stay_apart_and_start_over_each_clip() -> (
    None
):
    """Tier 2 never runs ``analyze_clip``, so nothing else zeroes its counters."""
    tier1 = ClipAnalyzer(ollama_url="http://localhost:11434", model="llava", prompt="p")
    _with_session(
        tier1,
        MagicMock(side_effect=lambda *_a, **_k: _ollama_reply(100, 10, _SUSPICIOUS)),
    )
    tier2 = AnthropicAnalyzer(api_key="key", model="claude-haiku-4-5", prompt="p")
    client = MagicMock()
    client.messages.create = AsyncMock(
        return_value=_anthropic_reply(500, 50, text=_SUSPICIOUS)
    )
    tier2._client = client
    tier1.set_escalation_analyzer(tier2)

    for _clip in range(2):
        result = await _analyze(tier1)
        assert (result.tokens_prompt, result.tokens_completion) == (100, 10)
        assert result.escalation_tokens_prompt == 500
        assert result.escalation_tokens_completion == 50


@pytest.mark.parametrize(
    "content",
    ["", '{"suspicious": true, "confidence": 0.9, "descri'],
    ids=["empty", "cut off"],
)
async def test_an_unusable_escalation_answer_is_still_paid_for(content: str) -> None:
    tier1 = ClipAnalyzer(ollama_url="http://localhost:11434", model="llava", prompt="p")
    _with_session(
        tier1,
        MagicMock(side_effect=lambda *_a, **_k: _ollama_reply(100, 10, _SUSPICIOUS)),
    )
    tier2 = OllamaCloudAnalyzer(api_key="key", model="qwen", prompt="p")
    _with_session(
        tier2,
        MagicMock(side_effect=lambda *_a, **_k: _ollama_reply(500, 50, content)),
    )
    tier1.set_escalation_analyzer(tier2)

    result = await _analyze(tier1)

    assert result.summary == "Person at the door"  # tier 1's verdict stands
    assert result.escalation_model == "qwen"
    assert result.escalation_tokens_prompt == 500
    assert result.escalation_tokens_completion == 50


async def test_cached_tokens_add_up_over_every_call() -> None:
    analyzer = _anthropic()
    analyzer._client.messages.create = AsyncMock(  # type: ignore[attr-defined]
        side_effect=[_anthropic_reply(p, c, cache_read=50) for p, c in _USAGE]
    )

    result = await _analyze(analyzer)

    assert result.tokens_prompt == _TOTAL[0]
    assert analyzer._cache_summary_token() == " cache=150r/0w"


# ---------------------------------------------------------------------------
# A failed analysis was still paid for
# ---------------------------------------------------------------------------


def _tier(
    *replies: MagicMock, frame_strategy: str = "all", model: str = "llava"
) -> ClipAnalyzer:
    analyzer = ClipAnalyzer(
        ollama_url="http://localhost:11434",
        model=model,
        prompt="p",
        frame_strategy=frame_strategy,
    )
    _with_session(analyzer, MagicMock(side_effect=list(replies)))
    return analyzer


def _spy_database(analyzer: BaseAnalyzer) -> AsyncMock:
    database = AsyncMock()
    analyzer._db = database
    analyzer._lookup_scene_baseline = AsyncMock(  # type: ignore[method-assign]
        return_value=(None, None, False)
    )
    analyzer.extract_frames = AsyncMock(return_value=list(_FRAMES))  # type: ignore[method-assign]
    database.current_camera_name = lambda camera: camera
    return database


async def test_an_answer_with_no_verdict_records_what_it_cost() -> None:
    analyzer = _tier(_ollama_reply(100, 10, '{"description": "A person is'))
    database = _spy_database(analyzer)

    with pytest.raises(RuntimeError, match="gave no verdict"):
        await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    assert database.add_failed_analysis_usage.await_args_list[0].args == (
        "ollama",
        "llava",
        100,
        10,
    )


async def test_one_unanswered_frame_records_every_frames_tokens() -> None:
    replies = [
        _ollama_reply(100, 10),
        _ollama_reply(200, 20, ""),
        _ollama_reply(400, 40),
    ]
    analyzer = _tier(*replies, frame_strategy="sequential")
    database = _spy_database(analyzer)

    with pytest.raises(RuntimeError, match="empty response"):
        await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    assert database.add_failed_analysis_usage.await_args_list[0].args[2:] == _TOTAL


async def test_a_failure_after_the_second_opinion_records_both_models() -> None:
    analyzer = _tier(_ollama_reply(100, 10, _SUSPICIOUS))
    analyzer._escalation_analyzer = _tier(_ollama_reply(500, 50), model="qwen")
    database = _spy_database(analyzer)
    analyzer._adjust_verdict = MagicMock(side_effect=OSError("disk"))  # type: ignore[method-assign]

    with pytest.raises(OSError, match="disk"):
        await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    first, second = database.add_failed_analysis_usage.await_args_list
    assert first.args == ("ollama", "llava", 100, 10)
    assert first.kwargs == {}
    assert second.args == ("ollama", "qwen", 500, 50)
    assert second.kwargs == {"escalated": True}


async def test_a_cancelled_analysis_records_what_it_cost() -> None:
    analyzer = _tier(_ollama_reply(100, 10))
    database = _spy_database(analyzer)
    analyzer._adjust_verdict = MagicMock(side_effect=asyncio.CancelledError)  # type: ignore[method-assign]

    with pytest.raises(asyncio.CancelledError):
        await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    assert database.add_failed_analysis_usage.await_args_list[0].args[2:] == (100, 10)


async def test_a_successful_analysis_records_no_failed_usage() -> None:
    analyzer = _tier(_ollama_reply(100, 10))
    database = _spy_database(analyzer)

    await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    database.add_failed_analysis_usage.assert_not_awaited()


async def test_failing_to_record_does_not_hide_why_the_analysis_failed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    analyzer = _tier(_ollama_reply(100, 10, ""))
    database = _spy_database(analyzer)
    database.add_failed_analysis_usage.side_effect = OSError("database gone")

    with pytest.raises(RuntimeError, match="empty response"):
        await analyzer.analyze_clip("/clips/a.mp4", "a", "Front Door")

    assert "database gone" in caplog.text


async def test_one_failed_replicate_frame_does_not_lose_the_others_tokens() -> None:
    """A one-image model is asked once per frame: the frames answered before one
    request fails have been billed."""
    analyzer = ReplicateAnalyzer(api_key="key", model="owner/model", prompt="p")
    plan = ReplicateInputPlan(
        images_field="image",
        images_are_list=False,
        prompt_field="prompt",
        system_field="",
        max_tokens_field="",
    )
    analyzer._load_plan = AsyncMock(return_value=plan)  # type: ignore[method-assign]
    analyzer._create = AsyncMock(  # type: ignore[method-assign]
        side_effect=[
            _prediction(100, 10),
            _prediction(200, 20),
            {"status": "failed", "error": "boom"},
        ]
    )

    assert await analyzer._call_model(list(_FRAMES), "p") == ""

    assert (analyzer.last_prompt_tokens, analyzer.last_completion_tokens) == (300, 30)
