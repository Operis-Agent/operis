"""점검 queue와 AI queue가 함께 쓰는 Procrastinate 3.12.0의 테이블

라이브러리의 버전을 올릴 때는 그 버전까지의 procrastinate/sql/migrations 파일을
다음 변경 파일로 더한다.
"""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind().connection.dbapi_connection
    assert connection is not None
    # 파일에는 테이블 이름에 스키마가 없어, 만드는 동안만 기본 스키마를 바꾼다.
    # 문장이 여럿이고 %가 들어 있어 op.execute 대신 드라이버로 바로 실행한다.
    cursor = connection.cursor()
    cursor.execute("set local search_path to experiment")
    cursor.execute(Path(__file__).with_suffix(".sql").read_text(encoding="utf-8"))
    cursor.execute("set local search_path to default")
    cursor.close()
