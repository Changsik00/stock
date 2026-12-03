"""auto_trade_state.order_fixed_qty (Phase 5.146 수량 고정 모드)

Revision ID: c5146e7a1b30
Revises: b5142d4e1f20
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'c5146e7a1b30'
down_revision: Union[str, None] = 'b5142d4e1f20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 스키마만 추가한다(NULL = 금액 모드, 기존 동작). 기존 행 값은 건드리지 않는다.
    op.add_column('auto_trade_state', sa.Column('order_fixed_qty', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('auto_trade_state', 'order_fixed_qty')
