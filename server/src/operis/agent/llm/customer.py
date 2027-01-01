"""고객별 기록이 섞였는지 본다. 보낸 글과 받은 글에 모두 쓴다(ai-client.md 3절)."""

import json
import re

from pydantic import JsonValue

# JSON으로 바꾼 글에서는 줄바꿈이 \n이라 번호 앞에 n이 붙는다. 그래서 앞 글자는 보지 않는다.
_CUSTOMER = re.compile(r"CUS-[A-Z0-9]|(?i:cus-(?:live-)?\d|customer_id)")


def has_customer_data(value: JsonValue) -> bool:
    return bool(_CUSTOMER.search(json.dumps(value, ensure_ascii=False)))
