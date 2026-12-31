"""Точка входа для запуска из PyCharm без установки пакета: Run 'main.py'."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from tikholenta.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(["run"]))
