"""price on facility

Revision ID: e036be6864eb
Revises: 331958c4452e
Create Date: 2026-12-11 12:55:36.240497

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e036be6864eb'
down_revision: str | Sequence[str] | None = '331958c4452e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Rewritten by hand. Moving a column with data takes three steps:
    # add it as optional, fill it, then make it required.
    op.add_column('facility', sa.Column('price_per_slot_paise', sa.Integer(), nullable=True))
    # Where a facility's sports had different prices, keep the highest.
    # A facility with no sports has nothing to copy and gets 0.
    op.execute(
        """
        UPDATE facility SET price_per_slot_paise = COALESCE(
            (SELECT max(fs.price_per_slot_paise) FROM facility_sport AS fs
             WHERE fs.facility_id = facility.id),
            0
        )
        """
    )
    op.alter_column('facility', 'price_per_slot_paise', nullable=False)
    # Autogenerate does not compare check constraints, so this is added here.
    op.create_check_constraint(
        op.f('ck_facility_price_not_negative'), 'facility', 'price_per_slot_paise >= 0'
    )
    # Only now is it safe to drop the old column (its own check goes with it).
    op.drop_column('facility_sport', 'price_per_slot_paise')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column(
        'facility_sport', sa.Column('price_per_slot_paise', sa.Integer(), nullable=True)
    )
    op.execute(
        """
        UPDATE facility_sport AS fs SET price_per_slot_paise = facility.price_per_slot_paise
        FROM facility WHERE facility.id = fs.facility_id
        """
    )
    op.alter_column('facility_sport', 'price_per_slot_paise', nullable=False)
    op.create_check_constraint(
        op.f('ck_facility_sport_price_not_negative'),
        'facility_sport',
        'price_per_slot_paise >= 0',
    )
    op.drop_column('facility', 'price_per_slot_paise')
