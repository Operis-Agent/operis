import logging
import sys

from operis.worker.run import main

if __name__ == "__main__":
    queue = sys.argv[1] if len(sys.argv) == 2 else ""
    if queue not in ("check", "ai"):
        sys.exit("사용법: python -m operis.worker check 또는 ai")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    main(queue)
