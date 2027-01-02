"""보관 기간이 지난 고객별 기록을 지운다. 지우는 규칙은 DB의 purge_expired()가 정한다."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def purge_expired(session: Session) -> int:
    """지운 줄의 수를 준다. session은 operis_session()으로 연다.

    기준 시각 없이 부르면 DB가 실제 시각으로 세어 시연 기록까지 지운다. operis_session()은
    트랜잭션마다 기준 시각을 넣고, 없으면 오류를 낸다.
    """
    with session.begin():
        return session.scalars(select(func.experiment.purge_expired())).one()
