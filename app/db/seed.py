"""Starting data: `uv run python -m app.db.seed`.

Safe to run again. It adds what is missing and never overwrites what the admin
has since changed.
"""

import asyncio

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.db import SessionLocal, engine
from app.db.models import AgentConfig, Facility, FacilityKind, FacilitySport, Sport
from app.services.agent_config import DEFAULT_LANGUAGE, DEFAULT_VOICE_ID

OPEN_HOURS = {day: "06:00-23:00" for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
SPORTS = {
    "football": "Football",
    "cricket": "Cricket",
    "badminton": "Badminton",
    "pickleball": "Pickleball",
}
# slug: (name, kind, price per hour in paise). Sample prices.
FACILITIES = {
    "main-ground": ("Main Ground", FacilityKind.GROUND, 120_000),
    "court-1": ("Court 1", FacilityKind.COURT, 50_000),
}
# (facility, sport). Badminton and pickleball share one court, so only one of
# them fits in an hour.
PLAYED_AT = [
    ("main-ground", "football"),
    ("main-ground", "cricket"),
    ("court-1", "badminton"),
    ("court-1", "pickleball"),
]


async def seed() -> None:
    # One transaction: either the whole starting set exists or none of it.
    async with SessionLocal.begin() as session:
        await session.execute(
            insert(Sport)
            .values([{"slug": slug, "name": name} for slug, name in SPORTS.items()])
            .on_conflict_do_nothing(index_elements=["slug"])
        )
        await session.execute(
            insert(Facility)
            .values(
                [
                    {
                        "slug": slug,
                        "name": name,
                        "kind": kind,
                        "open_hours": OPEN_HOURS,
                        "price_per_slot_paise": price,
                    }
                    for slug, (name, kind, price) in FACILITIES.items()
                ]
            )
            .on_conflict_do_nothing(index_elements=["slug"])
        )

        sport_ids = {slug: id_ for slug, id_ in await session.execute(select(Sport.slug, Sport.id))}
        facility_ids = {
            slug: id_ for slug, id_ in await session.execute(select(Facility.slug, Facility.id))
        }
        await session.execute(
            insert(FacilitySport)
            .values(
                [
                    {"facility_id": facility_ids[facility], "sport_id": sport_ids[sport]}
                    for facility, sport in PLAYED_AT
                ]
            )
            .on_conflict_do_nothing(index_elements=["facility_id", "sport_id"])
        )
        # Pass the defaults explicitly: the column's own default is a stale Sarvam voice that
        # the worker rejects, which would make it ignore the admin's language setting too.
        await session.execute(
            insert(AgentConfig)
            .values(id=1, voice_id=DEFAULT_VOICE_ID, language=DEFAULT_LANGUAGE)
            .on_conflict_do_nothing(index_elements=["id"])
        )


async def main() -> None:
    await seed()
    await engine.dispose()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(main())
