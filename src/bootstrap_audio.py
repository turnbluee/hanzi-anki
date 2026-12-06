"""Extract existing MP3 recordings from a built .apkg into private/audio/.

Позволяет после `git clone` восстановить локальный кэш аудио и `manifest.json`
из готового `.apkg` без API-ключей и без потери живых озвучек Forvo / MDBG / Mandarin Mania.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import urllib.parse
import zipfile
from pathlib import Path

from audio import AUDIO_DIR, ROOT
from azure_speech import AZURE_OUTPUT_FORMAT, AZURE_VOICE
from course import read_course_tsv
from pinyin import canonical_pinyin_key
from validators import ValidationError

AUDIO_SRC_RE = re.compile(r'<audio[^>]+src="([^"]+)"')
DEFAULT_PACKAGE = ROOT / "dist" / "course.apkg"
_MAX_ENTRY_BYTES = 128 * 1024 * 1024


def _read_zip_bounded(zf: zipfile.ZipFile, name: str, max_bytes: int = _MAX_ENTRY_BYTES) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError as exc:
        raise ValidationError(f"В пакете отсутствует ожидаемый файл {name!r}") from exc
    chunks: list[bytes] = []
    total = 0
    with zf.open(info, "r") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValidationError(f"Файл {name!r} в пакете превышает лимит {max_bytes // (1024 * 1024)} МБ")
            chunks.append(chunk)
    return b"".join(chunks)


def _write_text_atomic(path: Path, text: str) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _infer_metadata(filename: str, package_name: str) -> dict[str, str]:
    if filename.startswith("_forvo-"):
        return {
            "provider": "forvo",
            "match": "exact-word-human",
            "source_label": f"Forvo Mandarin (extracted from {package_name})",
        }
    if filename.startswith("_mdbg-"):
        return {
            "match": "single-syllable",
            "source_label": f"MDBG pinyin audio (extracted from {package_name})",
        }
    if filename.startswith("_mm-"):
        return {
            "match": "exact",
            "source_label": f"Mandarin Mania audio (extracted from {package_name})",
        }
    if filename.startswith("_azure-"):
        return {
            "provider": "azure-speech",
            "voice": AZURE_VOICE,
            "output_format": AZURE_OUTPUT_FORMAT,
            "match": "exact-pinyin-ssml",
            "source_label": f"Microsoft Azure Speech (extracted from {package_name})",
        }
    if filename.startswith("_tts-"):
        return {
            "provider": "edge-tts",
            "match": "tts",
            "source_label": f"Microsoft Edge TTS (extracted from {package_name})",
        }
    return {
        "match": "extracted",
        "source_label": f"Extracted from {package_name}",
    }


def _model_field_maps(conn: sqlite3.Connection) -> dict[int, dict[str, int]]:
    row = conn.execute("SELECT models FROM col").fetchone()
    if not row or not row[0]:
        return {}
    models = json.loads(row[0])
    result: dict[int, dict[str, int]] = {}
    for mid_str, model in models.items():
        fields = model.get("flds") or []
        result[int(mid_str)] = {field["name"]: idx for idx, field in enumerate(fields)}
    return result


def _extract_note_audio_record(
    parts: list[str],
    field_map: dict[str, int] | None,
) -> tuple[str, str, str, str] | None:
    """Извлечь (uid, hanzi, pinyin, audio_filename) из заметки .apkg."""
    if field_map:
        uid_idx = field_map.get("UID")
        hanzi_idx = field_map.get("Hanzi")
        pinyin_idx = field_map.get("Pinyin")
        if uid_idx is None or hanzi_idx is None or pinyin_idx is None:
            return None
        audio_indices = [
            idx for name in ("Audio", "Notes") if (idx := field_map.get(name)) is not None
        ]
    else:
        if len(parts) < 6:
            return None
        uid_idx, hanzi_idx, pinyin_idx = 0, 1, 2
        audio_indices = [5]

    if max(uid_idx, hanzi_idx, pinyin_idx) >= len(parts):
        return None
    uid = html.unescape(parts[uid_idx]).strip()
    hanzi = html.unescape(parts[hanzi_idx]).strip()
    pinyin = html.unescape(parts[pinyin_idx]).strip()
    filename = ""
    for idx in audio_indices:
        if idx < len(parts):
            match = AUDIO_SRC_RE.search(parts[idx])
            if match:
                filename = urllib.parse.unquote(html.unescape(match.group(1)))
                break
    if not uid or not filename:
        return None
    return uid, hanzi, pinyin, filename


def bootstrap_audio(
    package_path: Path = DEFAULT_PACKAGE,
    cards_path: Path = ROOT / "examples" / "starter" / "cards.tsv",
    output_dir: Path = AUDIO_DIR,
    *,
    force: bool = False,
) -> dict[str, object]:
    if not package_path.is_file():
        raise ValidationError(f"Пакет для извлечения аудио не найден: {package_path}")
    manifest_path = output_dir / "manifest.json"
    if manifest_path.is_file() and not force:
        raise ValidationError(
            f"Манифест уже существует: {manifest_path}. "
            "Используйте --force, если хотите перезаписать его из .apkg."
        )

    records_by_uid = {
        record.uid: record
        for record in read_course_tsv(cards_path, directions=("translation",))
        if record.kind == "word"
    }
    package_notes: dict[str, tuple[str, str, str]] = {}
    output_dir.mkdir(parents=True, exist_ok=True)
    entries: dict[str, dict[str, str]] = {}
    mismatched: list[dict[str, str]] = []

    try:
        zf_ctx = zipfile.ZipFile(package_path)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValidationError(f"Не удалось открыть .apkg {package_path}: {exc}") from exc

    with zf_ctx as zf:
        names = set(zf.namelist())
        if "collection.anki21b" in names and "collection.anki21" not in names and "collection.anki2" not in names:
            raise ValidationError(
                f"Пакет {package_path.name} использует сжатый формат Anki 23.10+ (collection.anki21b); "
                "экспортируйте колоду в совместимом формате или используйте пакет, собранный hanzi-anki."
            )
        db_member = "collection.anki21" if "collection.anki21" in names else "collection.anki2"
        if db_member not in names or "media" not in names:
            raise ValidationError(
                f"Пакет {package_path.name} не содержит ожидаемых файлов collection.anki2 и media"
            )
        raw_media = _read_zip_bounded(zf, "media")
        try:
            media_index = json.loads(raw_media.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(
                f"Не удалось прочитать индекс media в {package_path.name} "
                "(возможно, пакет экспортирован в бинарном protobuf-формате Anki 23.10+): "
                f"{exc}"
            ) from exc
        if not isinstance(media_index, dict):
            raise ValidationError(f"Индекс media в {package_path.name} должен быть JSON-объектом")
        name_to_zip_key = {
            name: key
            for key, name in media_index.items()
            if isinstance(key, str) and isinstance(name, str)
        }
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "collection.anki2"
            db_path.write_bytes(_read_zip_bounded(zf, db_member))
            try:
                with contextlib.closing(sqlite3.connect(db_path)) as conn:
                    field_maps = _model_field_maps(conn)
                    for mid, flds in conn.execute("SELECT mid, flds FROM notes"):
                        parts = flds.split("\x1f")
                        extracted = _extract_note_audio_record(parts, field_maps.get(mid))
                        if extracted is None:
                            continue
                        uid, pkg_hanzi, pkg_pinyin, filename = extracted
                        if uid in records_by_uid:
                            package_notes[uid] = (pkg_hanzi, pkg_pinyin, filename)
            except (sqlite3.DatabaseError, json.JSONDecodeError, ValueError) as exc:
                raise ValidationError(
                    f"Не удалось прочитать базу SQLite в {package_path.name}: {exc}"
                ) from exc

        for uid, record in records_by_uid.items():
            pkg_info = package_notes.get(uid)
            if pkg_info is None:
                continue
            pkg_hanzi, pkg_pinyin, filename = pkg_info
            if (
                pkg_hanzi != record.hanzi
                or canonical_pinyin_key(pkg_pinyin) != canonical_pinyin_key(record.pinyin)
            ):
                mismatched.append(
                    {
                        "uid": uid,
                        "package_hanzi": pkg_hanzi,
                        "package_pinyin": pkg_pinyin,
                        "tsv_hanzi": record.hanzi,
                        "tsv_pinyin": record.pinyin,
                    }
                )
                continue
            if not filename or not filename.startswith("_") or "/" in filename or "\\" in filename:
                continue
            zip_key = name_to_zip_key.get(filename)
            if zip_key is None or zip_key not in names:
                continue
            payload = _read_zip_bounded(zf, zip_key)
            if not payload:
                continue
            digest = hashlib.sha256(payload).hexdigest()
            target = output_dir / filename
            if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                target.write_bytes(payload)
            entries[uid] = {
                "filename": filename,
                "sha256": digest,
                "hanzi": pkg_hanzi,
                "pinyin": pkg_pinyin,
                **_infer_metadata(filename, package_path.name),
            }

    manifest: dict[str, object] = {
        "sources": [f"Extracted from {package_path.name}"],
        "source_urls": [],
        "entries": entries,
        "missing": [uid for uid in records_by_uid if uid not in entries],
        "mismatched": mismatched,
    }
    _write_text_atomic(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, default=DEFAULT_PACKAGE)
    parser.add_argument("--input", type=Path, default=ROOT / "examples" / "starter" / "cards.tsv")
    parser.add_argument("--output-dir", type=Path, default=AUDIO_DIR)
    parser.add_argument("--force", action="store_true", help="Перезаписать существующий manifest.json")
    args = parser.parse_args(argv)
    try:
        manifest = bootstrap_audio(args.package, args.input, args.output_dir, force=args.force)
    except (
        ValidationError,
        OSError,
        zipfile.BadZipFile,
        json.JSONDecodeError,
        UnicodeDecodeError,
        sqlite3.DatabaseError,
        KeyError,
    ) as exc:
        print(f"Ошибка извлечения аудио: {exc}", file=sys.stderr)
        return 1
    print(f"Извлечено аудиозаписей: {len(manifest['entries'])} -> {args.output_dir}")
    if manifest["mismatched"]:
        print(f"Пропущено из-за изменения hanzi/pinyin: {len(manifest['mismatched'])}")
    if manifest["missing"]:
        print(f"Не найдено актуальных записей в пакете: {len(manifest['missing'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
