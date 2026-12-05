"""Точка входа CLI `hanzi-anki` (init / check / build)."""

from __future__ import annotations

import sys
from pathlib import Path

from hanzi_anki import __version__


def _ensure_engine_path() -> None:
    package_dir = Path(__file__).resolve().parent
    candidates = (
        package_dir / "_core",  # установленный wheel
        package_dir.parent,  # dev-режим из репозитория (src/)
    )
    for candidate in candidates:
        if (candidate / "build_course.py").is_file():
            path_str = str(candidate)
            if path_str not in sys.path:
                sys.path.insert(0, path_str)
            return
    raise RuntimeError("Не найдены модули ядра hanzi-anki (_core/build_course.py)")


def main(argv: list[str] | None = None) -> int:
    _ensure_engine_path()
    import build_course

    return build_course.main(argv, prog="hanzi-anki", version=__version__)


if __name__ == "__main__":
    raise SystemExit(main())
