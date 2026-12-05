"""Собрать статический сайт hanzi-anki Studio (для GitHub Pages и локального запуска).

Результат: каталог `site/` с файлами `studio/*`, свежим wheel `wheels/hanzi_anki-*.whl`,
`app-config.json` и `.nojekyll`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYODIDE_INDEX_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.6/full/"


def _build_wheel(wheels_dir: Path) -> Path:
    wheels_dir.mkdir(parents=True, exist_ok=True)
    for stale in wheels_dir.glob("*.whl"):
        stale.unlink()

    try:
        from hatchling.build import build_wheel as hatch_build_wheel
    except ImportError:
        subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "-w", str(wheels_dir), str(ROOT)],
            check=True,
        )
    else:
        prev = os.getcwd()
        try:
            os.chdir(ROOT)
            hatch_build_wheel(str(wheels_dir))
        finally:
            os.chdir(prev)

    wheels = sorted(wheels_dir.glob("hanzi_anki-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Ожидался ровно один wheel hanzi_anki-*.whl в {wheels_dir}, найдено: {wheels}")
    return wheels[0]


def build_studio(output_dir: Path) -> Path:
    studio_src = ROOT / "studio"
    if not studio_src.is_dir():
        raise RuntimeError(f"Не найдена папка студии: {studio_src}")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for item in sorted(studio_src.iterdir()):
        if item.is_file():
            shutil.copy2(item, output_dir / item.name)

    wheel = _build_wheel(output_dir / "wheels")
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = str(pyproject["project"]["version"])

    config = {
        "version": version,
        "wheelPath": f"wheels/{wheel.name}",
        "pyodideIndexURL": PYODIDE_INDEX_URL,
    }
    (output_dir / "app-config.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")
    return output_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "site")
    args = parser.parse_args(argv)
    out = build_studio(args.output_dir)
    wheel = next((out / "wheels").glob("hanzi_anki-*.whl"))
    print(f"Студия собрана: {out} (wheel: {wheel.name}, {wheel.stat().st_size / 1_048_576:.2f} МБ)")
    print(f"Локальный просмотр: python -m http.server --directory {out} 8000")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
