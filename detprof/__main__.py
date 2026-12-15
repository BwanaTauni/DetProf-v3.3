"""DetProf v3.3 — точка входа: python -m detprof <brief|run|bench|seal|build|restore>.

Команд ровно шесть; коды выхода 0/10/20/30 — см. config.py и AGENT.md.
"""
import sys

from detprof.cli import main

if __name__ == "__main__":
    sys.exit(main())
