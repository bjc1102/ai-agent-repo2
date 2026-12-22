"""터미널 하네스의 실행 환경."""

from pathlib import Path


HARNESS_ROOT = Path(__file__).resolve().parent.parent
CACHE_ROOT = HARNESS_ROOT / ".cache"
