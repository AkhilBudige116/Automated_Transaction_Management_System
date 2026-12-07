"""Keep payment provider transaction IDs separate from UTR/RRN."""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("transactions", sa.Column("provider_transaction_id", sa.String(length=64), nullable=True))
    op.add_column("transactions", sa.Column("provider_transaction_id_norm", sa.String(length=64), nullable=True))
    op.create_index("ix_txn_ws_provider_id", "transactions", ["workspace_id", "provider_transaction_id_norm"])


def downgrade() -> None:
    op.drop_index("ix_txn_ws_provider_id", table_name="transactions")
    op.drop_column("transactions", "provider_transaction_id_norm")
    op.drop_column("transactions", "provider_transaction_id")
