"""monitor tab: watch_item + alert_event (Phase 5.141)

Revision ID: e5141a0c7b21
Revises: b5e1c7a93d20
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5141a0c7b21'
down_revision: Union[str, None] = 'b5e1c7a93d20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'watch_item',
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('market', sa.String(length=10), nullable=False),
        sa.Column('sort_order', sa.Integer(), server_default='0', nullable=False),
        sa.Column('target_up', sa.Numeric(18, 2), nullable=True),
        sa.Column('target_down', sa.Numeric(18, 2), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('code'),
    )
    op.create_table(
        'alert_event',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('ts', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('kind', sa.String(length=30), nullable=False),
        sa.Column('message', sa.Text(), nullable=False),
        sa.Column('price', sa.Numeric(18, 2), nullable=True),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('read', sa.Boolean(), server_default='false', nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_alert_event_ts', 'alert_event', ['ts'])


def downgrade() -> None:
    op.drop_index('ix_alert_event_ts', table_name='alert_event')
    op.drop_table('alert_event')
    op.drop_table('watch_item')
