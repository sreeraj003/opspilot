"""allow conversational understanding outcomes

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-02 10:00:00

Question understanding can now end with a conversational reply (a greeting,
thanks, "what can you do", "what data do you have") instead of a data intent.
The audit row records that outcome as ``conversation``.

Downgrade restores the earlier list for new rows. The table is append-only
(audit protection), so existing ``conversation`` rows are kept and the old
constraint is added ``NOT VALID``.
"""

from collections.abc import Sequence

from alembic import op

revision: str = '0016'
down_revision: str | Sequence[str] | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAME = 'ck_question_understanding_events_status_valid'
_NEW = "status IN ('understood', 'needs_clarification', 'conversation', 'access_denied', 'rejected', 'failed')"
_OLD = "status IN ('understood', 'needs_clarification', 'access_denied', 'rejected', 'failed')"


def upgrade() -> None:
    op.drop_constraint(op.f(_NAME), 'question_understanding_events', type_='check')
    op.create_check_constraint(op.f(_NAME), 'question_understanding_events', _NEW)


def downgrade() -> None:
    op.drop_constraint(op.f(_NAME), 'question_understanding_events', type_='check')
    op.execute(f"ALTER TABLE question_understanding_events ADD CONSTRAINT {_NAME} CHECK ({_OLD}) NOT VALID")
