"""direct trade: direct_trade_state + direct_position + direct_trade_log (Phase 5.142 2단계)

Revision ID: b5142d4e1f20
Revises: a5142c3d9e10
Create Date: 2026-12-03 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b5142d4e1f20'
down_revision: Union[str, None] = 'a5142c3d9e10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 스키마만 만든다. 스위치 행(id=1)은 시드하지 않는다 — 행이 없으면 코드가 '꺼짐'으로 본다(자동으로 켜지 않음).
    op.create_table(
        'direct_trade_state',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'direct_position',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('qty', sa.Integer(), nullable=False),
        sa.Column('avg_price', sa.Numeric(18, 2), nullable=False),
        sa.Column('entry_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('entry_order_no', sa.String(length=40), nullable=True),
        sa.Column('rules', sa.Text(), nullable=True),
        sa.Column('peak_price', sa.Numeric(18, 2), nullable=True),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('exit_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('exit_price', sa.Numeric(18, 2), nullable=True),
        sa.Column('exit_reason', sa.Text(), nullable=True),
        sa.Column('pnl', sa.Numeric(18, 2), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_direct_position_code', 'direct_position', ['code'])
    op.create_index('ix_direct_position_status', 'direct_position', ['status'])
    op.create_table(
        'direct_trade_log',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('ts', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('event_type', sa.String(length=30), nullable=False),
        sa.Column('qty', sa.Integer(), nullable=True),
        sa.Column('price', sa.Numeric(18, 2), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('order_response', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_direct_trade_log_ts', 'direct_trade_log', ['ts'])


def downgrade() -> None:
    op.drop_index('ix_direct_trade_log_ts', table_name='direct_trade_log')
    op.drop_table('direct_trade_log')
    op.drop_index('ix_direct_position_status', table_name='direct_position')
    op.drop_index('ix_direct_position_code', table_name='direct_position')
    op.drop_table('direct_position')
    op.drop_table('direct_trade_state')
