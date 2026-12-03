"""auto_trade_state.order_amount_krw (Phase 5.142 1단계)

Revision ID: a5142c3d9e10
Revises: e5141a0c7b21
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a5142c3d9e10'
down_revision: Union[str, None] = 'e5141a0c7b21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 스키마만 추가한다(NULL = 기존 동작). 기존 행 값은 건드리지 않는다.
    op.add_column('auto_trade_state', sa.Column('order_amount_krw', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('auto_trade_state', 'order_amount_krw')
