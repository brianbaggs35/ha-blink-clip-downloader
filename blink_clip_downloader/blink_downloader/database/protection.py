"""What cleanup needs to know about each clip before deleting anything.

Retention and "delete the oldest clips when storage is full" both remove
footage for good, so what protects a clip is read here, in one query, for
both (see ``clip_protection.py``).
"""

from __future__ import annotations

from typing import Any

from .core import _DatabaseBase
from .sql import _row_to_dict

# The clips that count as suspicious. A person's answer (the Library's thumbs,
# or "Not a threat" on an alert) wins over the AI's verdict it was about: a
# clip they called suspicious stays so, one they cleared does not count unless
# a later run flagged it again.
SUSPICIOUS_CLIP_IDS = """
    SELECT latest.clip_id
    FROM (
        SELECT DISTINCT ON (clip_id) clip_id, id, is_suspicious
        FROM analysis_results
        ORDER BY clip_id, analyzed_at DESC, id DESC
    ) AS latest
    LEFT JOIN (
        SELECT clip_id, analysis_result_id,
               CASE WHEN correct THEN original_suspicious
                    ELSE corrected_suspicious END AS suspicious
        FROM analysis_feedback
    ) AS person USING (clip_id)
    WHERE person.suspicious IS TRUE
       OR (latest.is_suspicious
           AND NOT (person.suspicious IS FALSE
                    AND COALESCE(person.analysis_result_id = latest.id, FALSE)))
"""

# Only the constant above is interpolated.
_CLEANUP_CLIPS = f"""
    SELECT c.id, c.camera, c.file_path, c.timestamp, c.size_bytes,
           c.starred, c.media_missing, c.archive_path,
           EXISTS (
               SELECT 1 FROM gdrive_upload_queue q
               WHERE q.clip_id = c.id AND q.status IN ('pending', 'processing')
           ) AS upload_pending,
           c.id IN ({SUSPICIOUS_CLIP_IDS}) AS suspicious
    FROM clips c
    WHERE c.archived = $1
"""


class ClipProtectionMixin(_DatabaseBase):
    """The facts that decide whether cleanup may delete a clip."""

    async def get_cleanup_clips(self) -> list[dict[str, Any]]:
        """Every clip that is not archived, with what may protect it.

        Archived clips are left out: their video is inside a monthly ZIP,
        which neither retention nor the storage limit removes.
        """
        return await self._cleanup_facts(archived=False)

    async def get_archived_cleanup_clips(self) -> list[dict[str, Any]]:
        """Every archived clip, with what may protect its month's ZIP."""
        return await self._cleanup_facts(archived=True)

    async def _cleanup_facts(self, archived: bool) -> list[dict[str, Any]]:
        if self._pool is None:
            return []
        rows = await self._pool.fetch(_CLEANUP_CLIPS, archived)
        return [_row_to_dict(r) for r in rows]

    async def get_suspicious_clip_ids(self) -> set[str]:
        """The ids of every clip that counts as suspicious, archived included."""
        if self._pool is None:
            return set()
        rows = await self._pool.fetch(SUSPICIOUS_CLIP_IDS)
        return {r["clip_id"] for r in rows}
