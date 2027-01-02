import sys

from operis.worker.run import main, set_up_logging

if __name__ == "__main__":
    queue = sys.argv[1] if len(sys.argv) == 2 else ""
    if queue not in ("check", "ai"):
        sys.exit("사용법: python -m operis.worker check 또는 ai")
    set_up_logging()
    main(queue)
