"""검사 1번. 문장의 숫자가 근거로 붙인 값과 같은지 본다. 설계는 docs/tools/answer-check.md 2절.

문장과 조회한 글을 같은 방법으로 읽어 견준다. 값이 글이어도(저장된 조사, 조항) 따로 다루지 않는다.
"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import NamedTuple

from pydantic import JsonValue

from operis.contracts.investigation_request import InvestigationReceipt
from operis.contracts.investigation_result import Sentence
from operis.contracts.tool_result import ToolResult

Queries = dict[int, ToolResult | InvestigationReceipt]
Moment = dict[str, int]  # {"월": 1, "일": 26, "시": 9, "분": 34}. 적히지 않은 칸은 넣지 않는다.

_SCALES = {
    "천만": 10**7,
    "백만": 10**6,
    "십만": 10**5,
    "억": 10**8,
    "만": 10**4,
    "천": 1000,
    "백": 100,
}
_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
_SCALE = rf"(?:(?:{'|'.join(_SCALES)})(?!큼))"  # '3만큼'의 만은 단위가 아니다
_UNIT = rf"\s?(?:원|회|개|명|%|배|점|건|장|번|시간|{_SCALE})"
_TIMES = r"\s?배(?![너송정포치제경열관달분])"  # '배너', '배송'의 배는 배수가 아니다
_CLOCK = r"(?:오[전후]\s?)?\d{1,2}시(?!간)(?:\s?\d{1,2}분)?"
# 앞에서부터 먼저 맞는 것으로 읽으므로 순서가 뜻을 정한다.
_TOKEN = re.compile(
    rf"""
    # 값이 아닌 숫자. 조항 이름표에는 호와 장이 없어 견줄 곳이 없다.
    (?P<skip>1\s?(?:[인명]당|인\b)|95%\s?(?:신뢰|구간|확률|수준)|제\s?\d+[호장]
        |(?<![\d.,])0(?:보다|[을를이가에]\s?(?:포함|들|걸|사이|아니|아닌|아닙)))
    # 글에 그대로 있어야 하는 말. 조항 이름표에는 '조의2'가 없어 법 조항을 옮긴 글과 견준다.
    |(?P<phrase>(?:제\s?)?\d+조의\s?\d+(?:\s?제\s?\d+항)?|절반|반토막|(?<![가-힣])반으로|갑절|곱절|\d+분의\s?\d+
        |(?:(?<![가-힣])[두세네몇]|{_NUMBER}){_TIMES})
    |(?P<clause>(?:제\s?)?\d+조(?!각|\s?원)(?:\s?제?\s?\d+항)?|제\s?\d+항
        |(?<![A-Za-z0-9])[vV]\d+(?:\.\d+)*
        |(?<![\d,./~-])\d{{1,2}}-\d{{1,2}}(?!\d|[,./~-]\d|{_UNIT}))
    # '270mm'는 이름표가 아니라 270이다.
    |(?P<code>(?<![A-Za-z0-9])(?=[A-Za-z0-9.-]*\d)(?!\d+(?:mm|cm|kg|g)(?![A-Za-z0-9]))
        \d*[A-Za-z][A-Za-z0-9]*(?:[.-][A-Za-z0-9]+)*)
    |(?P<moment>(?<![\d.,])
        (?:(?:(?:\d{{4}}년(?:\s?\d{{1,2}}월)?|\d{{1,2}}월)(?:\s?\d{{1,2}}일)?|\d{{1,2}}일)
        (?:\s?{_CLOCK})?|{_CLOCK})(?:\s?(?:기준|집계|현재))?)
    |(?P<short>(?<![\d.,/])(?:1[0-2]|0?[1-9])[./](?:3[01]|[12]\d|0?[1-9])(?!\d|[.,]\d|{_UNIT}))
    # '2026 겨울 니트 기획전'처럼 '년' 없이 적은 해
    |(?P<year>(?<![\d.,])20\d\d(?!\d|[.,]\d|{_UNIT}))
    |(?P<number>(?:(?<![가-힣])약\s?)?{_NUMBER}(?:\s?{_SCALE}(?:\s?{_NUMBER})?)*)
    """,
    re.VERBOSE,
)


class _Said(NamedTuple):
    """글에서 읽은 숫자 하나. '26일'은 날짜일 수도 날수일 수도 있어 둘 다 둔다."""

    kind: str
    text: str
    number: Decimal | None = None
    place: Decimal = Decimal(1)  # 글에 적힌 자리. 0.02면 0.01이다
    moment: Moment | None = None


@dataclass
class _Evidence:
    """문장이 붙인 근거에서 읽은 값."""

    numbers: list[Decimal] = field(default_factory=list[Decimal])
    moments: list[Moment] = field(default_factory=list[Moment])
    as_of: list[Moment] = field(default_factory=list[Moment])
    codes: set[str] = field(default_factory=set[str])
    phrases: list[str] = field(default_factory=list[str])
    labels: list[list[str]] = field(default_factory=list[list[str]])  # 조항 이름표를 /로 나눈 것

    def add(self, value: JsonValue, key: str = "") -> None:
        if isinstance(value, dict):
            for name, each in value.items():
                self._add_text(name, is_end=False)  # 사이즈별 재고는 260이 칸의 이름이다
                self.add(each, name)
        elif isinstance(value, list):
            for each in value:
                self.add(each, key)
        elif isinstance(value, str):
            self._add_text(value, is_end=key in ("to", "ends_at", "ended_at"))
        elif value is not None and not isinstance(value, bool):
            self.numbers.append(abs(Decimal(str(value))))

    def _add_text(self, text: str, *, is_end: bool) -> None:
        for said in _read(text):
            if said.number is not None:
                self.numbers.append(said.number)
            if said.moment is not None:
                self.moments.append(said.moment)
                if is_end and said.moment.get("시") == said.moment.get("분") == 0:
                    self.moments.append(_day_before(said.moment))
            if said.kind == "code":
                self.codes.add(said.text)
            # 판(v1.4)은 넣지 않는다. 조항의 글에 적힌 옛 판이 지금 판의 근거가 된다.
            if said.kind == "phrase" or (said.kind == "clause" and said.text[0] not in "vV"):
                self.phrases.append(said.text)

    def has(self, said: _Said) -> bool:
        if said.kind == "code":
            return said.text in self.codes
        if said.kind == "clause" and any(_is_label_of(said.text, label) for label in self.labels):
            return True
        if said.kind == "clause" and "조" not in said.text:
            return said.text in self.phrases  # '제21조 제1항'은 다른 조의 '제1항'의 근거가 아니다
        if said.kind in ("phrase", "clause"):
            # '제21조 제1항'은 '21조'의 근거다.
            # '1.5배'는 '5배'의, '제21조의2'는 '21조'의 근거가 아니다.
            whole = re.compile(rf"(?<![\d.,]){re.escape(said.text)}(?!\d|의)")
            return any(whole.search(phrase) for phrase in self.phrases)
        return self._has_number(said) or self._has_moment(said)

    def _has_number(self, said: _Said) -> bool:
        if said.number is None:
            return False
        if said.number == 0:  # 0.021을 반올림해 0으로 적으면 본 적이 없다는 말이 된다.
            return 0 in self.numbers
        # 적힌 자리까지 반올림(0.5는 올림)하면 같은 값이다. 1만으로 줄여 쓴 5,100처럼 자리는 맞아도
        # 많이 다른 값은 막는다.
        return any(
            -said.place <= 2 * (value - said.number) < said.place
            and (said.place <= 1 or 10 * abs(value - said.number) <= said.number)
            for value in self.numbers
        )

    def _has_moment(self, said: _Said) -> bool:
        if said.moment is None:
            return False
        # 집계한 날은 자료에 든 날이 아니므로, 날짜만 적었으면 집계 시각과 견주지 않는다.
        is_as_of = "시" in said.moment or said.text.endswith(("기준", "집계", "현재"))
        for known in self.moments + (self.as_of if is_as_of else []):
            # 조회한 글에 해가 없으면 해는 견주지 않는다.
            wanted = {unit: n for unit, n in said.moment.items() if unit != "년" or "년" in known}
            if wanted and wanted.items() <= known.items():
                return True
        return False

    def __str__(self) -> str:
        moments = [
            " ".join(f"{number}{unit}" for unit, number in moment.items())
            for moment in self.moments + self.as_of
        ]
        known = [f"{number:,}" for number in self.numbers] + moments
        return ", ".join(dict.fromkeys(known + ["/".join(label) for label in self.labels]))


def number_problem(sentence: Sentence, queries: Queries) -> str | None:
    evidence = _gather(sentence, queries)
    wrong = [said.text for said in _read(sentence.text) if not evidence.has(said)]
    if not wrong:
        return None
    known = str(evidence) or "없음"
    return f"붙인 근거에 없는 숫자입니다: {', '.join(wrong)}. 근거에 있는 값: {known}"


def _gather(sentence: Sentence, queries: Queries) -> _Evidence:
    evidence = _Evidence()
    for ref in sentence.refs:
        query = queries.get(ref.query_no)
        if isinstance(query, InvestigationReceipt):
            evidence.add(query.target.model_dump(mode="json", include={"target_date"}))
        if not isinstance(query, ToolResult):
            continue
        for row in query.rows:
            if row.row_key == ref.row_key:
                evidence.codes |= {said.text for said in _read(row.row_key) if said.kind == "code"}
                evidence.add(row.model_dump(mode="json", include={"values", "diff"}))
                if len(label := row.row_key.split("/")) > 2:
                    evidence.labels.append(label)
        evidence.add(
            query.model_dump(
                mode="json",
                include={"conditions", "gaps", "next_action"},
                # 찾을 말에는 마케터가 적은 숫자가 들어 있다. 조회한 값이 아니다.
                exclude={"conditions": {"search_texts", "experiment_id"}},
            )
        )
        if query.as_of:
            evidence.as_of.append(_moment(f"{query.as_of:%Y년 %m월 %d일 %H시 %M분}"))

    # 붙인 줄을 세어 "2개 있습니다"라고 말한다. 한 줄이면 넣지 않는다. '1회'가 모두 맞게 된다.
    cited = Counter(ref.query_no for ref in set(sentence.refs) if ref.row_key)
    evidence.numbers += [Decimal(count) for count in cited.values() if count > 1]

    # 이름에 든 숫자(26W)를 막지 않게 이번에 조회한 상품 모두의 이름을 넣는다.
    names: dict[str, str] = {}
    for query in queries.values():
        if isinstance(query, ToolResult):
            names |= query.product_names or {}
    evidence.add(list(names.values()))
    return evidence


def _read(text: str) -> Iterator[_Said]:
    # 2027-01-26T09:34:31+09:00, 2026.12.24, 16:30을 모두 '1월 26일 9시 34분' 꼴로 맞춘다.
    text = re.sub(
        r"(?<![A-Za-z0-9.-])(\d{4})[.-]\s?(\d{1,2})[.-]\s?(\d{1,2})(?!\d)", r"\1년 \2월 \3일", text
    )
    text = re.sub(
        r"[T\s]*(?<!\d)(\d{1,2}):(\d{2})(?::\d{2}(?:\.\d+)?)?(?:\+09:00)?", r" \1시 \2분", text
    )
    # 저장된 조사는 '1.25 13:00'으로 적는다. 시각이 뒤따르면 날짜다.
    text = re.sub(r"(?<![\d.,/])(\d{1,2})[./](\d{1,2})(?=\s+\d{1,2}시(?!간))", r"\1월 \2일", text)
    # '21~27일'은 '21일~27일'이다.
    text = re.sub(r"(?<![\d.,/-])(\d{1,2})\s?[~∼–-]\s?(?=\d{1,2}(일|시(?!간)))", r"\1\2~", text)
    # '약'은 줄여 쓴 값에만 뜻이 있다. 남겨 두면 '약 2배', '약 9시'의 숫자를 보통 값으로 읽는다.
    text = re.sub(rf"약\s?(?={_NUMBER}{_TIMES}|\d+분의\s?\d|\d{{1,2}}시(?!간))", "", text)
    # '오후 1시부터 4시 30분까지'의 4시도 오후다.
    text = re.sub(
        r"(오후\s?\d{1,2}시(?:\s?\d{1,2}분)?\s?(?:부터|에서|[~∼–-])\s?)(?=\d{1,2}시)",
        r"\1오후 ",
        text,
    )
    for found in _TOKEN.finditer(text):
        kind, word = str(found.lastgroup), found.group()
        if kind == "moment":
            moment = _moment(word)
            alone = len(moment) == 1 and ("일" in moment or "년" in moment)
            number = Decimal(next(iter(moment.values()))) if alone else None
            yield _Said(kind, word, number=number, moment=moment)
        elif kind == "short":
            month, day = re.split(r"[./]", word)
            number, place = _number(word) if "." in word else (None, Decimal(1))
            yield _Said(kind, word, number, place, {"월": int(month), "일": int(day)})
        elif kind == "year":
            yield _Said(kind, word, Decimal(word), moment={"년": int(word)})
        elif kind == "number":
            yield _Said(kind, word, *_number(word))
        elif kind != "skip":
            yield _Said(kind, word)


def _number(word: str) -> tuple[Decimal, Decimal]:
    """값과 적힌 자리. '1만 2,000'은 (12000, 1), '1.2만'은 (12000, 1000)이다."""
    total, place = Decimal(0), Decimal(1)
    for digits, scale in re.findall(rf"({_NUMBER})\s?({_SCALE})?", word):
        number = Decimal(digits.replace(",", ""))
        # '약 25,000'의 끝자리 0은 적힌 값이 아니라 줄여 쓴 자리다.
        number_place = number.normalize() if word.startswith("약") else number
        exponent = int(number_place.as_tuple().exponent)
        total += number * _SCALES.get(scale, 1)
        place = Decimal(10) ** exponent * _SCALES.get(scale, 1)
    return total, place


def _moment(word: str) -> Moment:
    moment = {unit: int(number) for number, unit in re.findall(r"(\d+)([년월일시분])", word)}
    if "시" in moment:
        moment.setdefault("분", 0)
        if "오후" in word and moment["시"] < 12:
            moment["시"] += 12
        elif "오전" in word and moment["시"] == 12:
            moment["시"] = 0
    return moment


def _day_before(midnight: Moment) -> Moment:
    """끝 시각이 0시면 전날까지다. 2월 4일 0시에 끝난 행사는 2월 3일에 끝났다고 말한다."""
    day = date(midnight["년"], midnight["월"], midnight["일"]) - timedelta(days=1)
    return {"년": day.year, "월": day.month, "일": day.day, "시": 24, "분": 0}


def _is_label_of(said: str, label: list[str]) -> bool:
    """label은 [문서 코드, 판, 조, 항]이다."""
    if said[0] in "vV":
        return said.lower() == label[1].lower()
    numbers = re.findall(r"\d+", said)
    start = 3 if "항" in said and "조" not in said else 2
    return label[start : start + len(numbers)] == numbers
