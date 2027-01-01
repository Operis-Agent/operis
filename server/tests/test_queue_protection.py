import os


def test_fails_only_in_merge_queue():
    # 병합 대기열에서만 실패한다. 합친 결과의 검사가 실패한 PR이 병합되지 않는지 보는 시험이다.
    assert os.environ.get("GITHUB_EVENT_NAME") != "merge_group"


def test_new_commit_cancels_approval():
    # 승인 뒤 새 커밋을 올리면 승인이 취소되는지 보는 시험이다.
    assert True
