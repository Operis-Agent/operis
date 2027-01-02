"""고객별 기록이 섞였는지 본다. 보낸 글과 받은 글에 모두 쓴다(ai-client.md 3절)."""

import json
import re

from pydantic import JsonValue

# JSON으로 바꾼 글에서는 줄바꿈이 \n이라 번호 앞에 n이 붙는다. 그래서 앞 글자는 보지 않는다.
_CUSTOMER = re.compile(r"CUS-[A-Z0-9]|(?i:cus-(?:live-)?\d|customer_id)")
# C를 \u0043으로 적은 글자. JSON 안의 JSON이면 역슬래시가 여럿이다.
_ESCAPED = re.compile(r"\\+u([0-9a-fA-F]{4})")


def has_customer_data(value: JsonValue) -> bool:
    text = json.dumps(value, ensure_ascii=False)
    return bool(_CUSTOMER.search(_ESCAPED.sub(lambda found: chr(int(found[1], 16)), text)))
