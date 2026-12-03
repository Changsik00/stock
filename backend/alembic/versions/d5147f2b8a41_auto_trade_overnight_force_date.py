"""auto_trade_state.overnight_force_date (Phase 5.147 오늘 무조건 오버나잇)

Revision ID: d5147f2b8a41
Revises: c5146e7a1b30
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd5147f2b8a41'
down_revision: Union[str, None] = 'c5146e7a1b30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 스키마만 추가한다(NULL = 옵션 꺼짐). 기존 행 값은 건드리지 않는다.
    op.add_column('auto_trade_state', sa.Column('overnight_force_date', sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column('auto_trade_state', 'overnight_force_date')
