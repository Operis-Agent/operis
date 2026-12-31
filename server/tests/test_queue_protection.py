import os


def test_fails_only_in_merge_queue():
    # 병합 대기열에서만 실패한다. 합친 결과의 검사가 실패한 PR이 병합되지 않는지 보는 시험이다.
    assert os.environ.get("GITHUB_EVENT_NAME") != "merge_group"
