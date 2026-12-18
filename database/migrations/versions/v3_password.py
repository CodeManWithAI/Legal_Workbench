"""保留已有凭据，允许在本机只设置账号密码。"""

from alembic import op
from sqlalchemy import text

revision = "v3_password"
down_revision = "v2_auth"


def upgrade():
    op.execute("""
        ALTER TABLE credential RENAME COLUMN bound TO enabled;
        ALTER TABLE credential ALTER COLUMN secret_enc DROP NOT NULL;
        REVOKE UPDATE(last_step) ON credential FROM caseaxis_app;
    """)


def downgrade():
    if op.get_bind().scalar(
        text("SELECT EXISTS(SELECT 1 FROM credential WHERE secret_enc IS NULL)")
    ):
        raise RuntimeError("存在仅设置密码的账号，回退需要对应版本的备份。")
    op.execute("""
        ALTER TABLE credential ALTER COLUMN secret_enc SET NOT NULL;
        ALTER TABLE credential RENAME COLUMN enabled TO bound;
        GRANT UPDATE(last_step) ON credential TO caseaxis_app;
    """)
