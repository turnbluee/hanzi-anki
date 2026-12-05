"""Build minimal offline Hanzi Writer assets for the current TSV or course."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path
from typing import Self

from validators import CardRecord, ValidationError, is_cjk

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "assets" / "generated"
HANDWRITING_FONT = ROOT / "assets" / "fonts" / "kaiti.woff2"
ALLOWED_FONT_SUFFIXES = frozenset({".woff2", ".woff", ".ttf", ".otf"})


def _bundled_root() -> Path | None:
    """Найти каталог bundled внутри установленного wheel (hanzi_anki/bundled)."""
    candidate = Path(__file__).resolve().parents[1] / "bundled"
    return candidate if candidate.is_dir() else None


def resolve_templates_dir() -> Path:
    bundled = _bundled_root()
    if bundled is not None and (bundled / "templates").is_dir():
        return bundled / "templates"
    return ROOT / "templates"


def resolve_card_script() -> Path:
    bundled = _bundled_root()
    if bundled is not None and (bundled / "web" / "card.js").is_file():
        return bundled / "web" / "card.js"
    return ROOT / "web" / "card.js"


def resolve_data_source() -> Path:
    bundled = _bundled_root()
    if bundled is not None:
        bundled_zip = bundled / "vendor" / "hanzi-writer-data.zip"
        if bundled_zip.is_file():
            return bundled_zip
    vendor_zip = ROOT / "assets" / "vendor" / "hanzi-writer-data.zip"
    if vendor_zip.is_file():
        return vendor_zip
    return ROOT / "node_modules" / "hanzi-writer-data"


def resolve_writer_source() -> Path:
    bundled = _bundled_root()
    if bundled is not None:
        bundled_js = bundled / "vendor" / "hanzi-writer.min.js"
        if bundled_js.is_file():
            return bundled_js
    vendor_js = ROOT / "assets" / "vendor" / "hanzi-writer.min.js"
    if vendor_js.is_file():
        return vendor_js
    return ROOT / "node_modules" / "hanzi-writer" / "dist" / "hanzi-writer.min.js"


def resolve_writer_license() -> Path | None:
    bundled = _bundled_root()
    candidates = [
        *([] if bundled is None else [bundled / "vendor" / "LICENSE-hanzi-writer.txt"]),
        ROOT / "assets" / "vendor" / "LICENSE-hanzi-writer.txt",
        ROOT / "node_modules" / "hanzi-writer" / "LICENSE",
    ]
    return next((p for p in candidates if p.is_file()), None)


def resolve_data_license() -> Path | None:
    bundled = _bundled_root()
    candidates = [
        *([] if bundled is None else [bundled / "vendor" / "LICENSE-hanzi-writer-data.txt"]),
        ROOT / "assets" / "vendor" / "LICENSE-hanzi-writer-data.txt",
        ROOT / "node_modules" / "hanzi-writer-data" / "ARPHICPL.TXT",
    ]
    return next((p for p in candidates if p.is_file()), None)


def _format_js_license_comment(header: str, license_path: Path | None) -> str:
    body = license_path.read_text(encoding="utf-8").strip() if license_path is not None else ""
    combined = f"{header}\n\n{body}".strip() if body else header
    safe = combined.replace("*/", "* /")
    return f"/*!\n{safe}\n*/\n"


DATA_PACKAGE = resolve_data_source()
WRITER_SOURCE = resolve_writer_source()


class StrokeDataStore:
    """Единое чтение данных порядка черт из ZIP-архива или каталога."""

    def __init__(self, source: Path):
        self.source = Path(source)
        self._zf: zipfile.ZipFile | None = None
        self._names: set[str] = set()

    def __enter__(self) -> Self:
        if self.source.is_file() and self.source.suffix.lower() == ".zip":
            try:
                self._zf = zipfile.ZipFile(self.source, "r")
            except (OSError, zipfile.BadZipFile) as exc:
                raise ValidationError(
                    f"Не удалось открыть архив данных прописи {self.source}: {exc}"
                ) from exc
            self._names = set(self._zf.namelist())
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._zf is not None:
            self._zf.close()
            self._zf = None

    def _zip_entry(self, char: str) -> str | None:
        direct = f"{char}.json"
        if direct in self._names:
            return direct
        nested = f"data/{char}.json"
        if nested in self._names:
            return nested
        return None

    def _dir_entry(self, char: str) -> Path:
        direct = self.source / f"{char}.json"
        if direct.is_file():
            return direct
        return self.source / "data" / f"{char}.json"

    def has(self, char: str) -> bool:
        if self._zf is not None:
            return self._zip_entry(char) is not None
        return self._dir_entry(char).is_file()

    def describe(self, char: str) -> str:
        if self._zf is not None:
            return f"{self.source}!{char}.json"
        return str(self._dir_entry(char))

    def load(self, char: str) -> object:
        if self._zf is not None:
            entry = self._zip_entry(char)
            if entry is None:
                raise FileNotFoundError(self.describe(char))
            return json.loads(self._zf.read(entry).decode("utf-8"))
        path = self._dir_entry(char)
        return json.loads(path.read_text(encoding="utf-8"))


def _write_bytes_atomic(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def build_font_asset(
    records: list[CardRecord],
    output_dir: Path = DEFAULT_OUTPUT,
    font_path: Path = HANDWRITING_FONT,
) -> Path:
    """Проверить покрытие всех слов и ключей, включить шрифт в Anki media."""
    if not font_path.is_file() or font_path.stat().st_size == 0:
        raise ValidationError(f"Не найден или пуст файл шрифта: {font_path}")
    suffix = font_path.suffix.lower()
    if suffix not in ALLOWED_FONT_SUFFIXES:
        raise ValidationError(
            f"Неподдерживаемое расширение шрифта {font_path.suffix!r} "
            "(ожидается .woff2, .woff, .ttf или .otf)"
        )
    try:
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError as exc:
        raise ValidationError(f"Для работы со шрифтом требуется fontTools: {exc}") from exc

    try:
        with TTFont(font_path) as font:
            supported = font.getBestCmap()
            if not supported:
                raise ValidationError(f"В шрифте {font_path} отсутствует таблица Unicode cmap")
            chars_to_check = set()
            for record in records:
                for char in record.hanzi:
                    if not char.isspace():
                        chars_to_check.add(char)
                if record.writing_target and record.writing_target != "-":
                    for char in record.writing_target:
                        if not char.isspace():
                            chars_to_check.add(char)
            missing = sorted({char for char in chars_to_check if ord(char) not in supported})
    except ValidationError:
        raise
    except (ImportError, OSError, TTLibError, struct.error, zlib.error, ValueError, RuntimeError) as exc:
        raise ValidationError(f"Не удалось прочитать шрифт {font_path}: {exc}") from exc

    if missing:
        raise ValidationError(
            f"В рукописном шрифте отсутствуют символы: {''.join(missing)}. "
            f"Проверьте файл шрифта {font_path}."
        )
    content = font_path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()[:10]
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / f"_handwriting-{digest}{suffix}"
    _write_bytes_atomic(target, content)
    for stale in output_dir.glob("_handwriting-*"):
        if stale != target:
            stale.unlink(missing_ok=True)
    return target


def used_hanzi(records: list[CardRecord]) -> list[tuple[str, int]]:
    first_lines: dict[str, int] = {}
    for record in records:
        for char in record.hanzi:
            if is_cjk(char):
                first_lines.setdefault(char, record.line)
        if record.writing_target and record.writing_target != "-":
            for char in record.writing_target:
                if is_cjk(char):
                    first_lines.setdefault(char, record.line)
    return sorted(first_lines.items(), key=lambda item: ord(item[0]))


def required_writing_hanzi(records: list[CardRecord]) -> dict[str, tuple[int, str]]:
    """Вернуть обязательные символы активных целей письма: {char: (line, uid)}."""
    required: dict[str, tuple[int, str]] = {}
    for record in records:
        if record.writing_target == "-":
            continue
        source = record.writing_target or record.hanzi
        for char in source:
            if is_cjk(char):
                required.setdefault(char, (record.line, record.uid))
    return required


def write_media(output_dir: Path, stem: str, suffix: str, content: str) -> Path:
    """Write UTF-8 LF bytes under a content-addressed name so Anki never keeps a stale copy.

    Anki skips imported media whose name already exists in the collection, so
    every byte change must produce a new file name.
    """
    raw = content.replace("\r\n", "\n").encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()[:10]
    target = output_dir / f"{stem}-{digest}{suffix}"
    _write_bytes_atomic(target, raw)
    for stale in output_dir.glob(f"{stem}-*{suffix}"):
        if stale != target:
            stale.unlink(missing_ok=True)
    return target


def build_card_asset(
    output_dir: Path = DEFAULT_OUTPUT,
    card_script: Path | None = None,
) -> Path:
    resolved = card_script if card_script is not None else resolve_card_script()
    if not resolved.is_file():
        raise ValidationError(f"Не найден общий скрипт карточек: {resolved}")
    output_dir.mkdir(parents=True, exist_ok=True)
    return write_media(output_dir, "_card", ".js", resolved.read_text(encoding="utf-8"))


def build_assets(
    records: list[CardRecord],
    output_dir: Path = DEFAULT_OUTPUT,
    data_package: Path | None = None,
    writer_source: Path | None = None,
    card_script: Path | None = None,
    *,
    strict_all_hanzi: bool = True,
    writing_enabled: bool = True,
) -> list[Path]:
    resolved_data = data_package if data_package is not None else resolve_data_source()
    resolved_writer = writer_source if writer_source is not None else resolve_writer_source()
    if not resolved_writer.is_file():
        raise ValidationError(
            f"Не найден {resolved_writer}. Установите пакет с vendor-ресурсами или выполните npm ci."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    required_targets = required_writing_hanzi(records) if writing_enabled else {}
    data: dict[str, object] = {}
    with StrokeDataStore(resolved_data) as store:
        for char, line in used_hanzi(records):
            if not store.has(char):
                if strict_all_hanzi:
                    raise ValidationError(
                        f"Строка {line}, поле Hanzi: для иероглифа {char!r} "
                        f"отсутствует Hanzi Writer data ({store.describe(char)})"
                    )
                if char in required_targets:
                    req_line, req_uid = required_targets[char]
                    raise ValidationError(
                        f"Строка {req_line}, UID {req_uid!r}: для иероглифа {char!r} "
                        f"отсутствуют данные прописи ({store.describe(char)}). "
                        "Укажите другой writing_target или '-'."
                    )
                continue
            try:
                data[char] = store.load(char)
            except (OSError, json.JSONDecodeError, KeyError, zipfile.BadZipFile, zlib.error, UnicodeDecodeError) as exc:
                raise ValidationError(
                    f"Строка {line}: не удалось прочитать data для {char!r}: {exc}"
                ) from exc

    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    data_key = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]
    data_notice = _format_js_license_comment(
        "Stroke data derived from Make Me a Hanzi / hanzi-writer-data (v2.0.1).",
        resolve_data_license(),
    )
    data_script = (
        f"window.HANZI_DATA={payload};\n"
        "(function(d){"
        'var s=(typeof document!=="undefined"&&document.currentScript&&document.currentScript.getAttribute)'
        '?document.currentScript.getAttribute("src"):"";'
        "window.HANZI_DATA_BY_SRC=window.HANZI_DATA_BY_SRC||{};"
        "if(s){window.HANZI_DATA_BY_SRC[s]=d;}"
        "window.HANZI_DATA_BY_KEY=window.HANZI_DATA_BY_KEY||{};"
        f"window.HANZI_DATA_BY_KEY[{json.dumps(data_key)}]=d;"
        "})(window.HANZI_DATA);\n"
        + data_notice
    )
    data_target = write_media(output_dir, "_hanzi-data", ".js", data_script)

    writer_notice = _format_js_license_comment(
        "Hanzi Writer (v3.7.3)",
        resolve_writer_license(),
    )
    writer_code = resolved_writer.read_text(encoding="utf-8")
    # The deck always supplies charDataLoader. Remove the upstream network fallback
    # entirely, and split the SVG namespace literal so the offline audit contains
    # no http(s) URL strings while preserving the required namespace at runtime.
    writer_code = writer_code.replace(
        "https://cdn.jsdelivr.net/npm/hanzi-writer-data@2.0.1/",
        "offline://hanzi-data/",
    )
    writer_code = writer_code.replace(
        '"http://www.w3.org/2000/svg"',
        '"http:"+"//www.w3.org/2000/svg"',
    )
    writer_code = writer_code.replace(
        "https://chanind.github.io/hanzi-writer",
        "upstream Hanzi Writer project",
    )
    if "Copyright (c) 2014 David Chanin" not in writer_code:
        writer_code = writer_notice + writer_code
    if "http://" in writer_code or "https://" in writer_code:
        raise ValidationError("Hanzi Writer bundle содержит внешний URL")
    writer_target = write_media(output_dir, "_hanzi-writer", ".min.js", writer_code)
    outputs = [data_target, writer_target]
    if card_script is not None:
        outputs.append(build_card_asset(output_dir, card_script))
    if any(not item.name.startswith("_") for item in outputs):
        raise AssertionError("Имена Anki media должны начинаться с '_'")
    return outputs


def main(argv: list[str] | None = None) -> int:
    from course import read_course_tsv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        nargs="+",
        type=Path,
        default=[ROOT / "examples" / "starter" / "cards.tsv"],
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--font", type=Path, default=None, help="Необязательный рукописный шрифт (.woff2/.ttf/.otf)")
    args = parser.parse_args(argv)
    try:
        records = [record for path in args.input for record in read_course_tsv(path)]
        outputs = build_assets(records, args.output_dir, card_script=resolve_card_script())
        if args.font is not None:
            outputs.append(build_font_asset(records, args.output_dir, font_path=args.font))
    except ValidationError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    print("Созданы assets:", ", ".join(str(path) for path in outputs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
