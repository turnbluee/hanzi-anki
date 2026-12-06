"""Мост между браузерной студией (Pyodide) и Python-ядром hanzi-anki.

Позволяет без дублирования логики запускать проверку, сборку .apkg и
экспорт/импорт CLI-совместимых .zip-проектов прямо в браузере (или в тестах).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import posixpath
import re
import struct
import tempfile
import tomllib
import uuid
import zipfile
import zlib
from pathlib import Path, PurePosixPath
from typing import Any

from hanzi_anki.cli import _ensure_engine_path

_ensure_engine_path()

from build_course import build_course, check_course_path
from course import ALLOWED_COURSE_COLUMNS, REQUIRED_COURSE_COLUMNS
from validators import ValidationError

STUDIO_COLUMNS: tuple[str, ...] = (
    "uid",
    "hanzi",
    "pinyin",
    "russian",
    "kind",
    "writing_target",
    "pinyin_accepted",
    "russian_accepted",
    "context",
    "notes",
    "group",
    "audio",
)

_MAX_ZIP_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
_LINE_RE = re.compile(r"строка\s+(\d+)", re.IGNORECASE)
_ALLOWED_FONT_SUFFIXES = (".woff2", ".woff", ".ttf", ".otf")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _toml_str(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False).replace("\x7f", "\\u007f")


def _safe_filename(
    name: str,
    fallback: str,
    *,
    allowed_suffixes: tuple[str, ...] | None = None,
) -> str:
    normalized = str(name or "").replace("\\", "/")
    base = PurePosixPath(normalized).name
    raw_suffix = PurePosixPath(base).suffix.lower()
    raw_stem = base[: -len(raw_suffix)] if raw_suffix else base
    clean_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_stem).strip("._")
    fb_suffix = PurePosixPath(fallback).suffix.lower()
    fb_stem = fallback[: -len(fb_suffix)] if fb_suffix else fallback
    if allowed_suffixes is not None:
        suffix = raw_suffix if raw_suffix in allowed_suffixes else fb_suffix
    else:
        clean_suf = re.sub(r"[^a-z0-9.]+", "", raw_suffix)
        suffix = clean_suf if clean_suf.startswith(".") and len(clean_suf) > 1 else fb_suffix
    stem = clean_stem or fb_stem or "file"
    return f"{stem}{suffix}"


def _sanitize_tsv_cell(value: object, *, line: int | None = None) -> str:
    if value is None:
        return ""
    text = str(value)
    if "\x1f" in text:
        prefix = f"Строка {line}: " if line is not None else ""
        raise ValidationError(
            f"{prefix}недопустимый управляющий символ U+001F (разделитель полей Anki)"
        )
    return text.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()


def _serialize_course_toml(project: dict[str, Any], *, font_relpath: str | None = None) -> str:
    course_id = str(project.get("course_id") or uuid.uuid4()).strip().lower()
    name = str(project.get("name") or "Мой китайский").strip()
    version = str(project.get("version") or "1.0.0").strip()
    deck_root = str(project.get("deck_root") or f"{name} [{course_id[:8]}]").strip()
    if "directions" in project and isinstance(project.get("directions"), list):
        directions = list(project["directions"])
    else:
        directions = ["writing", "translation"]
    directions_toml = ", ".join(_toml_str(str(item)) for item in directions)

    layout = project.get("layout") if isinstance(project.get("layout"), dict) else {}
    group_subdecks = bool(layout.get("group_subdecks", True))
    group_packages = bool(layout.get("group_packages", False))
    raw_pkg_names = layout.get("package_names") if isinstance(layout.get("package_names"), dict) else {}

    validation = project.get("validation") if isinstance(project.get("validation"), dict) else {}
    require_audio = bool(validation.get("require_audio", False))
    error_codes = validation.get("error_codes") if isinstance(validation.get("error_codes"), list) else []
    error_codes_toml = ", ".join(_toml_str(str(code)) for code in error_codes)

    lines = [
        "schema_version = 1",
        f"course_id = {_toml_str(course_id)}",
        f"name = {_toml_str(name)}",
        f"version = {_toml_str(version)}",
        f"deck_root = {_toml_str(deck_root)}",
        'source = "cards.tsv"',
        f"directions = [{directions_toml}]",
    ]
    package_name = str(project.get("package_name") or "").strip()
    if package_name:
        lines.append(f"package_name = {_toml_str(package_name)}")

    lines.extend(
        [
            "",
            "[layout]",
            f"group_subdecks = {'true' if group_subdecks else 'false'}",
            f"group_packages = {'true' if group_packages else 'false'}",
        ]
    )
    if raw_pkg_names:
        lines.extend(["", "[layout.package_names]"])
        for grp, pkg_stem in raw_pkg_names.items():
            if isinstance(grp, str) and grp.strip() and isinstance(pkg_stem, str) and pkg_stem.strip():
                lines.append(f"{_toml_str(grp.strip())} = {_toml_str(pkg_stem.strip())}")

    lines.extend(
        [
            "",
            "[validation]",
            f"error_codes = [{error_codes_toml}]",
            f"require_audio = {'true' if require_audio else 'false'}",
        ]
    )

    if font_relpath:
        lines.extend(
            [
                "",
                "[font]",
                f"path = {_toml_str(font_relpath)}",
            ]
        )

    audio_manifest = str(project.get("audio_manifest") or "").strip()
    if audio_manifest:
        lines.extend(
            [
                "",
                "[audio]",
                f"manifest = {_toml_str(audio_manifest)}",
            ]
        )

    return "\n".join(lines) + "\n"


def _serialize_cards_tsv(rows: list[dict[str, Any]], audio_map: dict[str, str]) -> str:
    lines = ["\t".join(STUDIO_COLUMNS)]
    for idx, row in enumerate(rows, start=2):
        if not isinstance(row, dict):
            raise ValidationError(f"Строка {idx}: некорректный формат записи карточки")
        values: list[str] = []
        for col in STUDIO_COLUMNS:
            if col == "audio":
                raw_audio = _sanitize_tsv_cell(row.get("audio", ""), line=idx)
                if not raw_audio:
                    values.append("")
                elif raw_audio in audio_map:
                    values.append(audio_map[raw_audio])
                else:
                    raise ValidationError(
                        f"Строка {idx}: аудиофайл {raw_audio!r} не прикреплён к проекту"
                    )
            else:
                values.append(_sanitize_tsv_cell(row.get(col, ""), line=idx))
        lines.append("\t".join(values))
    return "\n".join(lines) + "\n"


def _subset_font_for_course(
    font_bytes: bytes,
    font_name: str,
    rows: list[dict[str, Any]],
) -> tuple[str, bytes]:
    """Подрезать шрифт строго под символы курса в лёгкий WOFF2 (если установлен fontTools)."""
    chars: set[str] = {chr(code) for code in range(32, 127)}
    for row in rows:
        if not isinstance(row, dict):
            continue
        for field in ("hanzi", "writing_target"):
            val = str(row.get(field) or "")
            if field == "writing_target" and val.strip() == "-":
                continue
            chars.update(ch for ch in val if not ch.isspace())
    try:
        from fontTools import subset as ft_subset
        from fontTools.ttLib import TTFont, TTLibError
    except ImportError:
        return font_name, font_bytes

    try:
        with TTFont(io.BytesIO(font_bytes), recalcTimestamp=False) as font:
            if not font.getBestCmap():
                return font_name, font_bytes
            options = ft_subset.Options()
            options.name_IDs = ["*"]
            options.name_languages = ["*"]
            options.name_legacy = True
            subsetter = ft_subset.Subsetter(options=options)
            subsetter.populate(text="".join(sorted(chars)))
            subsetter.subset(font)
            stem = Path(_safe_filename(font_name, "handwriting.woff2", allowed_suffixes=_ALLOWED_FONT_SUFFIXES)).stem
            out = io.BytesIO()
            try:
                font.flavor = "woff2"
                font.save(out)
                return f"{stem}.woff2", out.getvalue()
            except (ImportError, OSError, TTLibError, ValueError, RuntimeError):
                # Если brotli недоступен — сохраняем подрезанный TTF/OTF с корректным расширением.
                font.flavor = None
                out = io.BytesIO()
                font.save(out)
                suffix = ".otf" if font.sfntVersion == "OTTO" else ".ttf"
                return f"{stem}{suffix}", out.getvalue()
    except (ImportError, OSError, TTLibError, KeyError, struct.error, zlib.error, ValueError, RuntimeError):
        return font_name, font_bytes


def _materialize_project(
    course_dir: Path,
    project: dict[str, Any],
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
    *,
    subset_font: bool = False,
) -> Path:
    course_dir.mkdir(parents=True, exist_ok=True)
    audio_map: dict[str, str] = {}
    if audio_files:
        audio_dir = course_dir / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        used_names_cf: set[str] = set()
        for key, payload in audio_files.items():
            if not payload:
                continue
            safe = _safe_filename(key, "clip.mp3", allowed_suffixes=(".mp3",))
            base = safe
            counter = 2
            while safe.casefold() in used_names_cf:
                stem = Path(base).stem
                safe = f"{stem}_{counter}.mp3"
                counter += 1
            used_names_cf.add(safe.casefold())
            rel = f"audio/{safe}"
            (audio_dir / safe).write_bytes(bytes(payload))
            audio_map[key] = rel
            audio_map[rel] = rel

    rows = project.get("rows")
    if not isinstance(rows, list):
        raise ValidationError("Поле 'rows' должно быть списком карточек")

    font_relpath: str | None = None
    if font_file is not None:
        fname, raw_fbytes = font_file
        fbytes = bytes(raw_fbytes) if raw_fbytes is not None else b""
        if not fbytes:
            raise ValidationError(f"Файл шрифта {fname!r} пуст")
        if subset_font:
            fname, fbytes = _subset_font_for_course(fbytes, fname, rows)
        fonts_dir = course_dir / "fonts"
        fonts_dir.mkdir(parents=True, exist_ok=True)
        safe_font = _safe_filename(fname, "handwriting.woff2", allowed_suffixes=_ALLOWED_FONT_SUFFIXES)
        (fonts_dir / safe_font).write_bytes(fbytes)
        font_relpath = f"fonts/{safe_font}"

    (course_dir / "course.toml").write_text(
        _serialize_course_toml(project, font_relpath=font_relpath),
        encoding="utf-8",
    )
    (course_dir / "cards.tsv").write_text(
        _serialize_cards_tsv(rows, audio_map),
        encoding="utf-8",
    )
    return course_dir


def _diag_to_dict(diag: Any) -> dict[str, Any]:
    return {
        "code": diag.code,
        "message": diag.message,
        "line": diag.line,
        "uid": diag.uid,
    }


def _exception_to_error(exc: Exception) -> dict[str, Any]:
    msg = str(exc)
    line_match = _LINE_RE.search(msg)
    return {
        "code": "validation-error",
        "message": msg,
        "line": int(line_match.group(1)) if line_match else None,
        "uid": None,
    }


def _parse_project_json(project_json: str) -> dict[str, Any]:
    project = json.loads(project_json)
    if not isinstance(project, dict):
        raise ValidationError("JSON проекта должен быть объектом")
    return project


def check_project(
    project_json: str,
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
) -> str:
    """Проверить проект курса и вернуть JSON-отчёт (ошибки + предупреждения)."""
    try:
        project = _parse_project_json(project_json)
        strict = bool(project.get("strict", False))
        with tempfile.TemporaryDirectory() as tmp:
            course_dir = _materialize_project(
                Path(tmp) / "course",
                project,
                audio_files=audio_files,
                font_file=font_file,
            )
            loaded, result = check_course_path(course_dir, strict=strict)
            payload = {
                "ok": result.ok,
                "summary": {
                    "records": len(loaded.records),
                    "errors": len(result.errors),
                    "warnings": len(result.warnings),
                },
                "errors": [_diag_to_dict(d) for d in result.errors],
                "warnings": [_diag_to_dict(d) for d in result.warnings],
            }
            return json.dumps(payload, ensure_ascii=False)
    except (ValidationError, ValueError, OSError, json.JSONDecodeError, RuntimeError) as exc:
        payload = {
            "ok": False,
            "summary": {"records": 0, "errors": 1, "warnings": 0},
            "errors": [_exception_to_error(exc)],
            "warnings": [],
        }
        return json.dumps(payload, ensure_ascii=False)


def build_project(
    project_json: str,
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
) -> tuple[str, bytes]:
    """Собрать проект курса в .apkg (или .zip при group_packages = true)."""
    project = _parse_project_json(project_json)
    strict = bool(project.get("strict", False))
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        slug = Path(
            _safe_filename(str(project.get("package_name") or project.get("name") or "course"), "course.apkg")
        ).stem
        course_dir = _materialize_project(
            tmp_path / slug,
            project,
            audio_files=audio_files,
            font_file=font_file,
            subset_font=True,
        )
        out_dir = tmp_path / "dist"
        assets_dir = tmp_path / "assets"
        outputs = build_course(course_dir, out_dir, assets_dir=assets_dir, strict=strict)
        if len(outputs) == 1:
            data = outputs[0].read_bytes()
            filename = outputs[0].name
        else:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for path in sorted(outputs):
                    zf.write(path, arcname=path.name)
            data = buf.getvalue()
            filename = f"{slug}-decks.zip"
        meta = {
            "filename": filename,
            "size": len(data),
            "packages": [p.name for p in sorted(outputs)],
        }
        return json.dumps(meta, ensure_ascii=False), data


_STUDIO_META_FILENAME = ".hanzi-studio.json"


def export_project_zip(
    project_json: str,
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
) -> tuple[str, bytes]:
    """Сохранить проект (course.toml, cards.tsv, audio/, fonts/) в CLI-совместимый ZIP."""
    project = _parse_project_json(project_json)
    slug = Path(
        _safe_filename(str(project.get("package_name") or project.get("name") or "course"), "course.zip")
    ).stem
    with tempfile.TemporaryDirectory() as tmp:
        course_dir = _materialize_project(
            Path(tmp) / slug,
            project,
            audio_files=audio_files,
            font_file=font_file,
        )
        if project.get("strict"):
            (course_dir / _STUDIO_META_FILENAME).write_text(
                json.dumps({"strict": True}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        files = [item for item in sorted(course_dir.rglob("*")) if item.is_file()]
        total_uncompressed = sum(item.stat().st_size for item in files)
        if total_uncompressed > _MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ValidationError(
                "Проект превышает лимит 64 МБ в распакованном виде — "
                "уменьшите размер аудио или шрифта перед сохранением в .zip"
            )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in files:
                zf.write(item, arcname=item.relative_to(course_dir).as_posix())
        data = buf.getvalue()
        meta = {"filename": f"{slug}-project.zip", "size": len(data)}
        return json.dumps(meta, ensure_ascii=False), data


def _normalize_zip_relpath(prefix: str, raw_rel: str) -> str:
    cleaned = str(raw_rel or "").replace("\\", "/").strip()
    if not cleaned:
        return ""
    joined = f"{prefix}{cleaned}" if prefix else cleaned
    normed = posixpath.normpath(joined)
    return "" if normed == "." else normed


def import_project_zip(
    zip_bytes: bytes,
) -> tuple[str, dict[str, bytes], tuple[str, bytes] | None]:
    """Загрузить CLI-совместимый ZIP-проект обратно в состояние студии."""
    buf = io.BytesIO(bytes(zip_bytes))
    try:
        zf_ctx = zipfile.ZipFile(buf, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValidationError(f"Не удалось открыть ZIP-архив проекта: {exc}") from exc

    entries: dict[str, bytes] = {}
    total_read = 0
    with zf_ctx as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("/") or _WINDOWS_DRIVE_RE.match(raw_name):
                raise ValidationError(f"Небезопасный путь в архиве: {info.filename}")
            rel = PurePosixPath(raw_name)
            if ".." in rel.parts:
                raise ValidationError(f"Небезопасный путь в архиве: {info.filename}")
            if rel.parts and rel.parts[0] == "__MACOSX":
                continue
            chunks: list[bytes] = []
            with zf.open(info, "r") as handle:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > _MAX_ZIP_UNCOMPRESSED_BYTES:
                        raise ValidationError("Архив проекта превышает лимит 64 МБ в распакованном виде")
                    chunks.append(chunk)
            entries[rel.as_posix()] = b"".join(chunks)

    toml_candidates = sorted(
        (k for k in entries if k == "course.toml" or k.endswith("/course.toml")),
        key=lambda k: (k.count("/"), k),
    )
    if not toml_candidates:
        raise ValidationError("В архиве не найден файл course.toml")
    toml_key = toml_candidates[0]
    prefix = toml_key[: -len("course.toml")]

    try:
        raw_toml = tomllib.loads(entries[toml_key].decode("utf-8-sig"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValidationError(f"Не удалось прочитать course.toml в архиве: {exc}") from exc

    schema_version = raw_toml.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        raise ValidationError("course.toml в архиве должен иметь целочисленное schema_version = 1")
    raw_course_id = raw_toml.get("course_id")
    if not isinstance(raw_course_id, str) or not raw_course_id.strip():
        raise ValidationError("В course.toml архива отсутствует обязательный course_id")
    course_id = raw_course_id.strip()
    try:
        if str(uuid.UUID(course_id)) != course_id:
            raise ValueError("non-canonical uuid")
    except ValueError as exc:
        raise ValidationError(
            f"course_id {course_id!r} в course.toml должен быть каноническим UUID в нижнем регистре"
        ) from exc

    source_name = str(raw_toml.get("source") or "cards.tsv")
    tsv_key = _normalize_zip_relpath(prefix, source_name)
    if tsv_key not in entries:
        raise ValidationError(f"В архиве не найден словарь {source_name!r}")

    try:
        tsv_text = entries[tsv_key].decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"Словарь {source_name!r} в архиве должен быть в кодировке UTF-8: {exc}") from exc

    rows: list[dict[str, str]] = []
    try:
        reader = csv.DictReader(
            io.StringIO(tsv_text, newline=""),
            delimiter="\t",
            quoting=csv.QUOTE_NONE,
        )
        fieldnames = reader.fieldnames
        if not fieldnames:
            raise ValidationError(f"Словарь {source_name!r} в архиве имеет пустой заголовок")
        if len(set(fieldnames)) != len(fieldnames):
            raise ValidationError(f"Словарь {source_name!r} содержит повторяющиеся имена колонок")
        missing_cols = [col for col in REQUIRED_COURSE_COLUMNS if col not in fieldnames]
        if missing_cols:
            raise ValidationError(
                f"В словаре {source_name!r} отсутствуют обязательные колонки: {', '.join(missing_cols)}"
            )
        unknown_cols = [col for col in fieldnames if col not in ALLOWED_COURSE_COLUMNS]
        if unknown_cols:
            raise ValidationError(
                f"В словаре {source_name!r} обнаружены неизвестные колонки: {', '.join(unknown_cols)}"
            )
        for raw_row in reader:
            line = reader.line_num
            if None in raw_row:
                raise ValidationError(f"{source_name}, строка {line}: лишние TSV-колонки")
            if any(raw_row.get(col) is None for col in fieldnames):
                raise ValidationError(
                    f"{source_name}, строка {line}: недостаточно TSV-колонок (ожидается {len(fieldnames)})"
                )
            row = {col: (raw_row.get(col) or "").strip() for col in STUDIO_COLUMNS}
            if not any(row.values()):
                continue
            if not row["kind"]:
                row["kind"] = "word"
            rows.append(row)
    except csv.Error as exc:
        raise ValidationError(f"Не удалось разобрать словарь {source_name!r}: {exc}") from exc

    audio_files: dict[str, bytes] = {}
    for row in rows:
        rel_audio = row.get("audio", "")
        if rel_audio:
            full_key = _normalize_zip_relpath(prefix, rel_audio)
            if entries.get(full_key):
                audio_files[rel_audio] = entries[full_key]

    # Поддержка CLI-проектов с [audio] manifest: импортируем озвучки и привязываем к строкам.
    audio_cfg = raw_toml.get("audio") if isinstance(raw_toml.get("audio"), dict) else {}
    audio_manifest = str(audio_cfg.get("manifest") or "").strip()
    if audio_manifest:
        manifest_key = _normalize_zip_relpath(prefix, audio_manifest)
        if manifest_key not in entries:
            raise ValidationError(f"В архиве не найден аудиоманифест {audio_manifest!r}")
        try:
            manifest_data = json.loads(entries[manifest_key].decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"Не удалось прочитать аудиоманифест {audio_manifest!r}: {exc}") from exc
        if not isinstance(manifest_data, dict) or not isinstance(manifest_data.get("entries"), dict):
            raise ValidationError(f"Некорректная структура аудиоманифеста {audio_manifest!r}")
        manifest_dir = posixpath.dirname(manifest_key)
        manifest_prefix = f"{manifest_dir}/" if manifest_dir else ""
        manifest_entries = manifest_data["entries"]
        imported_from_manifest = 0
        for row in rows:
            if row.get("audio"):
                continue
            uid = row.get("uid", "")
            meta_entry = manifest_entries.get(uid)
            if not isinstance(meta_entry, dict):
                continue
            fname = meta_entry.get("filename")
            expected_sha = meta_entry.get("sha256")
            if not isinstance(fname, str) or not fname or "/" in fname or "\\" in fname:
                continue
            clip_key = _normalize_zip_relpath(manifest_prefix, fname)
            payload = entries.get(clip_key)
            if not payload:
                continue
            if (
                isinstance(expected_sha, str)
                and expected_sha
                and hashlib.sha256(payload).hexdigest() != expected_sha
            ):
                raise ValidationError(
                    f"Контрольная сумма аудиофайла {fname!r} для {uid!r} не совпадает с манифестом"
                )
            studio_audio_key = f"audio/{fname}"
            row["audio"] = studio_audio_key
            audio_files[studio_audio_key] = payload
            imported_from_manifest += 1
        if imported_from_manifest > 0:
            # Аудио перенесено в локальные вложения строк Studio, внешний manifest больше не нужен.
            audio_manifest = ""

    font_file: tuple[str, bytes] | None = None
    font_cfg = raw_toml.get("font")
    if isinstance(font_cfg, dict) and font_cfg.get("path"):
        rel_font = str(font_cfg["path"]).strip()
        full_font_key = _normalize_zip_relpath(prefix, rel_font)
        if not entries.get(full_font_key):
            raise ValidationError(f"В архиве не найден объявленный в course.toml шрифт {rel_font!r}")
        font_file = (PurePosixPath(rel_font.replace("\\", "/")).name, entries[full_font_key])

    studio_meta_key = _normalize_zip_relpath(prefix, _STUDIO_META_FILENAME)
    strict_flag = False
    if entries.get(studio_meta_key):
        try:
            studio_meta = json.loads(entries[studio_meta_key].decode("utf-8-sig"))
            if isinstance(studio_meta, dict):
                strict_flag = bool(studio_meta.get("strict", False))
        except (UnicodeDecodeError, json.JSONDecodeError):
            strict_flag = False

    layout_raw = raw_toml.get("layout") if isinstance(raw_toml.get("layout"), dict) else {}
    pkg_names_raw = layout_raw.get("package_names") if isinstance(layout_raw.get("package_names"), dict) else {}
    pkg_names = {
        str(k).strip(): str(v).strip()
        for k, v in pkg_names_raw.items()
        if isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
    }
    validation_raw = raw_toml.get("validation") if isinstance(raw_toml.get("validation"), dict) else {}
    raw_dirs = raw_toml.get("directions")
    directions = list(raw_dirs) if isinstance(raw_dirs, list) else ["writing", "translation"]
    raw_err_codes = validation_raw.get("error_codes")
    error_codes = list(raw_err_codes) if isinstance(raw_err_codes, list) else []

    project = {
        "course_id": course_id,
        "name": str(raw_toml.get("name") or "Мой китайский"),
        "version": str(raw_toml.get("version") or "1.0.0"),
        "deck_root": str(raw_toml.get("deck_root") or ""),
        "package_name": str(raw_toml.get("package_name") or ""),
        "directions": directions,
        "layout": {
            "group_subdecks": bool(layout_raw.get("group_subdecks", True)),
            "group_packages": bool(layout_raw.get("group_packages", False)),
            "package_names": pkg_names,
        },
        "validation": {
            "require_audio": bool(validation_raw.get("require_audio", False)),
            "error_codes": error_codes,
        },
        "audio_manifest": audio_manifest,
        "strict": strict_flag,
        "rows": rows,
        "font_name": font_file[0] if font_file else None,
    }
    return json.dumps(project, ensure_ascii=False), audio_files, font_file
