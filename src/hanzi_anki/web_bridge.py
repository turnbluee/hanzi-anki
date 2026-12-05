"""Мост между браузерной студией (Pyodide) и Python-ядром hanzi-anki.

Позволяет без дублирования логики запускать проверку, сборку .apkg и
экспорт/импорт CLI-совместимых .zip-проектов прямо в браузере (или в тестах).
"""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import tomllib
import uuid
import zipfile
from pathlib import Path
from typing import Any

from hanzi_anki.cli import _ensure_engine_path

_ensure_engine_path()

from build_course import build_course, check_course_path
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


def _toml_str(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _safe_filename(name: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._")
    return cleaned or fallback


def _sanitize_tsv_cell(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()


def _serialize_course_toml(project: dict[str, Any], *, font_relpath: str | None = None) -> str:
    course_id = str(project.get("course_id") or uuid.uuid4()).strip().lower()
    name = str(project.get("name") or "Мой китайский").strip()
    version = str(project.get("version") or "1.0.0").strip()
    deck_root = str(project.get("deck_root") or f"{name} [{course_id[:8]}]").strip()
    directions = project.get("directions")
    if not isinstance(directions, list) or not directions:
        directions = ["writing", "translation"]
    directions_toml = ", ".join(_toml_str(str(item)) for item in directions)

    layout = project.get("layout") if isinstance(project.get("layout"), dict) else {}
    group_subdecks = bool(layout.get("group_subdecks", True))
    group_packages = bool(layout.get("group_packages", False))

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

    return "\n".join(lines) + "\n"


def _serialize_cards_tsv(rows: list[dict[str, Any]], audio_map: dict[str, str]) -> str:
    lines = ["\t".join(STUDIO_COLUMNS)]
    for row in rows:
        values: list[str] = []
        for col in STUDIO_COLUMNS:
            if col == "audio":
                raw_audio = _sanitize_tsv_cell(row.get("audio", ""))
                values.append(audio_map.get(raw_audio, raw_audio))
            else:
                values.append(_sanitize_tsv_cell(row.get(col, "")))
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
        for field in ("hanzi", "writing_target"):
            val = str(row.get(field) or "")
            if field == "writing_target" and val.strip() == "-":
                continue
            chars.update(ch for ch in val if not ch.isspace())
    try:
        from fontTools import subset as ft_subset
        from fontTools.ttLib import TTFont

        with TTFont(io.BytesIO(font_bytes), recalcTimestamp=False) as font:
            options = ft_subset.Options()
            options.name_IDs = ["*"]
            options.name_languages = ["*"]
            options.name_legacy = True
            subsetter = ft_subset.Subsetter(options=options)
            subsetter.populate(text="".join(sorted(chars)))
            subsetter.subset(font)
            out = io.BytesIO()
            try:
                font.flavor = "woff2"
                font.save(out)
                stem = Path(font_name).stem or "handwriting"
                return f"{stem}.woff2", out.getvalue()
            except Exception:
                # Если brotli недоступен — сохраняем подрезанный TTF/OTF.
                font.flavor = None
                out = io.BytesIO()
                font.save(out)
                suffix = Path(font_name).suffix.lower()
                if suffix not in (".ttf", ".otf"):
                    suffix = ".ttf"
                stem = Path(font_name).stem or "handwriting"
                return f"{stem}{suffix}", out.getvalue()
    except Exception:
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
        used_names: set[str] = set()
        for key, payload in audio_files.items():
            if not payload:
                continue
            safe = _safe_filename(key, "clip.mp3")
            if not safe.lower().endswith(".mp3"):
                safe += ".mp3"
            base = safe
            counter = 2
            while safe in used_names:
                stem = Path(base).stem
                safe = f"{stem}_{counter}.mp3"
                counter += 1
            used_names.add(safe)
            rel = f"audio/{safe}"
            (audio_dir / safe).write_bytes(bytes(payload))
            audio_map[key] = rel
            audio_map[rel] = rel

    rows = project.get("rows")
    if not isinstance(rows, list):
        raise ValidationError("Поле 'rows' должно быть списком карточек")

    font_relpath: str | None = None
    if font_file is not None and font_file[1]:
        fname, fbytes = font_file
        if subset_font:
            fname, fbytes = _subset_font_for_course(bytes(fbytes), fname, rows)
        fonts_dir = course_dir / "fonts"
        fonts_dir.mkdir(parents=True, exist_ok=True)
        safe_font = _safe_filename(fname, "handwriting.woff2")
        if Path(safe_font).suffix.lower() not in (".woff2", ".woff", ".ttf", ".otf"):
            safe_font += ".woff2"
        (fonts_dir / safe_font).write_bytes(bytes(fbytes))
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


def check_project(
    project_json: str,
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
) -> str:
    """Проверить проект курса и вернуть JSON-отчёт (ошибки + предупреждения)."""
    try:
        project = json.loads(project_json)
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
    except (ValidationError, ValueError, OSError, json.JSONDecodeError) as exc:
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
    project = json.loads(project_json)
    strict = bool(project.get("strict", False))
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        slug = _safe_filename(str(project.get("package_name") or project.get("name") or "course"), "course")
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


def export_project_zip(
    project_json: str,
    audio_files: dict[str, bytes] | None = None,
    font_file: tuple[str, bytes] | None = None,
) -> tuple[str, bytes]:
    """Сохранить проект (course.toml, cards.tsv, audio/, fonts/) в CLI-совместимый ZIP."""
    project = json.loads(project_json)
    slug = _safe_filename(str(project.get("package_name") or project.get("name") or "course"), "course")
    with tempfile.TemporaryDirectory() as tmp:
        course_dir = _materialize_project(
            Path(tmp) / slug,
            project,
            audio_files=audio_files,
            font_file=font_file,
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for item in sorted(course_dir.rglob("*")):
                if item.is_file():
                    zf.write(item, arcname=item.relative_to(course_dir).as_posix())
        data = buf.getvalue()
        meta = {"filename": f"{slug}-project.zip", "size": len(data)}
        return json.dumps(meta, ensure_ascii=False), data


def import_project_zip(
    zip_bytes: bytes,
) -> tuple[str, dict[str, bytes], tuple[str, bytes] | None]:
    """Загрузить CLI-совместимый ZIP-проект обратно в состояние студии."""
    buf = io.BytesIO(bytes(zip_bytes))
    with zipfile.ZipFile(buf, "r") as zf:
        infos = zf.infolist()
        total = sum(info.file_size for info in infos)
        if total > _MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ValidationError("Архив проекта превышает лимит 64 МБ в распакованном виде")

        entries: dict[str, bytes] = {}
        for info in infos:
            if info.is_dir():
                continue
            rel = Path(info.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValidationError(f"Небезопасный путь в архиве: {info.filename}")
            entries[rel.as_posix()] = zf.read(info)

    toml_key = next((k for k in entries if k == "course.toml" or k.endswith("/course.toml")), None)
    if toml_key is None:
        raise ValidationError("В архиве не найден файл course.toml")
    prefix = toml_key[: -len("course.toml")]

    raw_toml = tomllib.loads(entries[toml_key].decode("utf-8-sig"))
    source_name = str(raw_toml.get("source") or "cards.tsv")
    tsv_key = prefix + source_name
    if tsv_key not in entries:
        raise ValidationError(f"В архиве не найден словарь {source_name!r}")

    reader = csv.DictReader(
        io.StringIO(entries[tsv_key].decode("utf-8-sig")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    )
    rows: list[dict[str, str]] = []
    for raw_row in reader:
        row = {col: (raw_row.get(col) or "").strip() for col in STUDIO_COLUMNS}
        if not row["kind"]:
            row["kind"] = "word"
        rows.append(row)

    audio_files: dict[str, bytes] = {}
    for row in rows:
        rel_audio = row.get("audio", "")
        if rel_audio:
            full_key = prefix + rel_audio.lstrip("./")
            if full_key in entries:
                audio_files[rel_audio] = entries[full_key]

    font_file: tuple[str, bytes] | None = None
    font_cfg = raw_toml.get("font")
    if isinstance(font_cfg, dict) and font_cfg.get("path"):
        rel_font = str(font_cfg["path"]).lstrip("./")
        full_font_key = prefix + rel_font
        if full_font_key in entries:
            font_file = (Path(rel_font).name, entries[full_font_key])

    layout_raw = raw_toml.get("layout") if isinstance(raw_toml.get("layout"), dict) else {}
    validation_raw = raw_toml.get("validation") if isinstance(raw_toml.get("validation"), dict) else {}
    project = {
        "course_id": str(raw_toml.get("course_id") or uuid.uuid4()),
        "name": str(raw_toml.get("name") or "Мой китайский"),
        "version": str(raw_toml.get("version") or "1.0.0"),
        "deck_root": str(raw_toml.get("deck_root") or ""),
        "package_name": str(raw_toml.get("package_name") or ""),
        "directions": list(raw_toml.get("directions") or ["writing", "translation"]),
        "layout": {
            "group_subdecks": bool(layout_raw.get("group_subdecks", True)),
            "group_packages": bool(layout_raw.get("group_packages", False)),
        },
        "validation": {
            "require_audio": bool(validation_raw.get("require_audio", False)),
            "error_codes": list(validation_raw.get("error_codes") or []),
        },
        "strict": False,
        "rows": rows,
        "font_name": font_file[0] if font_file else None,
    }
    return json.dumps(project, ensure_ascii=False), audio_files, font_file
