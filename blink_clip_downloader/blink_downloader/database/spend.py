"""What has been paid to AI providers, for the monthly budget.

Kept apart from ``analysis_results`` and ``assistant_usage``: deleting a clip
takes its analysis with it and "Clear Stats" hides what came before, and money
already spent must not come back into the budget either way. Rows are only
ever added. ``cost_usd`` is filled in the first time a row can be priced, so
it keeps that price if the provider is changed later.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from .core import _DatabaseBase
from .sql import _qm


class SpendMixin(_DatabaseBase):
    """The ``ai_spend`` ledger."""

    async def add_failed_analysis_usage(
        self,
        provider: str,
        model: str,
        tokens_prompt: int,
        tokens_completion: int,
        *,
        escalated: bool = False,
    ) -> None:
        """Record what an analysis that failed had already been billed, for the
        budget's ledger and the AI Usage tab. Nothing to record when no tokens
        were counted."""
        if self._pool is None or (tokens_prompt <= 0 and tokens_completion <= 0):
            return
        await self.add_ai_spend(provider, model, tokens_prompt, tokens_completion)
        await self._pool.execute(
            _qm(
                "INSERT INTO failed_analysis_usage "
                "(provider, model, tokens_prompt, tokens_completion, escalated, "
                "recorded_at) VALUES (?, ?, ?, ?, ?, ?)"
            ),
            provider,
            model,
            max(0, int(tokens_prompt)),
            max(0, int(tokens_completion)),
            escalated,
            datetime.now(UTC).isoformat(),
        )

    async def add_ai_spend(
        self, provider: str, model: str, tokens_prompt: int, tokens_completion: int
    ) -> None:
        """Record the tokens of one paid-for piece of work. Nothing to record
        when no tokens were counted."""
        if self._pool is None or (tokens_prompt <= 0 and tokens_completion <= 0):
            return
        await self._pool.execute(
            _qm(
                "INSERT INTO ai_spend "
                "(recorded_at, provider, model, tokens_prompt, tokens_completion) "
                "VALUES (?, ?, ?, ?, ?)"
            ),
            datetime.now(UTC).isoformat(),
            provider,
            model,
            max(0, int(tokens_prompt)),
            max(0, int(tokens_completion)),
        )

    async def get_unpriced_ai_spend(self, start: str, end: str) -> list[dict[str, Any]]:
        """Ledger rows in ``[start, end)`` that have no price yet."""
        if self._pool is None:
            return []
        rows = await self._pool.fetch(
            _qm(
                "SELECT id, provider, model, tokens_prompt, tokens_completion "
                "FROM ai_spend WHERE cost_usd IS NULL "
                "AND recorded_at >= ? AND recorded_at < ?"
            ),
            start,
            end,
        )
        return [dict(row) for row in rows]

    async def set_ai_spend_costs(self, costs: list[tuple[int, float]]) -> None:
        """Store the price of ledger rows, given as ``(row id, US dollars)``."""
        if self._pool is None or not costs:
            return
        await self._pool.executemany(
            "UPDATE ai_spend SET cost_usd=$2 WHERE id=$1", costs
        )

    async def get_ai_spend_total(self, start: str, end: str) -> float:
        """US dollars spent in ``[start, end)``, over the rows that have a price."""
        if self._pool is None:
            return 0.0
        total = await self._pool.fetchval(
            _qm(
                "SELECT COALESCE(SUM(cost_usd), 0) FROM ai_spend "
                "WHERE recorded_at >= ? AND recorded_at < ?"
            ),
            start,
            end,
        )
        return float(total or 0.0)
