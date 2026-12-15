"""DetProf v3.1 — точка входа: python -m detprof <brief|run|bench|seal|build|restore>."""
import sys

from detprof.cli import main

if __name__ == "__main__":
    sys.exit(main())
