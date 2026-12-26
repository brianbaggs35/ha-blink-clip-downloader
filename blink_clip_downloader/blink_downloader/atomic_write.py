"""Replace a file's contents without ever leaving it half written.

``Path.write_text`` empties the file before it writes, so a kill, a power cut or
a full disk at that moment leaves an empty or partial file, and whatever the
add-on had saved there is gone. Every file the add-on rewrites whole goes
through :func:`write_atomic` instead (``tests/test_atomic_write.py`` walks the
package to keep it so). Stdlib only.
"""

from __future__ import annotations

import os
import secrets
import stat
from functools import partial
from pathlib import Path

#: How much of the target's name a temporary file's name repeats, so that a
#: name already near the filesystem's limit still has room for the rest.
_NAME_PREFIX = 100


def write_atomic(path: Path, data: str | bytes, *, mode: int | None = None) -> None:
    """Write *data* (text is written as UTF-8) to *path*, all of it or nothing.

    It goes to a temporary file beside *path*, is flushed to disk and only then
    renamed over it. *mode* sets the permissions; without one an existing file
    keeps the ones it has, and a new one gets the usual ones. Raises
    ``OSError`` if it could not be saved, leaving the old file as it was.
    """
    payload = data.encode("utf-8") if isinstance(data, str) else data
    if mode is None:
        try:
            mode = stat.S_IMODE(path.stat().st_mode)
        except FileNotFoundError:
            # A new file: the process's usual permissions.
            pass
    temporary = path.with_name(
        f".{path.name[:_NAME_PREFIX]}.{secrets.token_hex(4)}.tmp"
    )
    # With permissions to set, it is created private and widened only then, so a
    # secret is never readable by anyone else, even briefly.
    opener = None if mode is None else partial(os.open, mode=0o600)
    try:
        with open(temporary, "xb", opener=opener) as out:
            if mode is not None:
                os.fchmod(out.fileno(), mode)
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
