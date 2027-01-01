"""${message}"""

from alembic import op

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


# 되돌리는 함수는 두지 않는다. 되돌릴 때는 덤프를 다시 넣는다.
def upgrade() -> None:
    ${upgrades if upgrades else "pass"}
