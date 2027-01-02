"""계약 4의 가짜 결과. 1.27의 원인 조사가 답을 쓴 뒤 검사했을 때다."""

from operis.contracts.answer_check import (
    AnswerCheckRequest,
    AnswerCheckResult,
    AnswerFixResult,
    Failure,
    FailureRecord,
)
from operis.contracts.investigation_result import Ref, Sentence
from operis.contracts.tool_result_fakes import PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER

_SALES = Ref(query_no=PRODUCT_SALES_COMPARISON.query_no, row_key="total")
_HOME_BANNER = Ref(query_no=PRODUCT_VIEWS_HOME_BANNER.query_no, row_key="home_banner")
_COMPETITOR = Sentence(
    text="경쟁사 할인의 영향은 확인하지 못했습니다.",
    kind="unverified",
    refs=[],
    unverified_reason=None,
)


def _request(*sentences: Sentence) -> AnswerCheckRequest:
    return AnswerCheckRequest(
        sentences=list(sentences),
        queries=[PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER],
        recorded_reasons=[],
        asker_role=None,
    )


REQUEST_SUPPORTED = _request(
    Sentence(
        text="비교 니트는 A그룹이 1,371원 적습니다.",
        kind="observed",
        refs=[_SALES],
        unverified_reason=None,
    ),
    Sentence(
        text="비교 니트를 볼 기회가 줄어든 것이 영향을 줬을 수 있습니다.",
        kind="inferred",
        refs=[_HOME_BANNER],
        unverified_reason=None,
    ),
    _COMPETITOR,
)
CHECK_PASSED = AnswerCheckResult(result="pass", failures=[])

# 가격을 조회하지 않고 가격이 올랐다고 말했다
REQUEST_UNSUPPORTED = _request(
    Sentence(
        text="비교 니트 가격이 올라서 덜 팔렸습니다.",
        kind="inferred",
        refs=[],
        unverified_reason=None,
    ),
    _COMPETITOR,
)
CHECK_FAILED = AnswerCheckResult(
    result="fail",
    failures=[
        Failure(
            sentence_index=0,
            check="no_evidence",
            reason="붙인 근거가 없습니다.",
            actions=["requery", "soften", "mark_unverified"],
        )
    ],
)

# 볼 수 없는 문서가 섞였다. 답 전체를 막고 "지금은 이 질문에 답할 수 없습니다."만 보여준다
CHECK_BLOCKED = AnswerCheckResult(
    result="fail",
    failures=[
        Failure(
            sentence_index=None,
            check="confidential",
            reason="4번 조회에 볼 수 없는 문서(POL-COMMISSION)가 있습니다.",
            actions=[],
        )
    ],
)

# 검사하는 AI가 답하지 않았다. 통과가 아니므로 답을 보여주지 않는다
NOT_CHECKED = AnswerCheckResult(result="not_checked", failures=None)

# 가격 문장은 조회해 봐야 한다. 부른 쪽이 가격을 조회한 뒤 다시 부른다
FIX_REQUERY = AnswerFixResult(result="requery", requery=[0])

# 가격은 바뀐 적이 없어 그 문장을 뺐고, 남은 문장은 다시 한 검사를 통과했다
FIX_DONE = AnswerFixResult(
    result="fixed",
    sentences=[None, _COMPETITOR],
    records=[
        FailureRecord(
            run_id=1,
            round=1,
            sentence_index=0,
            sentence_text="비교 니트 가격이 올라서 덜 팔렸습니다.",
            check_name="no_evidence",
            reason="붙인 근거가 없습니다.",
            chosen_action="requery",
            fixed_text=None,
        )
    ],
)
