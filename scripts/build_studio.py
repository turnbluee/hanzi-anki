"""Собрать статический сайт hanzi-anki Studio (для GitHub Pages и локального запуска).

Результат: каталог `site/` с файлами `studio/*`, свежим wheel `wheels/hanzi_anki-*.whl`,
опциональным встроенным шрифтом KaiTi (`fonts/kaiti.woff2`), `app-config.json` и `.nojekyll`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYODIDE_INDEX_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.6/full/"
KAITI_SOURCE_URL = (
    "https://github.com/lxgw/LxgwWenKai-Lite/releases/download/v1.530/LXGWWenKaiLite-Regular.ttf"
)
KAITI_SOURCE_SHA256 = "f799a538a3355877e597a0ae04050e897932c9ae7689eb9227c2953c5dd549ea"


def _build_wheel(wheels_dir: Path) -> Path:
    wheels_dir = wheels_dir.resolve()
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


def _collect_hanzi_writer_chars() -> str:
    data_zip = ROOT / "assets" / "vendor" / "hanzi-writer-data.zip"
    if not data_zip.is_file():
        raise RuntimeError(f"Не найден архив данных прописи для подрезки шрифта: {data_zip}")
    chars = {chr(code) for code in range(32, 127)}
    chars.update("，。、；：？！（）《》「」『』【】“”‘’—–…·／｜～№")
    chars.update("АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя")
    with zipfile.ZipFile(data_zip) as zf:
        for name in zf.namelist():
            if not name.endswith(".json"):
                continue
            stem = name.rsplit("/", 1)[-1][:-5]
            if len(stem) == 1:
                chars.add(stem)
    return "".join(sorted(chars))


def _download_verified_kaiti(target: Path) -> None:
    print(f"Скачиваю KaiTi (LXGW WenKai Lite): {KAITI_SOURCE_URL}")
    req = urllib.request.Request(KAITI_SOURCE_URL, headers={"User-Agent": "hanzi-anki-studio-builder"})
    hasher = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=60) as resp, target.open("wb") as handle:
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            hasher.update(chunk)
            handle.write(chunk)
    digest = hasher.hexdigest()
    if digest != KAITI_SOURCE_SHA256:
        target.unlink(missing_ok=True)
        raise RuntimeError(
            f"Не совпала контрольная сумма SHA-256 для {KAITI_SOURCE_URL}: "
            f"ожидалось {KAITI_SOURCE_SHA256}, получено {digest}"
        )


def _prepare_builtin_kaiti(output_dir: Path, source_font: Path | None = None) -> Path:
    """Подготовить встроенный KaiTi (LXGW WenKai Lite, SIL OFL 1.1) в WOFF2."""
    from fontTools import subset as ft_subset
    from fontTools.ttLib import TTFont

    fonts_dir = output_dir / "fonts"
    fonts_dir.mkdir(parents=True, exist_ok=True)
    target = fonts_dir / "kaiti.woff2"
    chars = _collect_hanzi_writer_chars()

    with tempfile.TemporaryDirectory() as tmp:
        if source_font is not None:
            ttf_path = source_font.resolve()
        else:
            ttf_path = Path(tmp) / "LXGWWenKaiLite-Regular.ttf"
            _download_verified_kaiti(ttf_path)

        with TTFont(ttf_path, recalcTimestamp=False) as font:
            options = ft_subset.Options()
            options.name_IDs = ["*"]
            options.name_languages = ["*"]
            options.name_legacy = True
            subsetter = ft_subset.Subsetter(options=options)
            subsetter.populate(text=chars)
            subsetter.subset(font)
            font.flavor = "woff2"
            font.save(target)
    return target


def _validate_safe_output_dir(output_dir: Path, studio_src: Path) -> None:
    resolved = output_dir.resolve()
    root_resolved = ROOT.resolve()
    studio_resolved = studio_src.resolve()
    if resolved in (root_resolved, studio_resolved, *root_resolved.parents, *studio_resolved.parents):
        raise RuntimeError(
            f"Отказ от записи в защищённый каталог {resolved}: укажите отдельный каталог сборки (например site/)."
        )
    if resolved.exists():
        if not resolved.is_dir():
            raise RuntimeError(f"Путь вывода уже существует и не является каталогом: {resolved}")
        existing_items = list(resolved.iterdir())
        if existing_items and not (resolved / "app-config.json").is_file():
            raise RuntimeError(
                f"Каталог {resolved} не пуст и не похож на предыдущую сборку Studio (нет app-config.json). "
                "Чтобы не удалить чужие файлы, укажите пустой каталог или очистите его вручную."
            )


def build_studio(
    output_dir: Path,
    *,
    fetch_kaiti: bool = False,
    kaiti_source: Path | None = None,
) -> Path:
    output_dir = output_dir.resolve()
    studio_src = ROOT / "studio"
    if not studio_src.is_dir():
        raise RuntimeError(f"Не найдена папка студии: {studio_src}")
    _validate_safe_output_dir(output_dir, studio_src)

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(tempfile.mkdtemp(dir=output_dir.parent, prefix=f".{output_dir.name}-build-"))
    backup_dir: Path | None = None
    try:
        for item in sorted(studio_src.iterdir()):
            if item.is_file():
                shutil.copy2(item, staging_dir / item.name)

        wheel = _build_wheel(staging_dir / "wheels")
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        version = str(pyproject["project"]["version"])

        builtin_kaiti_path: str | None = None
        if fetch_kaiti or kaiti_source is not None:
            kaiti_file = _prepare_builtin_kaiti(staging_dir, source_font=kaiti_source)
            builtin_kaiti_path = f"fonts/{kaiti_file.name}"
            print(
                f"Подготовлен встроенный KaiTi: {kaiti_file.name} "
                f"({kaiti_file.stat().st_size / 1_048_576:.2f} МБ)"
            )

        config = {
            "version": version,
            "wheelPath": f"wheels/{wheel.name}",
            "pyodideIndexURL": PYODIDE_INDEX_URL,
            "builtinKaitiPath": builtin_kaiti_path,
            "builtinKaitiLabel": "KaiTi (LXGW WenKai Lite)",
        }
        (staging_dir / "app-config.json").write_text(
            json.dumps(config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        (staging_dir / ".nojekyll").write_text("", encoding="utf-8")

        if output_dir.exists():
            backup_dir = Path(tempfile.mkdtemp(dir=output_dir.parent, prefix=f".{output_dir.name}-prev-"))
            backup_dir.rmdir()
            output_dir.rename(backup_dir)
        staging_dir.rename(output_dir)
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir)
        return output_dir
    except BaseException:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        if backup_dir is not None and backup_dir.exists() and not output_dir.exists():
            backup_dir.rename(output_dir)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "site")
    parser.add_argument(
        "--fetch-kaiti",
        action="store_true",
        help="Скачать и подрезать встроенный открытый шрифт KaiTi (LXGW WenKai Lite) в site/fonts/kaiti.woff2",
    )
    parser.add_argument(
        "--kaiti-source",
        type=Path,
        default=None,
        help="Локальный TTF/WOFF2-исходник KaiTi вместо скачивания",
    )
    args = parser.parse_args(argv)
    out = build_studio(args.output_dir, fetch_kaiti=args.fetch_kaiti, kaiti_source=args.kaiti_source)
    wheel = next((out / "wheels").glob("hanzi_anki-*.whl"))
    print(f"Студия собрана: {out} (wheel: {wheel.name}, {wheel.stat().st_size / 1_048_576:.2f} МБ)")
    print(f"Локальный просмотр: python -m http.server --directory {out} 8000")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
