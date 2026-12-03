"""direct_trade_state 한도 컬럼 (Phase 5.151 수동매매 한도 사용자 설정)

Revision ID: a5151c0d9e21
Revises: e5149b3c7d10
Create Date: 2026-12-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a5151c0d9e21'
down_revision: Union[str, None] = 'e5149b3c7d10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('direct_trade_state', sa.Column('max_order_krw', sa.Integer(), nullable=True))
    op.add_column('direct_trade_state', sa.Column('daily_buy_krw', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('direct_trade_state', 'daily_buy_krw')
    op.drop_column('direct_trade_state', 'max_order_krw')
