"""Compatibilidad con el kit anterior: el alta usa el motor declarativo de KronRAG."""

import sys

from kronrag.bootstrap import main
from kronrag.core.errors import KronRAGError

if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except KronRAGError as error:
        raise SystemExit(error.detail) from None
