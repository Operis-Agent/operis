"""글을 벡터로 바꾼다. 문서를 넣을 때와 질문으로 찾을 때 같은 모델을 써야 견줄 수 있다."""

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

_NAME = "dragonkue/snowflake-arctic-embed-l-v2.0-ko"
# 저장소의 파일이 바뀌어도 전에 넣은 벡터와 견줄 수 있게 버전을 고정한다.
_REVISION = "55ec6e9358a56d56af759bc8372e970caf8c305f"


def embed(texts: list[str]) -> list[list[float]]:
    """길이가 1인 1,024차원 벡터. 글은 밖으로 보내지 않고 이 컴퓨터에서 계산한다."""
    return _model().encode(texts, batch_size=8, show_progress_bar=True).tolist()


def embed_questions(texts: list[str]) -> list[list[float]]:
    """찾을 말의 벡터. 이 모델은 찾을 말 앞에만 정해진 글을 붙여야 문서와 견줄 수 있다."""
    return _model().encode(texts, prompt_name="query", show_progress_bar=False).tolist()


def load_model() -> None:
    """모델을 미리 불러온다. 20초쯤 걸려, 그대로 두면 처음 묻는 사람이 기다린다."""
    _model()


@lru_cache
def _model() -> "SentenceTransformer":
    """처음 쓰는 컴퓨터에서는 모델(2.3GB)을 내려받는다."""
    # 불러오는 데만 몇 초가 걸려, 벡터를 만들지 않는 코드와 테스트는 기다리지 않게 한다.
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(_NAME, revision=_REVISION, device="cpu")
