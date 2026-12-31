"""계약 6의 가짜 결과. 1.28에 1.27 점검분의 조사를 맡겼을 때다.

실험 번호와 사용자는 시연 DB(posong_demo_offset)의 값이다. 대화, 조회, 작업 번호는 [예시]다.
"""

from datetime import date

from operis.contracts.investigation_request import (
    InvestigationReceipt,
    InvestigationRequest,
    InvestigationTarget,
)

_TARGET_DATE = date(2027, 1, 27)

# 마케터가 대화에서 부탁한 조사
REQUEST_BY_MARKETER = InvestigationRequest(
    experiment_id=1,
    target_date=_TARGET_DATE,
    request_text="검색 쪽을 더 봐 줘",
    requested_by="marketer.kim",
    conversation_id=1,
)

# 점검 worker가 넣은 아침 조사
REQUEST_BY_CHECK = InvestigationRequest(
    experiment_id=1,
    target_date=_TARGET_DATE,
    request_text=None,
    requested_by=None,
    conversation_id=None,
)

RECEIPT_ACCEPTED = InvestigationReceipt(
    query_no=5,
    receipt_status="accepted",
    job_id=31,
    target=InvestigationTarget(experiment_id=1, target_date=_TARGET_DATE),
    reason=None,
)
