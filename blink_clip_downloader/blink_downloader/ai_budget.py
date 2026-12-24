"""A monthly limit on what paid AI providers may cost.

The amount and what happens when it is reached are set on the AI Usage tab.
Costs are estimates: the tokens in the ``ai_spend`` ledger at the provider's
list price. At 80% and at 100% a notice goes out once, and with "pause"
chosen the analysis queue stops making paid calls until the next local month
or a larger budget. Anything a person asks for still runs.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .model_catalog import lookup_model_pricing

if TYPE_CHECKING:
    from .analyzer import BaseAnalyzer
    from .database import ClipDatabase

_LOGGER = logging.getLogger(__name__)

BUDGET_FILE = Path("/data/ai_budget.json")
BUDGET_STATE_FILE = Path("/data/ai_budget_state.json")

#: Providers that run on the owner's own hardware and cost nothing per call.
FREE_PROVIDERS = frozenset({"ollama", "moondream_local"})

WARN = "warn"
PAUSE = "pause"
MAX_MONTHLY_USD = 100_000.0
WARNING_SHARE = 0.8

#: When analysis resumes, clips that have waited longer than this are set
#: aside, so a long pause neither delays new alerts behind old footage nor
#: spends the new budget on it.
BACKLOG_HOURS = 24
BACKLOG_REASON = (
    "Not analyzed: AI analysis was paused at the monthly budget for more than "
    "a day after this clip arrived. Retry it to have it analyzed."
)

WARNING_ID = "blink_downloader_ai_budget_warning"
LIMIT_ID = "blink_downloader_ai_budget_limit"


@dataclass(frozen=True)
class BudgetSettings:
    """What the owner chose. A budget of 0 is no budget."""

    monthly_usd: float = 0.0
    at_limit: str = WARN


class BudgetError(ValueError):
    """A budget setting that cannot be used."""


def parse_settings(data: Any) -> BudgetSettings:
    """*data* as settings, or :class:`BudgetError` saying what is wrong."""
    if not isinstance(data, dict):
        raise BudgetError("Expected an object")
    amount = data.get("monthly_usd")
    # bool is an int to Python and would otherwise be read as $1.
    if isinstance(amount, bool) or not isinstance(amount, (int, float)):
        raise BudgetError("monthly_usd must be a number")
    if not 0 <= amount <= MAX_MONTHLY_USD:
        raise BudgetError(f"monthly_usd must be from 0 to {MAX_MONTHLY_USD:.0f}")
    at_limit = data.get("at_limit")
    if at_limit not in (WARN, PAUSE):
        raise BudgetError(f"at_limit must be {WARN!r} or {PAUSE!r}")
    return BudgetSettings(round(float(amount), 2), at_limit)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        _LOGGER.warning("Could not read %s", path.name, exc_info=True)
        return None


def _write_json(path: Path, data: Any) -> bool:
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(path)
    except OSError:
        _LOGGER.warning("Could not write %s", path.name, exc_info=True)
        return False
    return True


@dataclass(frozen=True)
class Month:
    """One local calendar month, with its bounds as UTC ISO-8601 instants."""

    key: str
    start: str
    end: str
    name: str
    next_start: str


def current_month(now: datetime | None = None) -> Month:
    """The month it is in the add-on's local time zone."""
    local = (now or datetime.now(UTC)).astimezone()
    following = (
        (local.year + 1, 1) if local.month == 12 else (local.year, local.month + 1)
    )
    # A naive datetime's astimezone() takes the offset in force on that day,
    # so a daylight-saving change within the month is handled.
    first = datetime(local.year, local.month, 1).astimezone()
    after = datetime(*following, 1).astimezone()
    return Month(
        key=f"{local.year}-{local.month:02d}",
        start=first.astimezone(UTC).isoformat(),
        end=after.astimezone(UTC).isoformat(),
        name=f"{first:%B}",
        next_start=f"{after:%Y-%m-%d}",
    )


async def price_lookup(
    analyzer: BaseAnalyzer | None,
) -> Callable[[str], tuple[float, float] | None]:
    """The function that prices a model name found in the usage rows.

    The configured analyzers get the first say, the static tables
    (``lookup_model_pricing``) the rest: a provider that learns its rates
    from its own API (Hugging Face) knows them for every model it serves,
    which no table in this repo could. Tier 2 is asked too, since its rows
    carry its own model name.
    """
    analyzers: list[BaseAnalyzer] = []
    if analyzer is not None:
        analyzers.append(analyzer)
        if analyzer.escalation_analyzer is not None:
            analyzers.append(analyzer.escalation_analyzer)
    for each in analyzers:
        try:
            await each.refresh_pricing()
        except Exception:
            # Prices are a courtesy; a provider that cannot load its own must
            # cost a row its figure, not the page.
            _LOGGER.warning(
                "Could not load %s's prices; its rows show no cost",
                each.provider_name,
                exc_info=True,
            )

    def lookup(model: str) -> tuple[float, float] | None:
        for each in analyzers:
            price = each.price_for_model(model)
            if price is not None:
                return price
        return lookup_model_pricing(model)

    return lookup


def _row_cost(
    row: dict[str, Any],
    lookup: Callable[[str], tuple[float, float] | None],
    free_models: set[str],
) -> float | None:
    """What a ledger row cost, or ``None`` when its model has no known price.

    *free_models* are the configured local ones, which is how a row seeded
    without a provider (see ``schema.py``) is known to have cost nothing.
    """
    provider = row["provider"]
    if provider in FREE_PROVIDERS or (not provider and row["model"] in free_models):
        return 0.0
    # Ollama Cloud is not billed by the token, and its model names can look
    # like another provider's.
    price = None if provider == "ollama_cloud" else lookup(row["model"])
    if price is None:
        return None
    return (
        row["tokens_prompt"] * price[0] + row["tokens_completion"] * price[1]
    ) / 1_000_000


class AIBudget:
    """This month's spending against the owner's budget.

    :meth:`status` only reads; :meth:`check` also sends the notices and sets
    aside stale clips when a pause ends. Neither raises for a notice that
    cannot be sent.
    """

    def __init__(
        self,
        db: ClipDatabase,
        analyzer: BaseAnalyzer,
        announce: Callable[[str, str, str], Awaitable[bool]] | None = None,
        dismiss: Callable[[str], Awaitable[bool]] | None = None,
        send_to_channels: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> None:
        self._db = db
        self._analyzer = analyzer
        self._announce = announce
        self._dismiss = dismiss
        self._send_to_channels = send_to_channels
        self._lock = asyncio.Lock()

    def settings(self) -> BudgetSettings:
        data = _read_json(BUDGET_FILE)
        if data is None:
            return BudgetSettings()
        try:
            return parse_settings(data)
        except ValueError as exc:
            _LOGGER.warning("Ignoring %s: %s", BUDGET_FILE.name, exc)
            return BudgetSettings()

    def save(self, settings: BudgetSettings) -> bool:
        return _write_json(
            BUDGET_FILE,
            {"monthly_usd": settings.monthly_usd, "at_limit": settings.at_limit},
        )

    def _tiers(self) -> list[BaseAnalyzer]:
        escalation = self._analyzer.escalation_analyzer
        return [self._analyzer] + ([] if escalation is None else [escalation])

    async def status(self) -> dict[str, Any]:
        settings = self.settings()
        month = current_month()
        lookup = await price_lookup(self._analyzer)

        free_models = {
            t.model_name() for t in self._tiers() if t.provider_name in FREE_PROVIDERS
        }
        costs: list[tuple[int, float]] = []
        unpriced: set[str] = set()
        for row in await self._db.get_unpriced_ai_spend(month.start, month.end):
            cost = _row_cost(row, lookup, free_models)
            if cost is None:
                unpriced.add(row["model"])
            else:
                costs.append((row["id"], cost))
        await self._db.set_ai_spend_costs(costs)
        spent = await self._db.get_ai_spend_total(month.start, month.end)

        paid = [t for t in self._tiers() if t.provider_name not in FREE_PROVIDERS]
        priced = [
            t
            for t in paid
            if t.provider_name != "ollama_cloud"
            and t.price_for_model(t.model_name()) is not None
        ]
        unpriced.update(t.model_name() for t in paid if t not in priced)

        budget = settings.monthly_usd
        if budget <= 0:
            level = "off"
        elif spent >= budget:
            level = "limit"
        elif spent >= budget * WARNING_SHARE:
            level = "warning"
        else:
            level = "ok"
        full = level == "limit" and settings.at_limit == PAUSE
        base_is_paid = self._analyzer.provider_name not in FREE_PROVIDERS
        paused = full and base_is_paid
        counts = await self._db.get_queue_counts() if paused else {}
        return {
            "enabled": True,
            "monthly_usd": budget,
            "at_limit": settings.at_limit,
            "month": month.key,
            "month_name": month.name,
            "resets_on": month.next_start,
            "spent_usd": spent,
            "level": level,
            "paused": paused,
            "escalation_paused": full and not base_is_paid and bool(paid),
            "waiting": int(counts.get("pending") or 0),
            "paid": bool(paid),
            "can_budget": bool(priced) or spent > 0,
            "unpriced_models": sorted(unpriced),
        }

    async def check(self) -> dict[str, Any]:
        """:meth:`status`, then whatever it calls for."""
        async with self._lock:
            status = await self.status()
            stored = _read_json(BUDGET_STATE_FILE)
            state = stored if isinstance(stored, dict) else {}
            before = json.dumps(state, sort_keys=True)
            await self._follow_pause(state, status["paused"])
            await self._notify(state, status)
            if json.dumps(state, sort_keys=True) != before:
                _write_json(BUDGET_STATE_FILE, state)
            return status

    async def _follow_pause(self, state: dict[str, Any], paused: bool) -> None:
        if paused:
            state["paused"] = True
        elif state.pop("paused", False):
            set_aside = await self._db.set_aside_waiting_analyses(
                BACKLOG_HOURS, BACKLOG_REASON
            )
            _LOGGER.info(
                "AI analysis resumed; %d clip(s) older than %d hours were set aside",
                set_aside,
                BACKLOG_HOURS,
            )

    async def _notify(self, state: dict[str, Any], status: dict[str, Any]) -> None:
        """Raise the notice that fits *status*, once per month and budget, and
        take down one that no longer does."""
        notice = _notice_for(status)
        await self._dismiss_outdated(state, None if notice is None else notice[1])
        month = status["month"]
        sent = [k for k in state.get("sent", []) if k.startswith(month)]
        announced = [k for k in state.get("announced", []) if k.startswith(month)]
        if notice is not None:
            await self._raise_notice(state, notice, sent, announced)
        if sent or "sent" in state:
            state["sent"] = sent
        if announced or "announced" in state:
            state["announced"] = announced

    async def _dismiss_outdated(
        self, state: dict[str, Any], current: str | None
    ) -> None:
        """Take down every notice still showing other than *current*. One that
        cannot be dismissed stays listed, to be tried again."""
        showing = state.get("showing")
        if not showing:
            return
        state["showing"] = [
            shown
            for shown in showing
            if shown == current
            or self._dismiss is None
            or not await self._dismiss(shown)
        ]

    async def _raise_notice(
        self,
        state: dict[str, Any],
        notice: tuple[str, str, str, str],
        sent: list[str],
        announced: list[str],
    ) -> None:
        """Show *notice* and send it to the alert channels, noting in
        *announced* and *sent* what has now been done."""
        key, notification_id, title, message = notice
        if (
            key not in announced
            and self._announce is not None
            and await self._announce(message, title, notification_id)
        ):
            announced.append(key)
            state["showing"] = sorted({*state.get("showing", []), notification_id})
        if key not in sent and self._send_to_channels is not None:
            sent.append(key)
            try:
                await self._send_to_channels(title, message)
            except Exception:  # noqa: BLE001
                _LOGGER.warning("Could not send %r to the alert channels", title)


def _notice_for(status: dict[str, Any]) -> tuple[str, str, str, str] | None:
    """``(key, notification id, title, message)`` for *status*, or ``None``."""
    level = status["level"]
    if level not in ("warning", "limit"):
        return None
    budget = status["monthly_usd"]
    used = (
        f"AI analysis has used an estimated ${status['spent_usd']:.2f} of the "
        f"${budget:.2f} budget for {status['month_name']}."
    )
    key = f"{status['month']}|{budget:.2f}|"
    if level == "warning":
        return (
            key + "warning",
            WARNING_ID,
            "Blink Downloader: AI Budget at 80%",
            used,
        )
    key += status["at_limit"]
    if status["paused"]:
        return (
            key,
            LIMIT_ID,
            "Blink Downloader: AI Analysis Paused",
            (
                f"{used} Automatic analysis is paused until {status['resets_on']}, "
                "or until you raise the budget on the AI Usage tab. Clips are still "
                "downloaded and wait to be analyzed; they are not marked clear."
            ),
        )
    if status["escalation_paused"]:
        effect = (
            f"The second (escalation) model is paused until {status['resets_on']}, "
            "or until you raise the budget on the AI Usage tab."
        )
    else:
        effect = "Clips are still being analyzed."
    return (key, LIMIT_ID, "Blink Downloader: AI Budget Reached", f"{used} {effect}")
