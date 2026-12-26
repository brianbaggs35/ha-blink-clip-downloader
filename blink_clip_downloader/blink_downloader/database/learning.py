"""What each camera learns over time, and what the user teaches it.

Two feedback loops that both make the next verdict better than the last.
The explicit one is the user's: thumbs-up/down on a clip tunes that
camera's effective confidence threshold and feeds recent corrections back
into the prompt. The implicit one is the camera's own history — how often
it fires, at which hours, for how long, and what its scene normally looks
like — which is what lets an ordinary evening read as ordinary and a
3 a.m. event read as unusual.

Every threshold here is deliberately conservative and bounded: automatic
tuning may only ever make a camera *less* trigger-happy, never more.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from .. import scene_baseline
from ..security.events import SecurityEventType
from ..security.routine import is_visit_only
from .core import _DatabaseBase
from .sql import (
    _affected,
    _learning_time,
    _qm,
)

# Columns holding each of a camera's two scene baselines — daylight colour
# (False) and infrared night (True): (thumbnail, sample count, agreeing-clip
# streak, candidate new view, recording time of the latest clip that taught it).
# Fixed names, never user input, which is what makes interpolating them into the
# SQL below safe. How a baseline follows a changed view lives in
# ``scene_baseline``.
_SCENE_COLUMNS: dict[bool, tuple[str, str, str, str, str]] = {
    False: (
        "thumbnail",
        "sample_count",
        "consecutive_deviation_count",
        "candidate_thumbnail",
        "learned_until",
    ),
    True: (
        "night_thumbnail",
        "night_sample_count",
        "night_consecutive_deviation_count",
        "night_candidate_thumbnail",
        "night_learned_until",
    ),
}

# --- Adaptive learning from feedback (analysis_feedback) ---
# Trailing window of feedback rows considered per camera by
# get_effective_confidence_threshold() and get_prompt_corrections().
_FEEDBACK_WINDOW = 20

# Minimum feedback rows for a camera before its notification threshold is
# auto-tuned at all — below this, too little history to trust an adjustment.
_FEEDBACK_MIN_SAMPLES_FOR_THRESHOLD = 10

# Every this many false positives in the trailing window nudges the
# effective threshold up by _FEEDBACK_THRESHOLD_STEP.
_FEEDBACK_FALSE_POSITIVES_PER_STEP = 3

_FEEDBACK_THRESHOLD_STEP = 0.05

# At most this many 0.05 steps apply (i.e. up to +0.15 total) — a burst of
# false positives shouldn't be able to push the threshold to near-1.0.
_FEEDBACK_THRESHOLD_MAX_STEPS = 3

# The auto-tuned threshold is never allowed to drop the admin's own floor by
# more than this, nor rise above this absolute ceiling.
_FEEDBACK_THRESHOLD_FLOOR_DELTA = 0.15

_FEEDBACK_THRESHOLD_CEILING = 0.95

# Recent corrections folded into the prompt (see get_prompt_corrections) are
# capped at this many, matching analyzer._build_prompt's own cap.
_FEEDBACK_PROMPT_CORRECTIONS_LIMIT = 3

#: How many earlier events a camera needs before a clip is scored against them.
_MIN_HISTORY = 30

#: How many different days a camera must have seen an hour on before the number
#: of clips in it may call that hour ordinary. One visit is several clips, so
#: clips alone let a first night at 3am vouch for itself. Judgement, not a
#: measurement.
_HABIT_DAYS = 3


class AdaptiveLearningMixin(_DatabaseBase):
    """User feedback, per-camera activity baselines, and scene drift."""

    async def add_feedback(
        self,
        clip_id: str,
        camera: str,
        analysis_result_id: int | None,
        original_suspicious: bool,
        original_confidence: float,
        correct: bool,
        correction_note: str = "",
        corrected_suspicious: bool | None = None,
    ) -> None:
        """Record (or replace) human feedback on a clip's stored AI verdict.

        One feedback row per clip — resubmitting for the same clip (e.g. the
        user changes their mind) replaces the previous entry rather than
        accumulating duplicates. The delete-then-insert runs in a single
        transaction so a concurrent reader never observes a moment with no
        feedback row for this clip.
        """
        if self._pool is None:
            return
        # Learning is kept under the camera's current name, whatever name the
        # clip being rated still carries (see current_camera_name).
        camera = self.current_camera_name(camera)
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                _qm("DELETE FROM analysis_feedback WHERE clip_id=?"), clip_id
            )
            await conn.execute(
                _qm(
                    """
                    INSERT INTO analysis_feedback
                      (clip_id, camera, analysis_result_id, original_suspicious,
                       original_confidence, correct, correction_note,
                       corrected_suspicious, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """
                ),
                clip_id,
                camera,
                analysis_result_id,
                bool(original_suspicious),
                float(original_confidence),
                bool(correct),
                correction_note or "",
                None if corrected_suspicious is None else bool(corrected_suspicious),
                datetime.now(UTC).isoformat(),
            )

    async def delete_feedback(self, clip_id: str) -> bool:
        """Remove stored feedback for a clip entirely. Returns True if a row existed.

        Distinct from resubmitting feedback (which replaces the row via
        :meth:`add_feedback`) — this fully retracts it, e.g. when a reviewer
        gave mistaken feedback and wants it out of the adaptive-learning
        signal (confidence-threshold tuning, prompt corrections, fine-tuning
        examples) rather than merely changed.
        """
        if self._pool is None:
            return False
        status = await self._pool.execute(
            _qm("DELETE FROM analysis_feedback WHERE clip_id=?"), clip_id
        )
        return _affected(status) > 0

    async def get_feedback_for_clip(self, clip_id: str) -> dict[str, Any] | None:
        if self._pool is None:
            return None
        row = await self._pool.fetchrow(
            _qm("SELECT * FROM analysis_feedback WHERE clip_id=?"), clip_id
        )
        return dict(row) if row else None

    async def get_recent_feedback(
        self, camera: str | None = None, limit: int = _FEEDBACK_WINDOW
    ) -> list[dict[str, Any]]:
        """Return the most recent feedback rows, optionally filtered by camera."""
        if self._pool is None:
            return []
        if camera:
            camera = self.current_camera_name(camera)
            query = (
                "SELECT * FROM analysis_feedback WHERE camera=? "
                "ORDER BY created_at DESC LIMIT ?"
            )
            params: tuple[Any, ...] = (camera, limit)
        else:
            query = "SELECT * FROM analysis_feedback ORDER BY created_at DESC LIMIT ?"
            params = (limit,)
        rows = await self._pool.fetch(_qm(query), *params)
        return [dict(r) for r in rows]

    async def get_door_visit_feedback(self, camera: str) -> tuple[int, int]:
        """What the owner has said about *camera*'s clips that were door visits.

        ``(not_a_threat, real)``. *not_a_threat* is how many clips that were
        nothing but one visit to a door (:func:`is_visit_only`) the AI flagged
        and the owner marked "not a threat". *real* is how many door-visit
        clips of any shape the owner said **were** suspicious -- a flag they
        confirmed, or a clip the AI cleared that they marked as one it should
        have flagged. Read by ``security.routine.visits_learned``: the camera
        has learned its routine only with enough of the first and none of the
        second. Counted from the stored events of each clip's latest analysis,
        so a clip analyzed before the option was on has none and counts for
        nothing. Both zero when there is no database.
        """
        if self._pool is None:
            return 0, 0
        camera = self.current_camera_name(camera)
        rows = await self._pool.fetch(
            _qm(
                """
                SELECT f.clip_id, f.correct, f.original_suspicious, e.event_type
                FROM analysis_feedback f
                JOIN security_events e ON e.clip_id = f.clip_id
                WHERE f.camera=? AND f.clip_id IN (
                    SELECT clip_id FROM security_events WHERE event_type=?
                )
                """
            ),
            camera,
            str(SecurityEventType.DOOR_USED),
        )
        clips: dict[str, tuple[bool, bool, set[str]]] = {}
        for row in rows:
            _, _, types = clips.setdefault(
                row["clip_id"],
                (bool(row["correct"]), bool(row["original_suspicious"]), set()),
            )
            types.add(row["event_type"])
        not_a_threat = real = 0
        for correct, was_flagged, types in clips.values():
            if correct == was_flagged:
                # The owner agreed with a flag, or said a cleared clip should
                # have been flagged: either way, it was a real one.
                real += 1
            elif was_flagged and is_visit_only(types):
                not_a_threat += 1
        return not_a_threat, real

    async def get_untrained_feedback(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return feedback rows not yet folded into a Moondream fine-tune.

        Oldest first, so a training run works through the backlog in order
        rather than repeatedly picking up the same most-recent rows. See
        :meth:`mark_feedback_trained` and
        ``MoondreamFineTuneManager.train_from_examples`` in
        ``moondream_finetune.py``.
        """
        if self._pool is None:
            return []
        rows = await self._pool.fetch(
            _qm(
                "SELECT * FROM analysis_feedback WHERE trained_at='' OR trained_at IS NULL "
                "ORDER BY created_at ASC LIMIT ?"
            ),
            limit,
        )
        return [dict(r) for r in rows]

    async def mark_feedback_trained(self, feedback_ids: list[int]) -> None:
        """Mark feedback rows as consumed by a fine-tuning training run."""
        if self._pool is None or not feedback_ids:
            return
        placeholders = ",".join("?" for _ in feedback_ids)
        await self._pool.execute(
            _qm(
                f"UPDATE analysis_feedback SET trained_at=? WHERE id IN ({placeholders})"
            ),
            datetime.now(UTC).isoformat(),
            *feedback_ids,
        )

    async def get_feedback_stats(self, camera: str | None = None) -> dict[str, Any]:
        """Return aggregate feedback accuracy counts, optionally per camera.

        A "false positive" is a clip the AI flagged suspicious that a human
        marked incorrect; a "false negative" is a clip the AI cleared that a
        human marked incorrect (i.e. it should have been flagged).
        """
        empty = {
            "total": 0,
            "correct": 0,
            "incorrect": 0,
            "false_positive": 0,
            "false_negative": 0,
        }
        if self._pool is None:
            return empty

        if camera:
            camera = self.current_camera_name(camera)
        where = "WHERE camera=?" if camera else ""
        params: tuple[Any, ...] = (camera,) if camera else ()
        row = await self._pool.fetchrow(
            _qm(
                f"""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN correct THEN 1 ELSE 0 END), 0) AS correct,
                    COALESCE(SUM(CASE WHEN NOT correct THEN 1 ELSE 0 END), 0) AS incorrect,
                    COALESCE(SUM(CASE WHEN NOT correct AND original_suspicious
                                       THEN 1 ELSE 0 END), 0) AS false_positive,
                    COALESCE(SUM(CASE WHEN NOT correct AND NOT original_suspicious
                                       THEN 1 ELSE 0 END), 0) AS false_negative
                FROM analysis_feedback
                {where}
                """
            ),
            *params,
        )
        if not row:
            return empty
        return dict(row)

    async def get_effective_confidence_threshold(
        self, camera: str, base_threshold: float
    ) -> float:
        """Return *base_threshold* auto-tuned by recent feedback for *camera*.

        Every :data:`_FEEDBACK_FALSE_POSITIVES_PER_STEP` false positives in
        the trailing :data:`_FEEDBACK_WINDOW` feedback rows for this camera
        nudges the threshold up by :data:`_FEEDBACK_THRESHOLD_STEP`, capped at
        :data:`_FEEDBACK_THRESHOLD_MAX_STEPS` steps. Requires at least
        :data:`_FEEDBACK_MIN_SAMPLES_FOR_THRESHOLD` feedback rows for this
        camera before adjusting at all. Recomputed fresh from the trailing
        window each call, so the adjustment decays automatically as old false
        positives roll out of the window — no accumulator to reset. Only
        gates notification-worthiness, never analysis or storage.
        """
        recent = await self.get_recent_feedback(camera, limit=_FEEDBACK_WINDOW)
        if len(recent) < _FEEDBACK_MIN_SAMPLES_FOR_THRESHOLD:
            return base_threshold

        false_positives = sum(
            1 for r in recent if not r["correct"] and r["original_suspicious"]
        )
        steps = min(
            _FEEDBACK_THRESHOLD_MAX_STEPS,
            false_positives // _FEEDBACK_FALSE_POSITIVES_PER_STEP,
        )
        adjusted = base_threshold + steps * _FEEDBACK_THRESHOLD_STEP
        return max(
            base_threshold - _FEEDBACK_THRESHOLD_FLOOR_DELTA,
            min(_FEEDBACK_THRESHOLD_CEILING, adjusted),
        )

    async def get_prompt_corrections(
        self, camera: str, limit: int = _FEEDBACK_PROMPT_CORRECTIONS_LIMIT
    ) -> list[dict[str, Any]]:
        """Return the most recent same-camera corrections with a usable note.

        Only rows with a non-empty ``correction_note`` are eligible — a bare
        correct/incorrect click with no note carries no reusable textual
        signal for the prompt (see ``analyzer._build_prompt``'s RECENT HUMAN
        CORRECTIONS block, which applies its own limit/length bounds too).
        """
        if self._pool is None:
            return []
        camera = self.current_camera_name(camera)
        rows = await self._pool.fetch(
            _qm(
                """
                SELECT * FROM analysis_feedback
                WHERE camera=? AND NOT correct AND correction_note != ''
                ORDER BY created_at DESC
                LIMIT ?
                """
            ),
            camera,
            limit,
        )
        return [dict(r) for r in rows]

    async def record_clip_baseline(
        self,
        camera: str,
        hour: int,
        duration: float,
        clip_id: str = "",
        *,
        day: str = "",
    ) -> None:
        """Record a clip event to build the per-camera behavioral baseline.

        Call this every time a clip is downloaded regardless of whether AI
        analysis is enabled.  The baseline is used later to compute anomaly
        scores for new events. *hour* is the local hour of day and *day* the
        local date (``YYYY-MM-DD``), today's when not given. An hour counts one
        more day only for a date later than the last one it counted.

        With a *clip_id*, the clip's own anomaly score is first worked out
        against what came before it and kept on its row, so that neither the
        clip itself nor anything downloaded after it can make its hour look
        familiar by the time it is analyzed. Nothing is kept while the camera
        has too little history to score against.
        """
        if self._pool is None:
            return
        camera = self.current_camera_name(camera)
        if clip_id and await self._total_camera_events(camera) >= _MIN_HISTORY:
            await self._pool.execute(
                _qm(
                    "UPDATE clips SET arrival_anomaly_score=? "
                    "WHERE id=? AND arrival_anomaly_score IS NULL"
                ),
                await self.get_anomaly_score(camera, hour, duration),
                clip_id,
            )
        await self._pool.execute(
            _qm(
                """
                INSERT INTO camera_baselines
                    (camera, hour, count, hour_basis, day_count, last_day)
                VALUES (?, ?, 1, 'local', 1, ?)
                ON CONFLICT(camera, hour) DO UPDATE SET
                    count = camera_baselines.count + 1,
                    day_count =
                        COALESCE(camera_baselines.day_count, camera_baselines.count)
                        + CASE WHEN excluded.last_day
                                    > COALESCE(camera_baselines.last_day, '')
                               THEN 1 ELSE 0 END,
                    last_day = GREATEST(camera_baselines.last_day, excluded.last_day)
                """
            ),
            camera,
            hour,
            day or datetime.now().astimezone().date().isoformat(),
        )
        if duration > 0:
            await self._pool.execute(
                _qm(
                    """
                    INSERT INTO camera_duration_stats (camera, avg_duration, sample_count)
                    VALUES (?, ?, 1)
                    ON CONFLICT(camera) DO UPDATE SET
                        avg_duration = (camera_duration_stats.avg_duration
                                        * camera_duration_stats.sample_count + ?)
                                       / (camera_duration_stats.sample_count + 1),
                        sample_count = camera_duration_stats.sample_count + 1
                    """
                ),
                camera,
                duration,
                duration,
            )

    async def get_anomaly_score(
        self, camera: str, hour: int, duration: float, *, counted: bool = False
    ) -> float:
        """Return an anomaly score 0.0–1.0 for a clip at *hour* with *duration*.

        *hour* is the local hour of day. *counted* says the clip being scored
        is already in the baseline (:meth:`record_clip_baseline` adds it at
        download), so it is taken out again first: a clip is not evidence that
        its own hour or length is normal.

        An hour seen on fewer than :data:`_HABIT_DAYS` different days is never
        better than very rare, however many clips it holds.

        Requires at least 30 other events for the camera before scoring
        activates; returns 0.0 until enough history exists so that early
        installs don't produce false positives.
        """
        if self._pool is None:
            return 0.0

        camera = self.current_camera_name(camera)
        own = 1 if counted else 0
        total = await self._total_camera_events(camera) - own
        if total < _MIN_HISTORY:
            return 0.0

        count, days = await self._hour_history(camera, hour)
        # Which day the clip itself fell on is not kept, so take one off.
        score = self._score_hour_rarity(max(0, count - own), days - own, total / 24.0)
        if duration > 0:
            score += await self._score_duration_anomaly(
                camera, duration, counted=counted
            )

        return min(1.0, score)

    async def _total_camera_events(self, camera: str) -> int:
        """Total historical event count for *camera* across all hours."""
        if self._pool is None:
            return 0
        total = await self._pool.fetchval(
            _qm("SELECT COALESCE(SUM(count), 0) FROM camera_baselines WHERE camera=?"),
            camera,
        )
        return total or 0

    async def _hour_history(self, camera: str, hour: int) -> tuple[int, int]:
        """How many events, on how many days, *camera* has seen at *hour*.

        A row from before days were counted is taken to have seen one for each
        event.
        """
        if self._pool is None:
            return 0, 0
        row = await self._pool.fetchrow(
            _qm(
                "SELECT COALESCE(count, 0) AS events, "
                "COALESCE(day_count, count, 0) AS days "
                "FROM camera_baselines WHERE camera=? AND hour=?"
            ),
            camera,
            hour,
        )
        return (row["events"], row["days"]) if row else (0, 0)

    @staticmethod
    def _score_hour_rarity(
        hour_count: int, hour_days: int, expected_per_hour: float
    ) -> float:
        """Score how unusual it is for *camera* to see activity at this hour."""
        if hour_count == 0:
            return 0.5  # Never seen activity at this hour
        if hour_days < _HABIT_DAYS or hour_count < expected_per_hour * 0.15:
            return 0.35  # Very rare hour
        if hour_count < expected_per_hour * 0.35:
            return 0.15  # Uncommon hour
        return 0.0

    async def _score_duration_anomaly(
        self, camera: str, duration: float, *, counted: bool = False
    ) -> float:
        """Score how unusual *duration* is relative to this camera's history,
        leaving the clip's own length out of the average when *counted*."""
        if self._pool is None:
            return 0.0
        row = await self._pool.fetchrow(
            _qm(
                "SELECT avg_duration, sample_count FROM camera_duration_stats WHERE camera=?"
            ),
            camera,
        )
        if not row or int(row["sample_count"]) < 10:
            return 0.0
        avg = float(row["avg_duration"])
        if counted:
            samples = int(row["sample_count"])
            others = avg * samples - duration
            # Not positive means the length was never in the average (it was
            # unknown at download and filled in later): leave the average be.
            if others > 0:
                avg = others / (samples - 1)
        if avg <= 0:
            return 0.0
        ratio = duration / avg
        if ratio > 4.0 or ratio < 0.2:
            return 0.25  # Very long or very short clip
        if ratio > 2.5 or ratio < 0.4:
            return 0.1
        return 0.0

    async def record_scene_baseline(
        self,
        camera: str,
        thumbnail: list[float],
        night: bool = False,
        *,
        recorded_at: str = "",
    ) -> scene_baseline.SceneChange:
        """Fold a clip's opening-frame thumbnail into this camera's learned scene.

        Blink cameras are fixed in place, so a given camera's background
        should look almost identical clip after clip — this running average
        *is* that "usual background". Call this only for clips that were NOT
        flagged suspicious (see ``analyzer.BaseAnalyzer.analyze_clip``) so a
        genuine intruder is never absorbed into what counts as normal.

        Each camera learns two: one for daylight colour frames and one for
        the monochrome infrared frames it switches to after dark (*night*,
        see ``frame_motion.is_infrared``). The same view by day and under
        infrared is two different pictures, and one average of both was a
        picture of neither — a night clip read as "differs from the usual
        background" against a mostly-daylight average, the deviation streak
        below then snapped the average to night, and the next morning
        snapped it back, so the signal mostly told the model what time it
        was.

        The blend rate is faster while a baseline has little history (so it
        converges quickly instead of being anchored to whatever the first
        clip or two happened to show) and settles into a slow-moving average
        once established, so gradual lighting/seasonal drift is absorbed
        without letting any single clip swing it.

        Once established, a clip that differs from the baseline is *not*
        blended into it. It is held as a candidate, and when several clips in
        a row differ in the same way the baseline is replaced by their
        average in one step — a camera that was moved, re-aimed or put back
        slightly differently after a battery change, or something added to or
        removed from the scene. See ``scene_baseline`` for the rules. Returns
        what happened to the baseline, so the caller can say so.

        Clips are not always analyzed in the order they were recorded (the
        queue takes the newest first). Once the baseline is established, a clip
        recorded before one that already taught it (*recorded_at*) is left out,
        so a backlog cannot bring back a view the camera no longer has.
        """
        if self._pool is None:
            return scene_baseline.SceneChange.NONE
        image_col, count_col, streak_col, candidate_col, until_col = _SCENE_COLUMNS[
            night
        ]
        row = await self._pool.fetchrow(
            _qm(
                f"SELECT {image_col} AS image, {count_col} AS count, "
                f"{streak_col} AS streak, {candidate_col} AS candidate, "
                f"{until_col} AS until "
                "FROM camera_scene_baselines WHERE camera=?"
            ),
            camera,
        )

        taught = _learning_time(recorded_at)
        now = datetime.now(UTC).isoformat()
        if row is None:
            # The daylight thumbnail column is NOT NULL, so a camera whose
            # first recorded clip is at night starts with an empty daylight
            # baseline, which scene_baseline.update_baseline then reads as
            # "nothing learned yet".
            columns = [image_col, count_col, streak_col, until_col]
            values: list[Any] = [json.dumps(thumbnail), 1, 0, taught]
            if night:
                columns.append("thumbnail")
                values.append("")
            await self._pool.execute(
                _qm(
                    "INSERT INTO camera_scene_baselines (camera, updated_at, "
                    f"{', '.join(columns)}) VALUES (?, ?, "
                    f"{', '.join('?' for _ in columns)})"
                ),
                camera,
                now,
                *values,
            )
            return scene_baseline.SceneChange.NONE

        until = row["until"] or ""
        established = int(row["count"] or 0) >= scene_baseline.MIN_SAMPLES
        if established and taught and taught < until:
            return scene_baseline.SceneChange.NONE

        update = scene_baseline.update_baseline(
            row["image"], row["count"], row["streak"], row["candidate"], thumbnail
        )

        await self._pool.execute(
            _qm(
                f"""
                UPDATE camera_scene_baselines
                SET {image_col} = ?, {count_col} = ?, updated_at = ?, {streak_col} = ?,
                    {candidate_col} = ?, {until_col} = ?
                WHERE camera = ?
                """
            ),
            json.dumps(update.thumbnail),
            update.count + 1,
            now,
            update.streak,
            json.dumps(update.candidate) if update.candidate else "",
            max(until, taught),
            camera,
        )
        return update.change

    async def get_scene_deviation(
        self, camera: str, thumbnail: list[float], night: bool = False
    ) -> float | None:
        """Return how much *thumbnail* deviates (0.0-1.0) from the camera's learned scene.

        Compared with the baseline for the same lighting — daylight colour,
        or infrared when *night* (see :meth:`record_scene_baseline`). Returns
        ``None`` until that baseline has at least
        :data:`scene_baseline.MIN_SAMPLES` clips behind it — with too little
        history the "baseline" is just whatever the last clip or two happened
        to show, which isn't a reliable signal yet.
        """
        if self._pool is None:
            return None
        image_col, count_col, *_ = _SCENE_COLUMNS[night]
        row = await self._pool.fetchrow(
            _qm(
                f"SELECT {image_col} AS image, {count_col} AS count "
                "FROM camera_scene_baselines WHERE camera=?"
            ),
            camera,
        )
        if row is None or int(row["count"] or 0) < scene_baseline.MIN_SAMPLES:
            return None
        existing = scene_baseline.load_thumbnail(row["image"])
        if not existing or len(existing) != len(thumbnail):
            return None
        return min(1.0, scene_baseline.mean_abs_difference(existing, thumbnail))
