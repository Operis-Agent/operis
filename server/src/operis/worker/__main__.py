import sys

WORKERS = ("check", "ai")


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in WORKERS:
        sys.exit("사용법: python -m operis.worker check 또는 ai")
    # queue 라이브러리를 정한 뒤 작업을 꺼내 실행하는 코드로 바꾼다.
    sys.exit(f"{sys.argv[1]} worker의 queue가 아직 연결되지 않았습니다.")


if __name__ == "__main__":
    main()
