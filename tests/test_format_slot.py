from __future__ import annotations

from datetime import UTC, datetime

from app.services.slots import format_slot


def test_format_slot_reads_in_local_time_not_utc() -> None:
    # The database hands back UTC: 10:30 UTC is 4 PM in India.
    assert format_slot(datetime(2026, 12, 27, 10, 30, tzinfo=UTC)) == "Sunday 27 December, 4 PM"
    assert format_slot(datetime(2026, 12, 27, 11, 0, tzinfo=UTC)) == "Sunday 27 December, 4:30 PM"
    assert format_slot(datetime(2026, 12, 27, 18, 30, tzinfo=UTC)) == "Monday 28 December, 12 AM"
