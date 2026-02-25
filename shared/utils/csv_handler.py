"""PhantomBuster CSV I/O helpers.

PhantomBuster Phantoms accept input CSVs (uploaded or inline) and
produce result CSVs (downloadable from an S3 URL).  This module
provides helpers to serialize/deserialize those CSVs.
"""

from __future__ import annotations

import csv
import io


def rows_to_csv_text(rows: list[dict], headers: list[str] | None = None) -> str:
    """Convert a list of dicts to a CSV string suitable for PhantomBuster input."""
    if not rows:
        return ""

    if headers is None:
        headers = list(rows[0].keys())

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def csv_text_to_rows(text: str) -> list[dict]:
    """Parse a CSV string (as returned by PhantomBuster) into a list of dicts."""
    if not text or not text.strip():
        return []

    reader = csv.DictReader(io.StringIO(text))
    return list(reader)
