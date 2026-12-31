"""시연 덤프를 넣은 DB로 확인한다. 데이터를 저장소에 올릴 수 없어 CI에서는 건너뛴다.

TEST_DB_URL에는 덤프를 넣은 계정의 주소를 DB 이름 없이 적는다. 바꾼 것은 모두 되돌린다.
"""

import os
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone

import psycopg
import pytest

from operis.data_access.posong.connection import Scenario, read_posong, set_as_of
from operis.data_access.posong.sales_metrics import Metric, SalesMetrics, Scope, sales_metrics

KST = timezone(timedelta(hours=9))
AFTER_END = datetime(2027, 2, 4, 9, tzinfo=KST)
LAST_DAY = date(2027, 2, 3)

# 잠금이 고장 나도 바뀌는 줄이 없어야 한다. 실제로 바꾸는 문장이면 시연 DB가 망가진다.
HARMLESS_WRITE = "update oms.order_items set paid_amount = 0 where false"

needs_db = pytest.mark.skipif(
    "TEST_DB_URL" not in os.environ, reason="TEST_DB_URL이 없어 시연 DB로 확인하지 못함"
)


@pytest.fixture
def conn() -> Iterator[psycopg.Connection]:
    """쓸 수 있는 연결. 끝나면 모두 되돌린다."""
    with psycopg.connect(os.environ["TEST_DB_URL"], dbname="posong_demo_offset") as conn:
        with conn.transaction(force_rollback=True):
            yield conn


def metrics_at(conn: psycopg.Connection, as_of: datetime, day: date) -> SalesMetrics:
    """읽기 전용 계정으로 계산한다."""
    conn.execute("select set_config('posong.as_of', %s, true)", [as_of.isoformat()])
    conn.execute("set local role operis_reader")
    result = sales_metrics(conn, 1, day)
    conn.execute("reset role")
    return result


def spent(result: SalesMetrics, scope: Scope = "cumulative") -> list[float]:
    """전체 상품의 그룹별 결제액 합계."""
    total = result.comparisons["total", scope]
    return [total.a_value * result.n_a, total.b_value * result.n_b]


# metrics.md 6절에 적힌 쌓인 차이. 구간을 적지 않은 칸은 차이만 본다.
DOCUMENTED: list[tuple[Scenario, date, dict[Metric, tuple[int, ...]]]] = [
    (
        "offset",
        date(2027, 1, 27),
        {"promo": (1908,), "nonpromo": (-2310, -3291, -1328), "total": (-402, -1487, 684)},
    ),
    ("offset", LAST_DAY, {"total": (-150, -1243, 943)}),
    (
        "growth",
        LAST_DAY,
        {"promo": (5535,), "nonpromo": (-304,), "total": (5231, 4071, 6391)},
    ),
]


@needs_db
@pytest.mark.parametrize(("scenario", "day", "expected"), DOCUMENTED)
def test_matches_documented_values(
    monkeypatch: pytest.MonkeyPatch,
    scenario: Scenario,
    day: date,
    expected: dict[Metric, tuple[int, ...]],
) -> None:
    monkeypatch.setenv("AI_DB_URL", os.environ["TEST_DB_URL"])
    nine_next_morning = datetime(day.year, day.month, day.day, 9, tzinfo=KST) + timedelta(days=1)

    with read_posong(scenario, nine_next_morning) as conn:
        result = sales_metrics(conn, 1, day).comparisons

    for metric, won in expected.items():
        c = result[metric, "cumulative"]
        assert c.ci_low is not None and c.ci_high is not None
        assert (round(c.diff), round(c.ci_low), round(c.ci_high))[: len(won)] == won


@needs_db
def test_daily_signal_days(conn: psycopg.Connection) -> None:
    # metrics.md 2절. 행사 상품은 늘고 비행사 상품은 준 날이다.
    signals = []
    for day in range(21, 28):
        c = metrics_at(conn, AFTER_END, date(2027, 1, day)).comparisons
        if c["promo", "day"].diff > 0 > c["nonpromo", "day"].diff:
            signals.append(day)

    assert signals == [21, 23, 25, 26, 27]


@needs_db
def test_cumulative_matches_company_view(conn: psycopg.Connection) -> None:
    result = metrics_at(conn, AFTER_END, LAST_DAY)
    view = conn.execute(
        "select customers, metric1_promo_per_customer, extra_nonpromo_per_customer,"
        " metric2_total_per_customer from experiment.group_metrics order by arm_code"
    ).fetchall()

    c = result.comparisons
    rows = [c["promo", "cumulative"], c["nonpromo", "cumulative"], c["total", "cumulative"]]
    assert [result.n_a, *(round(r.a_value, 2) for r in rows)] == [float(x) for x in view[0]]
    assert [result.n_b, *(round(r.b_value, 2) for r in rows)] == [float(x) for x in view[1]]
    assert result.excluded_dates == []


@needs_db
@pytest.mark.parametrize("scope", ["day", "cumulative"])
def test_promo_and_nonpromo_add_up_to_total(conn: psycopg.Connection, scope: Scope) -> None:
    c = metrics_at(conn, AFTER_END, LAST_DAY).comparisons
    promo, nonpromo, total = c["promo", scope], c["nonpromo", scope], c["total", scope]

    assert promo.diff + nonpromo.diff == pytest.approx(total.diff)


@needs_db
@pytest.mark.parametrize(
    "missing",
    [
        "update oms.sales_day_coverage set orders_complete = false,"
        " applications_complete = false, is_closed = false where sales_date = '2027-01-26'",
        "update experiment.collection_day_coverage set status = 'partial'"
        " where stream = 'assignment' and coverage_date = '2027-01-26'",
        "delete from experiment.collection_day_coverage"
        " where stream = 'assignment' and coverage_date = '2027-01-26'",
        "update experiment.collection_day_coverage set checked_at = '2027-02-10'"
        " where stream = 'assignment' and coverage_date = '2027-01-26'",
    ],
    ids=["주문이 빠짐", "배정이 일부 빠짐", "배정 수집 기록이 없음", "기준 시각 뒤에 확인함"],
)
def test_missing_day_leaves_both_groups(conn: psycopg.Connection, missing: str) -> None:
    before = metrics_at(conn, AFTER_END, date(2027, 1, 27))
    that_day = spent(metrics_at(conn, AFTER_END, date(2027, 1, 26)), "day")
    conn.execute(missing)  # type: ignore[arg-type]

    after = metrics_at(conn, AFTER_END, date(2027, 1, 27))
    on_missing_day = metrics_at(conn, AFTER_END, date(2027, 1, 26))

    assert after.excluded_dates == [date(2027, 1, 26)]
    assert (after.n_a, after.n_b) == (before.n_a, before.n_b)
    assert min(that_day) > 0
    assert spent(after) == pytest.approx(
        [x - y for x, y in zip(spent(before), that_day, strict=True)]
    )
    # 빠진 날 하루의 값은 0이 아니라 없다.
    assert {scope for _, scope in on_missing_day.comparisons} == {"cumulative"}


@needs_db
def test_event_gap_is_not_a_missing_day(conn: psycopg.Connection) -> None:
    # 1.25는 행동 기록만 빠졌다. 매출은 그대로 비교한다.
    result = metrics_at(conn, AFTER_END, date(2027, 1, 25))

    assert result.excluded_dates == []
    assert ("total", "day") in result.comparisons


@needs_db
def test_all_days_missing_gives_no_values(conn: psycopg.Connection) -> None:
    conn.execute(
        "update experiment.collection_day_coverage set status = 'missing'"
        " where stream = 'assignment' and coverage_date = '2027-01-21'"
    )

    result = metrics_at(conn, AFTER_END, date(2027, 1, 21))

    assert result.comparisons == {}
    assert result.n_a > 0 and result.n_b > 0


@needs_db
def test_day_closes_at_six_next_morning(conn: psycopg.Connection) -> None:
    day, closes = date(2027, 1, 27), datetime(2027, 1, 28, 6, tzinfo=KST)

    with pytest.raises(ValueError, match="마감되지 않은"):
        metrics_at(conn, closes - timedelta(seconds=1), day)
    conn.execute("reset role")
    result = metrics_at(conn, closes, day)

    # 0시 뒤에 배정된 고객은 세지 않는다(metrics.md 6절의 고객 수).
    assert (result.n_a, result.n_b) == (18_719, 18_781)


@needs_db
@pytest.mark.parametrize("day", [date(2027, 1, 20), date(2027, 2, 4)])
def test_day_outside_experiment_is_refused(conn: psycopg.Connection, day: date) -> None:
    with pytest.raises(ValueError, match="실험 기간"):
        metrics_at(conn, AFTER_END + timedelta(days=1), day)


@needs_db
def test_reader_account_cannot_write(conn: psycopg.Connection) -> None:
    conn.execute("set local role operis_reader")

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(HARMLESS_WRITE)


@needs_db
def test_connection_blocks_writes_even_for_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_DB_URL", os.environ["TEST_DB_URL"])

    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        with read_posong("offset", AFTER_END) as conn:
            conn.execute(HARMLESS_WRITE)


@needs_db
def test_connection_sets_as_of(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_DB_URL", os.environ["TEST_DB_URL"])

    with read_posong("offset", AFTER_END) as conn:
        assert conn.execute("select experiment.clock()").fetchone() == (AFTER_END,)


@needs_db
def test_as_of_falls_back_to_demo_clock(conn: psycopg.Connection) -> None:
    clock_starts = datetime(2027, 1, 28, 9, tzinfo=KST)
    conn.execute("delete from experiment.demo_clock")
    with pytest.raises(RuntimeError, match="기준 시각"):
        set_as_of(conn, None)

    conn.execute("insert into experiment.demo_clock values (true, now(), %s)", [clock_starts])
    set_as_of(conn, None)

    row = conn.execute("select experiment.clock()").fetchone()
    assert row is not None
    assert clock_starts <= row[0] < clock_starts + timedelta(minutes=1)


def test_bad_inputs_are_refused_before_connecting() -> None:
    with pytest.raises(ValueError, match="시간대"):
        with read_posong("offset", datetime(2027, 1, 28, 9)):
            pass
    with pytest.raises(ValueError, match="없는 시연 상황"):
        with read_posong("prod"):  # type: ignore[arg-type]
            pass
