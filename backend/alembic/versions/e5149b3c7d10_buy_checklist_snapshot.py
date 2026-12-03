"""buy_checklist_snapshot (Phase 5.149B 수동매매 매수 환경 체크리스트 주문 시점 기록)

Revision ID: e5149b3c7d10
Revises: d5147f2b8a41
Create Date: 2026-12-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'e5149b3c7d10'
down_revision: Union[str, None] = 'd5147f2b8a41'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'buy_checklist_snapshot',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('ts', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('ref_id', sa.Integer(), nullable=True),
        sa.Column('items', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_buy_checklist_snapshot_ts', 'buy_checklist_snapshot', ['ts'])
    op.create_index('ix_buy_checklist_snapshot_code', 'buy_checklist_snapshot', ['code'])


def downgrade() -> None:
    op.drop_index('ix_buy_checklist_snapshot_code', table_name='buy_checklist_snapshot')
    op.drop_index('ix_buy_checklist_snapshot_ts', table_name='buy_checklist_snapshot')
    op.drop_table('buy_checklist_snapshot')
