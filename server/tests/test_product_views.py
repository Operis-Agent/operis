from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import psycopg
import pytest
from test_tool_result import check_compared_products, check_tool_result

from operis.contracts.tool_result import KST, EntryPath, Gap, ResultRow, ToolResult
from operis.contracts.tool_result_fakes import PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER
from operis.data_access.metrics import Comparison
from operis.data_access.posong.compared_rows import ComparedRow
from operis.data_access.posong.connection import Scenario, read_posong, set_as_of
from operis.data_access.posong.products import experiment_products
from operis.data_access.posong.view_metrics import compare_views
from operis.data_access.tools import _run
from operis.data_access.tools.product_sales import product_sales
from operis.data_access.tools.product_views import pick_path_rows, product_views

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
WEEK: dict[str, Any] = {
    "period_from": "2027-01-21",
    "period_to": "2027-01-27",
    "product_group": "comparison",
}
BANNER = WEEK | {"entry_path": "home_banner"}
KNITS = [row.row_key for row in PRODUCT_SALES_COMPARISON.rows[1:]]
PATH_ROWS = ["total", "home_banner", "search", "list", "other", "search_and_list"]


def ask(
    params: dict[str, Any], scenario: Scenario = "offset", as_of: datetime = AS_OF
) -> ToolResult:
    result = product_views(scenario, as_of, 1, 1, params)
    check = check_compared_products if result.status == "ok" else check_tool_result
    check(result)
    return result


def row_of(result: ToolResult, key: str) -> ResultRow:
    return next(row for row in result.rows if row.row_key == key)


def one_day(day: str) -> dict[str, str]:
    return {"period_from": day, "period_to": day}


def gap(start: datetime, hours: float, arm: Any) -> Gap:
    return Gap(from_=start, to=start + timedelta(hours=hours), arm=arm)


@pytest.mark.usefixtures("reader")
def test_real_result_equals_fake() -> None:
    fake = PRODUCT_VIEWS_HOME_BANNER
    params = BANNER | {"product_group": "non_promo"}

    assert product_views("offset", AS_OF, 1, fake.query_no, params) == fake


# tools.md 3-2, test-cases.md 2절의 비교 니트 8개. 마지막은 A−B의 95% 구간이다.
DOCUMENTED: list[tuple[Scenario, str, str, str, tuple[float, float], tuple[float, float]]] = [
    ("offset", "01-21", "01-27", "home_banner", (0.021, 0.213), (-0.201, -0.182)),
    ("wobble", "01-21", "01-26", "home_banner", (0.200, 0.202), (-0.016, 0.011)),
    ("wobble", "01-26", "01-26", "home_banner", (0.025, 0.031), (-0.011, -0.000)),
    ("growth", "01-21", "01-27", "home_banner", (0.216, 0.221), (-0.019, 0.009)),
    ("growth", "01-21", "01-23", "search_and_list", (0.373, 0.396), (-0.039, -0.007)),
    ("gap", "01-21", "01-27", "home_banner", (0.020, 0.207), (-0.197, -0.177)),
]


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(("scenario", "start", "end", "key", "values", "interval"), DOCUMENTED)
def test_matches_documented_values(
    scenario: Scenario,
    start: str,
    end: str,
    key: str,
    values: tuple[float, float],
    interval: tuple[float, float],
) -> None:
    period = {"period_from": f"2027-{start}", "period_to": f"2027-{end}"}
    seven_next_morning = datetime.fromisoformat(f"2027-{end}T07:00+09:00") + timedelta(days=1)

    result = ask(WEEK | period, scenario, seven_next_morning)

    assert [row.row_key for row in result.rows] == PATH_ROWS
    assert result.product_names is None  # 상품 줄이 없다
    row = row_of(result, key)
    assert row.values is not None and row.diff is not None
    assert tuple(row.values.values()) == pytest.approx(values, abs=0.00051)
    assert (row.diff.ci_low, row.diff.ci_high) == pytest.approx(interval, abs=0.00051)


@pytest.mark.usefixtures("reader")
def test_path_rows_add_up() -> None:
    values = {row.row_key: row.values for row in ask(WEEK | {"product_group": "non_promo"}).rows}

    def add(*keys: str) -> float:
        return sum(float(str((values[key] or {})["per_customer_a"])) for key in keys)

    assert add("total") == pytest.approx(add("home_banner", "search", "list", "other"), abs=3e-5)
    assert add("search_and_list") == pytest.approx(add("search", "list"), abs=2e-5)


@pytest.mark.usefixtures("reader")
def test_only_missing_days_are_not_zero() -> None:
    hours = gap(datetime(2027, 1, 25, 13, tzinfo=KST), 3.5, "both")

    day = ask(WEEK | one_day("2027-01-25"))
    clear = ask(WEEK | one_day("2027-01-24"))

    assert (day.status, day.rows, day.gaps) == ("missing", [], [hours])
    assert "0이 아닙니다" in (day.next_action or "")
    assert (clear.status, clear.gaps) == ("ok", [])


@pytest.mark.parametrize("conn", ["growth"], indirect=True)
@pytest.mark.parametrize("arm", ["A", "B"])
def test_gap_of_one_group_removes_the_day_from_both(changed: psycopg.Connection, arm: str) -> None:
    # test-cases.md의 P-연습-08. 그날을 통째로 빼므로 조회 기록은 지우지 않아도 값이 같다.
    split_coverage_by_arm(changed)
    for day in (23, 24):
        changed.execute(
            "update experiment.collection_day_coverage"
            " set status = 'partial', gap_from = %s, gap_to = %s"
            " where stream = 'event' and coverage_date = %s and arm_code = %s",
            [
                datetime(2027, 1, day, 18, tzinfo=KST),
                datetime(2027, 1, day + 1, tzinfo=KST),
                date(2027, 1, day),
                arm,
            ],
        )
    evenings = [gap(datetime(2027, 1, day, 18, tzinfo=KST), 6, arm) for day in (23, 24)]

    week = ask(BANNER | {"product_group": "non_promo"}, "growth")
    missing = ask(BANNER | {"period_from": "2027-01-23", "period_to": "2027-01-24"}, "growth")

    assert week.gaps == missing.gaps == evenings
    assert missing.status == "missing"
    row = row_of(week, "home_banner")
    assert row.values is not None and row.diff is not None
    assert tuple(row.values.values()) == pytest.approx((0.157, 0.160), abs=0.0005)
    assert (row.diff.ci_low, row.diff.ci_high) == pytest.approx((-0.015, 0.008), abs=0.0005)
    assert row.verdict == "no_clear_diff"


def test_one_row_for_each_group_changes_nothing(changed: psycopg.Connection) -> None:
    before = ask(WEEK)

    split_coverage_by_arm(changed)

    assert ask(WEEK) == before


def test_day_is_left_out_when_one_group_is_unchecked(changed: psycopg.Connection) -> None:
    # A는 하루가 모두 빠졌고 B는 확인한 기록이 없다. 빠진 시간은 같아 보여도 B의 조회가 남아 있다.
    split_coverage_by_arm(changed)
    day = " where stream = 'event' and coverage_date = '2027-01-27' and arm_code = "
    changed.execute(
        "update experiment.collection_day_coverage set status = 'missing',"
        " gap_from = '2027-01-27 00:00+09', gap_to = '2027-01-28 00:00+09'" + day + "'A'"
    )
    changed.execute("delete from experiment.collection_day_coverage" + day + "'B'")
    one_side = ask(BANNER)

    changed.execute("delete from experiment.collection_day_coverage" + day + "'A'")

    assert one_side == ask(BANNER)


def split_coverage_by_arm(conn: psycopg.Connection) -> None:
    """수집 기록을 그룹마다 한 줄로 나눈다(docs/infra-api/operis-database.md 3-1절)."""
    conn.execute("""
        alter table experiment.collection_day_coverage
            drop constraint collection_day_coverage_pkey,
            add column arm_code text not null default 'A';
        insert into experiment.collection_day_coverage
            (experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at,
             arm_code)
        select experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at, 'B'
        from experiment.collection_day_coverage;
    """)


@pytest.mark.parametrize(
    "change",
    [
        "delete from experiment.collection_day_coverage",
        "update experiment.collection_day_coverage set checked_at = '2027-01-29'",
        "update experiment.collection_day_coverage set status = 'missing'",
    ],
    ids=["기록 없음", "아직 확인 전", "시각을 모름"],
)
def test_unchecked_day_is_missing_as_a_whole(changed: psycopg.Connection, change: Any) -> None:
    changed.execute(change + " where stream = 'event' and coverage_date = '2027-01-27'")

    week = ask(BANNER)

    assert week.gaps is not None
    assert week.gaps[-1] == gap(datetime(2027, 1, 27, tzinfo=KST), 24, "both")
    # 남아 있는 조회를 세면 '하루가 빠졌다'는 말과 값이 어긋난다.
    until_26 = ask(BANNER | {"period_to": "2027-01-26"})
    a, b = (row_of(r, "home_banner").values for r in (week, until_26))
    # 나누는 수만 1.27까지 배정된 고객으로 늘어 값이 조금 작다.
    assert a is not None and b is not None and a["per_customer_b"] < b["per_customer_b"]  # type: ignore[operator]
    assert ask(BANNER | one_day("2027-01-27")).status == "missing"


def test_views_before_assignment_are_not_counted(changed: psycopg.Connection) -> None:
    before = ask(BANNER)
    add_view = """
        insert into experiment.customer_events
            (event_key, experiment_id, customer_id, occurred_at, event_type, product_id, entry_path)
        select 'test-' || %(minutes)s, 1, a.customer_id,
               a.assigned_at + make_interval(mins => %(minutes)s), 'product_view', p.product_id,
               'home_banner'
        from experiment.assignments a, catalog.products p
        where p.product_code = %(code)s
          and a.assigned_at between '2027-01-22 12:00+09' and '2027-01-22 13:00+09'
        order by a.customer_id limit 1
    """

    changed.execute(add_view, {"minutes": -1, "code": KNITS[0]})
    assert ask(BANNER) == before
    changed.execute(add_view, {"minutes": 1, "code": KNITS[0]})
    assert ask(BANNER) != before


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("scenario", ["offset", "wobble", "growth", "gap"])
@pytest.mark.parametrize("path", ["home_banner", "search", "other"])
def test_hidden_product_cannot_be_found_by_subtracting(scenario: Scenario, path: EntryPath) -> None:
    for choice in ({"product_group": "non_promo"}, {"product_group": "promo"}):
        params = WEEK | one_day("2027-01-21") | choice | {"entry_path": path}
        result = ask(params, scenario)
        seen = {row.row_key for row in result.rows if row.status == "ok"}
        with read_posong(scenario, AS_OF) as conn:
            conditions = _run.ProductConditions.model_validate(params)
            chosen = _run.choose_products(experiment_products(conn, 1), conditions)
            unseen = [p.id for p in chosen if p.code not in seen]
            day = date(2027, 1, 21)
            viewers = compare_views(conn, 1, [day], day, {"x": ([path], unseen)})["x"].customers

        assert path not in seen or all(n == 0 or n >= 5 for n in viewers.values()), viewers


@pytest.mark.usefixtures("reader")
def test_hidden_viewers_are_counted_on_the_asked_path() -> None:
    # 검색으로 본 고객은 PRD-00006만 3명과 4명이다. 다른 경로까지 세면 5명이 넘어 안전해 보인다.
    codes = ["PRD-00003", "PRD-00004", "PRD-00006"]
    period = {"period_from": "2027-01-21", "period_to": "2027-01-24"}

    result = ask(period | {"product_codes": codes, "entry_path": "search"})

    status = {row.row_key: row.status for row in result.rows}
    assert status["search"] == "ok" and status["PRD-00006"] == "low_count"
    assert list(status.values()).count("low_count") == 2


@pytest.mark.usefixtures("reader")
def test_products_with_few_viewers_are_hidden() -> None:
    result = ask(WEEK | {"product_group": "non_promo", "entry_path": "other"})

    assert result.rows[0].row_key == "other" and result.rows[0].status == "ok"
    assert "고객이 적어 순서에 넣지 않았습니다" in (result.next_action or "")


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"period_to": "2027-01-28"}, "끝일을 2027-01-27까지로"),
        ({"period_from": "2027-01-20"}, "2027-01-21부터 2027-02-03까지"),
        ({"product_group": None, "product_codes": ["PRD-99999"]}, "`PRD-99999`는 없는 상품"),
    ],
)
def test_wrong_input_says_how_to_fix_it(change: dict[str, Any], message: str) -> None:
    result = ask(WEEK | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


@pytest.mark.usefixtures("reader")
def test_experiment_not_approved_yet_is_a_failure() -> None:
    assert ask(WEEK, as_of=datetime(2027, 1, 19, 10, tzinfo=KST)).status == "query_failed"


def test_customer_of_two_paths_is_counted_once(changed: psycopg.Connection) -> None:
    set_as_of(changed, AS_OF)
    day = date(2027, 1, 21)
    ids = [p.id for p in experiment_products(changed, 1)]
    paths: Sequence[EntryPath] = ["search", "list"]
    row = changed.execute(
        """
        select count(distinct customer_id)
        from experiment.customer_events join experiment.assignments using (customer_id)
        where event_type = 'product_view' and entry_path in ('search', 'list') and arm_code = 'A'
          and occurred_at between '2027-01-21 00:00+09' and '2027-01-22 00:00+09'
        """
    ).fetchone()

    both = compare_views(changed, 1, [day], day, {"both": (paths, ids)})["both"]

    assert row == (both.customers["A"],)


# 아래는 DB 없이 본다.


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"product_group": None}, "하나를 반드시 넣어"),
        ({"entry_path": "banner"}, "home_banner, search, list, other 가운데 하나"),
        ({"size_code": "M"}, "나머지를 빼고"),
        ({"entry_path": "CUS-0000001"}, "entry_path 칸"),
    ],
)
def test_wrong_input_is_refused(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], message: str
) -> None:
    # DB가 꺼져 있어도 '조회 실패'가 아니라 고칠 곳을 알려 준다.
    monkeypatch.setattr(_run, "read_posong", MagicMock(side_effect=psycopg.OperationalError))

    result = ask(WEEK | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")
    assert "CUS" not in result.model_dump_json()


def test_guide_names_only_conditions_the_tool_takes() -> None:
    wrong = {"period_from": None, "period_to": "2027-01-27"}

    assert "유입 경로" not in (product_sales("offset", AS_OF, 1, 1, wrong).next_action or "")


@pytest.mark.parametrize(
    ("few", "hidden"),
    [
        ([], []),
        (["home_banner"], ["total", "home_banner"]),
        (["other"], ["total", "other"]),
        # search_and_list에서 list를 빼면 search가 나온다.
        (["search"], ["total", "search", "search_and_list"]),
        (["list"], ["total", "list", "search_and_list"]),
    ],
    ids=str,
)
def test_rows_that_reveal_a_hidden_path_are_hidden_too(few: list[str], hidden: list[str]) -> None:
    compared = {
        key: ComparedRow(Comparison(1, 1, 0), {"A": 4 if key in few else 50, "B": 50})
        for key in PATH_ROWS
    }

    rows, guide = pick_path_rows(compared)

    assert [row.row_key for row in rows] == PATH_ROWS
    assert [row.row_key for row in rows if row.status == "low_count"] == hidden
    assert (guide is not None) == bool(hidden)
