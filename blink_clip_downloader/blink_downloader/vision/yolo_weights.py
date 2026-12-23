"""Loading the object-detection and pose stages' Ultralytics checkpoints.

Both stages load a YOLO checkpoint the same way: a bare file name lives in the
persistent cache, and a checkpoint of a deprecated generation is replaced by
the current one of the same size and task
(:func:`~blink_downloader.model_catalog.yolo_replacement`).
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from ..model_catalog import yolo_replacement
from . import runtime


def _checkpoint_path(model_name: str) -> str:
    """Where ``YOLO()`` should find (or download) *model_name*.

    A bare file name given to ``YOLO()`` as-is downloads into the process's
    working directory, so it is resolved into the persistent cache instead and
    survives a container recreation. A name that already has a directory is
    left untouched.
    """
    if os.path.basename(model_name) != model_name:
        return model_name
    os.makedirs(runtime._YOLO_MODEL_CACHE_DIR, exist_ok=True)
    return os.path.join(runtime._YOLO_MODEL_CACHE_DIR, model_name)


def load_yolo(
    yolo: Callable[[str], Any],
    model_name: str,
    *,
    label: str,
    logger: logging.Logger,
) -> Any:
    """Load the checkpoint the configured *model_name* stands for.

    When that is a replacement for a deprecated one and it cannot be loaded
    (most likely it could not be downloaded), the configured checkpoint is
    used instead if it is already on disk, so an install that worked before
    the switch keeps working; the replacement is tried again at the next
    start. With nothing on disk the failure is raised as usual.
    """
    name = yolo_replacement(model_name) or model_name
    logger.info("Loading YOLO %s model '%s'", label, name)
    try:
        model = yolo(_checkpoint_path(name))
    except Exception as exc:  # re-raised unless there is a fallback
        previous = _checkpoint_path(model_name)
        if name == model_name or not os.path.isfile(previous):
            raise
        logger.warning(
            "Could not load YOLO %s model '%s' (%s); using the already "
            "downloaded '%s' until the add-on is restarted",
            label,
            name,
            runtime.describe_load_failure(exc),
            model_name,
        )
        name = model_name
        model = yolo(previous)
    logger.info("YOLO %s model '%s' ready", label, name)
    return model
