"""Конфигурация курса (course.toml), чтение универсального TSV и проверки качества."""

from __future__ import annotations

import csv
import hashlib
import re
import struct
import tomllib
import unicodedata
import uuid
import zlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import genanki

from audio import load_audio_files, validate_audio_coverage
from build_assets import (
    DATA_PACKAGE,
    StrokeDataStore,
    required_writing_hanzi,
)
from pinyin import canonical_pinyin_key, validate_stored_pinyin
from validators import (
    CardRecord,
    ValidationError,
    extract_cjk,
    is_cjk,
    normalize_russian,
)

SUPPORTED_DIRECTIONS = frozenset({"writing", "translation"})
SUPPORTED_KINDS = frozenset({"word", "radical"})
REQUIRED_COURSE_COLUMNS = ("uid", "hanzi", "pinyin", "russian")
OPTIONAL_COURSE_COLUMNS = (
    "kind",
    "writing_target",
    "pinyin_accepted",
    "russian_accepted",
    "context",
    "notes",
    "group",
    "audio",
)
ALLOWED_COURSE_COLUMNS = frozenset(REQUIRED_COURSE_COLUMNS + OPTIONAL_COURSE_COLUMNS)
KNOWN_WARNING_CODES = frozenset({
    "ambiguous-prompt",
    "ambiguous-hanzi",
    "duplicate-accepted",
    "context-reveals-hanzi",
    "group-case-collision",
})
ALLOWED_FONT_SUFFIXES = frozenset({".woff2", ".woff", ".ttf", ".otf"})
ALLOWED_AUDIO_SUFFIXES = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".opus", ".flac"})
_WINDOWS_RESERVED_STEMS = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})
SAFE_PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_TOP_LEVEL_KEYS = frozenset({
    "schema_version",
    "course_id",
    "name",
    "version",
    "deck_root",
    "source",
    "directions",
    "package_name",
    "layout",
    "validation",
    "font",
    "audio",
})
_LAYOUT_KEYS = frozenset({"group_subdecks", "group_packages", "package_names"})
_VALIDATION_KEYS = frozenset({"error_codes", "require_audio"})
_FONT_KEYS = frozenset({"path"})
_AUDIO_KEYS = frozenset({"manifest"})


@dataclass(frozen=True)
class LayoutConfig:
    group_subdecks: bool = True
    group_packages: bool = False
    package_names: tuple[tuple[str, str], ...] = ()

    @property
    def package_names_map(self) -> dict[str, str]:
        return dict(self.package_names)


@dataclass(frozen=True)
class ValidationConfig:
    error_codes: tuple[str, ...] = ()
    require_audio: bool = False


@dataclass(frozen=True)
class CourseConfig:
    root: Path
    schema_version: int
    course_id: str
    name: str
    version: str
    deck_root: str
    source: Path
    directions: tuple[str, ...] = ("writing", "translation")
    package_name: str = ""
    layout: LayoutConfig = LayoutConfig()
    validation: ValidationConfig = ValidationConfig()
    font_path: Path | None = None
    audio_manifest: Path | None = None

    @property
    def effective_package_stem(self) -> str:
        if self.package_name:
            return self.package_name
        slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", self.root.name).strip("-._")
        return slug or f"course-{self.course_id[:8]}"


@dataclass(frozen=True)
class Diagnostic:
    code: str
    message: str
    source: Path | None = None
    line: int | None = None
    uid: str = ""


@dataclass(frozen=True)
class CheckResult:
    errors: tuple[Diagnostic, ...]
    warnings: tuple[Diagnostic, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True)
class LoadedCourse:
    config: CourseConfig
    records: tuple[CardRecord, ...]
    word_records: tuple[CardRecord, ...]
    radical_records: tuple[CardRecord, ...]


def stable_int_id(course_id: str, *parts: str) -> int:
    """Детерминированный положительный 31-битный ID для моделей и колод Anki."""
    digest = hashlib.sha256("::".join((course_id, *parts)).encode("utf-8")).digest()
    return 1_000_000_000 + (int.from_bytes(digest[:8], "big") % 1_000_000_000)


def course_model_id(config: CourseConfig) -> int:
    return stable_int_id(config.course_id, "model")


def course_model_name(config: CourseConfig) -> str:
    return f"{config.name} [{config.course_id[:8]}]"


def course_guid(config: CourseConfig, uid: str) -> str:
    return genanki.guid_for(config.course_id, uid)


def course_deck_id(config: CourseConfig, direction: str, group: str = "") -> int:
    return stable_int_id(config.course_id, "deck", direction, group)


def _check_keys(section: str, mapping: dict[str, object], allowed: frozenset[str], path: Path) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ValidationError(
            f"{path}: неизвестные ключи в секции {section}: {', '.join(unknown)}"
        )


def _require_str(mapping: dict[str, object], key: str, path: Path) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{path}: поле {key!r} должно быть непустой строкой")
    return value.strip()


def _resolve_path(base: Path, raw: str) -> Path:
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else (base / candidate).resolve()


def _validate_course_id(course_id: str, config_path: Path) -> None:
    try:
        parsed = uuid.UUID(course_id)
    except ValueError as exc:
        raise ValidationError(
            f"{config_path}: course_id {course_id!r} должен быть каноническим UUID в нижнем регистре"
        ) from exc
    if str(parsed) != course_id:
        raise ValidationError(
            f"{config_path}: course_id {course_id!r} должен быть каноническим UUID в нижнем регистре ({str(parsed)!r})"
        )


def _has_invalid_deck_hierarchy(value: str) -> bool:
    """Проверить имя колоды/группы на пустые уровни, ':::' и пробелы вокруг '::'."""
    parts = value.split("::")
    return any(
        not part.strip()
        or part != part.strip()
        or part.startswith(":")
        or part.endswith(":")
        for part in parts
    )


def _validate_package_name(package_name: str, config_path: Path, field_label: str = "package_name") -> None:
    if not package_name:
        return
    base_device = package_name.split(".", 1)[0].upper()
    if (
        "/" in package_name
        or "\\" in package_name
        or ".." in package_name
        or not SAFE_PACKAGE_NAME_RE.fullmatch(package_name)
        or base_device in _WINDOWS_RESERVED_STEMS
    ):
        raise ValidationError(
            f"{config_path}: {field_label} {package_name!r} должен быть безопасным именем файла "
            "(латиница, цифры, '.', '_', '-', без путей и зарезервированных имён Windows)"
        )


def load_course_config(path: str | Path) -> CourseConfig:
    """Прочитать и проверить course.toml (принимает путь к папке курса или к файлу)."""
    target = Path(path)
    config_path = target / "course.toml" if target.is_dir() else target
    if not config_path.is_file():
        raise ValidationError(f"Не найден файл конфигурации курса: {config_path}")
    try:
        raw = tomllib.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValidationError(f"Не удалось прочитать {config_path}: {exc}") from exc

    _check_keys("корне", raw, _TOP_LEVEL_KEYS, config_path)
    schema_version = raw.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        raise ValidationError(f"{config_path}: поддерживается только целочисленное schema_version = 1")

    course_id = _require_str(raw, "course_id", config_path)
    _validate_course_id(course_id, config_path)
    name = _require_str(raw, "name", config_path)
    version = _require_str(raw, "version", config_path)
    deck_root = _require_str(raw, "deck_root", config_path)
    if _has_invalid_deck_hierarchy(deck_root):
        raise ValidationError(
            f"{config_path}: deck_root {deck_root!r} не должен начинаться/заканчиваться на ':', "
            "содержать пустые уровни '::'/':::' или пробелы вокруг '::'"
        )
    source_raw = _require_str(raw, "source", config_path)

    root = config_path.parent.resolve()
    source = _resolve_path(root, source_raw)

    raw_directions = raw.get("directions", ["writing", "translation"])
    if (
        not isinstance(raw_directions, list)
        or not raw_directions
        or not all(isinstance(item, str) for item in raw_directions)
    ):
        raise ValidationError(f"{config_path}: directions должен быть непустым списком строк")
    directions = tuple(raw_directions)
    if len(set(directions)) != len(directions) or not set(directions).issubset(SUPPORTED_DIRECTIONS):
        raise ValidationError(
            f"{config_path}: directions может содержать только уникальные значения 'writing' и 'translation'"
        )

    package_name_raw = raw.get("package_name", "")
    if not isinstance(package_name_raw, str):
        raise ValidationError(f"{config_path}: package_name должен быть строкой")
    package_name = package_name_raw.strip()
    _validate_package_name(package_name, config_path)

    layout_raw = raw.get("layout", {})
    if not isinstance(layout_raw, dict):
        raise ValidationError(f"{config_path}: секция [layout] должна быть таблицей")
    _check_keys("[layout]", layout_raw, _LAYOUT_KEYS, config_path)
    group_subdecks = layout_raw.get("group_subdecks", True)
    group_packages = layout_raw.get("group_packages", False)
    if not isinstance(group_subdecks, bool) or not isinstance(group_packages, bool):
        raise ValidationError(f"{config_path}: поля [layout] должны быть булевыми")

    raw_pkg_names = layout_raw.get("package_names", {})
    if not isinstance(raw_pkg_names, dict):
        raise ValidationError(f"{config_path}: [layout.package_names] должен быть таблицей")
    pkg_names_pairs: list[tuple[str, str]] = []
    seen_stems: set[str] = set()
    seen_groups: set[str] = set()
    for group_key, stem_val in raw_pkg_names.items():
        if not isinstance(group_key, str) or not group_key.strip():
            raise ValidationError(f"{config_path}: ключ в [layout.package_names] должен быть непустой строкой")
        cleaned_group = group_key.strip()
        if cleaned_group in seen_groups:
            raise ValidationError(
                f"{config_path}: повторяющаяся группа {cleaned_group!r} в [layout.package_names]"
            )
        seen_groups.add(cleaned_group)
        if not isinstance(stem_val, str) or not stem_val.strip():
            raise ValidationError(
                f"{config_path}: значение для {group_key!r} в [layout.package_names] должно быть непустой строкой"
            )
        cleaned_stem = stem_val.strip()
        _validate_package_name(cleaned_stem, config_path, f"layout.package_names[{group_key!r}]")
        if cleaned_stem.casefold() in seen_stems:
            raise ValidationError(
                f"{config_path}: повторяющееся имя пакета {cleaned_stem!r} в [layout.package_names]"
            )
        seen_stems.add(cleaned_stem.casefold())
        pkg_names_pairs.append((cleaned_group, cleaned_stem))

    layout = LayoutConfig(
        group_subdecks=group_subdecks,
        group_packages=group_packages,
        package_names=tuple(pkg_names_pairs),
    )

    val_raw = raw.get("validation", {})
    if not isinstance(val_raw, dict):
        raise ValidationError(f"{config_path}: секция [validation] должна быть таблицей")
    _check_keys("[validation]", val_raw, _VALIDATION_KEYS, config_path)
    error_codes_raw = val_raw.get("error_codes", [])
    if not isinstance(error_codes_raw, list) or not all(isinstance(c, str) for c in error_codes_raw):
        raise ValidationError(f"{config_path}: validation.error_codes должен быть списком строк")
    unknown_codes = sorted(set(error_codes_raw) - KNOWN_WARNING_CODES)
    if unknown_codes:
        raise ValidationError(
            f"{config_path}: неизвестные коды в validation.error_codes: {', '.join(unknown_codes)}"
        )
    require_audio = val_raw.get("require_audio", False)
    if not isinstance(require_audio, bool):
        raise ValidationError(f"{config_path}: validation.require_audio должен быть булевым")
    validation = ValidationConfig(
        error_codes=tuple(error_codes_raw),
        require_audio=require_audio,
    )

    font_path: Path | None = None
    if "font" in raw:
        font_raw = raw["font"]
        if not isinstance(font_raw, dict):
            raise ValidationError(f"{config_path}: секция [font] должна быть таблицей")
        _check_keys("[font]", font_raw, _FONT_KEYS, config_path)
        font_path = _resolve_path(root, _require_str(font_raw, "path", config_path))

    audio_manifest: Path | None = None
    if "audio" in raw:
        audio_raw = raw["audio"]
        if not isinstance(audio_raw, dict):
            raise ValidationError(f"{config_path}: секция [audio] должна быть таблицей")
        _check_keys("[audio]", audio_raw, _AUDIO_KEYS, config_path)
        audio_manifest = _resolve_path(root, _require_str(audio_raw, "manifest", config_path))

    return CourseConfig(
        root=root,
        schema_version=schema_version,
        course_id=course_id,
        name=name,
        version=version,
        deck_root=deck_root,
        source=source,
        directions=directions,
        package_name=package_name,
        layout=layout,
        validation=validation,
        font_path=font_path,
        audio_manifest=audio_manifest,
    )


def effective_writing_target(record: CardRecord) -> str:
    """Вернуть строку китайских знаков для задания письма (или '' если письмо пропущено)."""
    if record.writing_target == "-":
        return ""
    if record.writing_target:
        return record.writing_target
    return extract_cjk(record.hanzi)


def effective_russian_accepted(record: CardRecord) -> str:
    """Основной перевод всегда принимается автоматически вместе с дополнительными вариантами.

    Если сам основной перевод содержит литерал '|', не дублируем его в поле вариантов,
    разделяемых '|', чтобы клиент не дробил его на отдельные подстроки (основное поле
    Russian проверяется в card.js отдельно без разбиения по '|').
    """
    options: list[str] = []
    seen: set[str] = set()
    raw_items: list[str] = []
    if "|" not in record.russian:
        raw_items.append(record.russian)
    if record.russian_accepted:
        raw_items.extend(record.russian_accepted.split("|"))
    for item in raw_items:
        cleaned = item.strip()
        key = normalize_russian(cleaned)
        if cleaned and key not in seen:
            seen.add(key)
            options.append(cleaned)
    return "|".join(options)


def effective_pinyin_accepted(record: CardRecord) -> str:
    """Дополнительные допустимые чтения (основной pinyin хранится в поле Pinyin)."""
    if not record.pinyin_accepted:
        return ""
    primary_key = canonical_pinyin_key(record.pinyin)
    options: list[str] = []
    seen = {primary_key}
    for item in record.pinyin_accepted.split("|"):
        cleaned = item.strip()
        key = canonical_pinyin_key(cleaned)
        if cleaned and key not in seen:
            seen.add(key)
            options.append(cleaned)
    return "|".join(options)


def read_course_tsv(
    path: str | Path,
    *,
    directions: tuple[str, ...] = ("writing", "translation"),
) -> list[CardRecord]:
    """Прочитать универсальный cards.tsv курса."""
    source = Path(path)
    try:
        handle = source.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ValidationError(f"Не удалось открыть TSV {source}: {exc}") from exc

    writing_enabled = "writing" in directions
    translation_enabled = "translation" in directions

    with handle:
        reader = csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        try:
            fieldnames = reader.fieldnames
        except (OSError, UnicodeDecodeError) as exc:
            raise ValidationError(f"Не удалось прочитать TSV {source} как UTF-8: {exc}") from exc
        if not fieldnames:
            raise ValidationError(f"{source}, строка 1: пустой заголовок TSV")
        if len(set(fieldnames)) != len(fieldnames):
            raise ValidationError(f"{source}, строка 1: повторяющиеся имена колонок")
        missing_cols = [col for col in REQUIRED_COURSE_COLUMNS if col not in fieldnames]
        if missing_cols:
            raise ValidationError(
                f"{source}, строка 1: отсутствуют обязательные колонки: {', '.join(missing_cols)}"
            )
        unknown_cols = [col for col in fieldnames if col not in ALLOWED_COURSE_COLUMNS]
        if unknown_cols:
            raise ValidationError(
                f"{source}, строка 1: неизвестные колонки: {', '.join(unknown_cols)}"
            )

        records: list[CardRecord] = []
        seen: dict[str, int] = {}
        seen_nfc: dict[str, tuple[str, int]] = {}
        try:
            for row in reader:
                line = reader.line_num
                if None in row:
                    raise ValidationError(f"{source}, строка {line}: лишние TSV-колонки")
                if any(row.get(col) is None for col in fieldnames):
                    raise ValidationError(
                        f"{source}, строка {line}: недостаточно TSV-колонок (ожидается {len(fieldnames)})"
                    )
                if any("\x1f" in (row.get(col) or "") for col in fieldnames):
                    raise ValidationError(
                        f"{source}, строка {line}: недопустимый управляющий символ U+001F (разделитель полей Anki)"
                    )
                uid = row["uid"].strip()
                uid_nfc = unicodedata.normalize("NFC", uid)
                hanzi = row["hanzi"].strip()
                pinyin = row["pinyin"].strip()
                russian = row["russian"].strip()
                kind = (row.get("kind") or "").strip() or "word"
                raw_writing_target = (row.get("writing_target") or "").strip()
                pinyin_accepted = (row.get("pinyin_accepted") or "").strip()
                russian_accepted = (row.get("russian_accepted") or "").strip()
                context = (row.get("context") or "").strip()
                notes = (row.get("notes") or "").strip()
                group = (row.get("group") or "").strip()
                audio = (row.get("audio") or "").strip()

                errors: list[str] = []
                if not uid:
                    errors.append("UID пуст")
                elif uid in seen:
                    errors.append(f"UID {uid!r} дублируется (первая запись: строка {seen[uid]})")
                elif uid_nfc in seen_nfc:
                    prev_uid, prev_line = seen_nfc[uid_nfc]
                    errors.append(
                        f"UID {uid!r} конфликтует по Unicode NFC с {prev_uid!r} (строка {prev_line})"
                    )
                if not hanzi:
                    errors.append("Hanzi пуст")
                if not russian:
                    errors.append("Russian пуст")
                if kind not in SUPPORTED_KINDS:
                    errors.append(f"недопустимый kind {kind!r} (ожидается 'word' или 'radical')")
                if group and _has_invalid_deck_hierarchy(group):
                    errors.append(
                        f"group {group!r} содержит недопустимые уровни '::'/':::' или пробелы вокруг '::'"
                    )

                pinyin_error = validate_stored_pinyin(pinyin)
                if pinyin_error:
                    errors.append(pinyin_error)

                if pinyin_accepted:
                    for option in pinyin_accepted.split("|"):
                        cleaned = option.strip()
                        if not cleaned:
                            errors.append("pinyin_accepted содержит пустой вариант")
                        else:
                            opt_err = validate_stored_pinyin(cleaned)
                            if opt_err:
                                errors.append(f"pinyin_accepted ({cleaned!r}): {opt_err}")

                if russian_accepted and any(not normalize_russian(item) for item in russian_accepted.split("|")):
                    errors.append("russian_accepted содержит пустой вариант")

                resolved_target = ""
                if raw_writing_target == "-":
                    resolved_target = "-"
                elif raw_writing_target:
                    compact = "".join(ch for ch in raw_writing_target if not ch.isspace())
                    non_cjk = [ch for ch in compact if not is_cjk(ch)]
                    if not compact or non_cjk:
                        errors.append(
                            f"writing_target {raw_writing_target!r} должен содержать только китайские иероглифы или '-'"
                        )
                    else:
                        resolved_target = compact
                elif writing_enabled:
                    if "/" in hanzi:
                        errors.append(
                            "для hanzi с разделителем '/' нужно явно указать writing_target или '-'"
                        )
                    else:
                        resolved_target = extract_cjk(hanzi)
                        if not resolved_target:
                            errors.append(
                                "в hanzi нет китайских иероглифов для задания письма (или укажите writing_target = '-')"
                            )

                writing_active = writing_enabled and resolved_target != "-"
                if not writing_active and not translation_enabled:
                    errors.append("для записи не осталось ни одного активного направления")

                if errors:
                    raise ValidationError(f"{source}, строка {line}: " + "; ".join(errors))

                seen[uid] = line
                seen_nfc[uid_nfc] = (uid, line)
                records.append(
                    CardRecord(
                        uid=uid,
                        hanzi=hanzi,
                        pinyin=pinyin,
                        russian=russian,
                        russian_accepted=russian_accepted,
                        notes=notes,
                        line=line,
                        kind=kind,
                        writing_target=resolved_target,
                        pinyin_accepted=pinyin_accepted,
                        context=context,
                        group=group,
                        audio=audio,
                    )
                )
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValidationError(f"Не удалось прочитать TSV {source}: {exc}") from exc

    if not records:
        raise ValidationError(f"{source}: TSV не содержит записей (после строки 1)")
    return records


def load_course(path: str | Path) -> LoadedCourse:
    """Загрузить конфигурацию курса и все его записи."""
    config = load_course_config(path)
    records = read_course_tsv(config.source, directions=config.directions)
    words = [r for r in records if r.kind == "word"]
    radicals = [r for r in records if r.kind == "radical"]
    return LoadedCourse(
        config=config,
        records=tuple(records),
        word_records=tuple(words),
        radical_records=tuple(radicals),
    )


def check_course(
    loaded: LoadedCourse,
    *,
    strict: bool = False,
    data_package: Path = DATA_PACKAGE,
    audio_manifest: Path | None = None,
) -> CheckResult:
    """Проверить курс, ресурсы и разделить ошибки сборки и замечания к качеству."""
    config = loaded.config
    warnings: list[Diagnostic] = []
    errors: list[Diagnostic] = []

    writing_enabled = "writing" in config.directions
    translation_enabled = "translation" in config.directions

    # 1. Аудио: локальное поле строки имеет приоритет над [audio] manifest.
    local_audio_uids: set[str] = set()
    local_audio_declared_uids: set[str] = set()
    for record in loaded.records:
        if record.audio:
            local_audio_declared_uids.add(record.uid)
            audio_path = _resolve_path(config.root, record.audio)
            if not audio_path.is_file() or audio_path.stat().st_size == 0:
                errors.append(
                    Diagnostic(
                        code="missing-audio",
                        message=f"не найден или пуст аудиофайл {record.audio!r}",
                        source=config.source,
                        line=record.line,
                        uid=record.uid,
                    )
                )
            elif audio_path.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES:
                errors.append(
                    Diagnostic(
                        code="invalid-audio",
                        message=(
                            f"неподдерживаемый тип аудиофайла {record.audio!r} "
                            f"(ожидается: {', '.join(sorted(ALLOWED_AUDIO_SUFFIXES))})"
                        ),
                        source=config.source,
                        line=record.line,
                        uid=record.uid,
                    )
                )
            else:
                local_audio_uids.add(record.uid)

    manifest_path = audio_manifest if audio_manifest is not None else config.audio_manifest
    manifest_audio: dict[str, object] | None = None
    if manifest_path is not None:
        try:
            manifest_audio = load_audio_files(manifest_path)
        except ValidationError as exc:
            errors.append(
                Diagnostic(
                    code="missing-audio",
                    message=str(exc),
                    source=manifest_path,
                )
            )
        else:
            # Проверяем соответствие hanzi/pinyin для всех записей без локального audio, присутствующих в манифесте.
            matched_records = [
                r for r in loaded.records
                if r.uid not in local_audio_uids and r.uid in manifest_audio
            ]
            if matched_records:
                try:
                    validate_audio_coverage(matched_records, manifest_audio)
                except ValidationError as exc:
                    errors.append(
                        Diagnostic(
                            code="mismatched-audio",
                            message=str(exc),
                            source=manifest_path,
                        )
                    )

    if config.validation.require_audio:
        words_needing_manifest = [r for r in loaded.word_records if r.uid not in local_audio_declared_uids]
        if words_needing_manifest:
            if manifest_path is None:
                for record in words_needing_manifest:
                    errors.append(
                        Diagnostic(
                            code="missing-audio",
                            message="отсутствует обязательное аудио для слова",
                            source=config.source,
                            line=record.line,
                            uid=record.uid,
                        )
                    )
            elif manifest_audio is not None:
                try:
                    validate_audio_coverage(words_needing_manifest, manifest_audio)
                except ValidationError as exc:
                    errors.append(
                        Diagnostic(
                            code="missing-audio",
                            message=str(exc),
                            source=manifest_path,
                        )
                    )

    # 2. Шрифт сравнения (если подключён).
    if config.font_path is not None:
        if not config.font_path.is_file() or config.font_path.stat().st_size == 0:
            errors.append(
                Diagnostic(
                    code="missing-font",
                    message=f"не найден или пуст файл шрифта: {config.font_path}",
                    source=config.root / "course.toml",
                )
            )
        elif config.font_path.suffix.lower() not in ALLOWED_FONT_SUFFIXES:
            errors.append(
                Diagnostic(
                    code="invalid-font",
                    message=(
                        f"неподдерживаемое расширение шрифта {config.font_path.suffix!r} "
                        "(ожидается .woff2, .woff, .ttf или .otf)"
                    ),
                    source=config.font_path,
                )
            )
        else:
            try:
                from fontTools.ttLib import TTFont, TTLibError
            except ImportError as exc:
                errors.append(
                    Diagnostic(
                        code="invalid-font",
                        message=f"не удалось прочитать шрифт {config.font_path}: {exc}",
                        source=config.font_path,
                    )
                )
            else:
                try:
                    with TTFont(config.font_path) as font:
                        supported = font.getBestCmap()
                        if not supported:
                            errors.append(
                                Diagnostic(
                                    code="invalid-font",
                                    message=f"в шрифте {config.font_path} отсутствует таблица Unicode cmap",
                                    source=config.font_path,
                                )
                            )
                        else:
                            chars_to_check = set()
                            for record in loaded.records:
                                for char in record.hanzi:
                                    if not char.isspace():
                                        chars_to_check.add(char)
                                if record.writing_target and record.writing_target != "-":
                                    for char in record.writing_target:
                                        if not char.isspace():
                                            chars_to_check.add(char)
                            missing_glyphs = sorted(
                                {char for char in chars_to_check if ord(char) not in supported}
                            )
                            if missing_glyphs:
                                errors.append(
                                    Diagnostic(
                                        code="missing-font-glyphs",
                                        message="в шрифте отсутствуют символы: " + "".join(missing_glyphs),
                                        source=config.font_path,
                                    )
                                )
                except (ImportError, OSError, TTLibError, struct.error, zlib.error, ValueError, RuntimeError) as exc:
                    errors.append(
                        Diagnostic(
                            code="invalid-font",
                            message=f"не удалось прочитать шрифт {config.font_path}: {exc}",
                            source=config.font_path,
                        )
                    )

    # 2b. Конфликты групп (регистр Anki) и имён погрупповых пакетов.
    if config.layout.group_subdecks:
        seen_groups_cf: dict[str, tuple[str, int, str]] = {}
        for record in loaded.records:
            if not record.group:
                continue
            cf = record.group.casefold()
            prev = seen_groups_cf.get(cf)
            if prev is None:
                seen_groups_cf[cf] = (record.group, record.line, record.uid)
            elif prev[0] != record.group:
                warnings.append(
                    Diagnostic(
                        code="group-case-collision",
                        message=(
                            f"группы {prev[0]!r} и {record.group!r} различаются только регистром — "
                            "в Anki это приведёт к конфликту имён подколод"
                        ),
                        source=config.source,
                        line=record.line,
                        uid=record.uid,
                    )
                )

    if config.layout.group_packages:
        main_stem_cf = config.effective_package_stem.casefold()
        for group_key, pkg_stem in config.layout.package_names:
            if pkg_stem.casefold() == main_stem_cf:
                errors.append(
                    Diagnostic(
                        code="package-name-collision",
                        message=(
                            f"имя пакета {pkg_stem!r} в [layout.package_names] для группы {group_key!r} "
                            f"совпадает с основным именем пакета {config.effective_package_stem!r}"
                        ),
                        source=config.root / "course.toml",
                    )
                )

    # 2c. Проверка уникальности рассчитанных 31-битных ID колод Anki (защита от хеш-коллизии).
    groups_for_ids = (
        list(dict.fromkeys(r.group for r in loaded.records))
        if (config.layout.group_subdecks and any(r.group for r in loaded.records))
        else [""]
    )
    seen_deck_ids: dict[int, tuple[str, str]] = {course_model_id(config): ("model", "")}
    for group in groups_for_ids:
        for direction in ("writing", "translation"):
            did = course_deck_id(config, direction, group)
            prev = seen_deck_ids.get(did)
            if prev is not None:
                errors.append(
                    Diagnostic(
                        code="deck-id-collision",
                        message=(
                            f"коллизия ID колоды Anki ({did}): ({prev[0]!r}, {prev[1]!r}) "
                            f"и ({direction!r}, {group!r}); переименуйте одну из групп"
                        ),
                        source=config.root / "course.toml",
                    )
                )
            else:
                seen_deck_ids[did] = (direction, group)

    # 3. Покрытие данных порядка черт для активных целей письма.
    records_list = list(loaded.records)
    if writing_enabled:
        try:
            with StrokeDataStore(data_package) as store:
                for char, (line, uid) in required_writing_hanzi(records_list).items():
                    if not store.has(char):
                        errors.append(
                            Diagnostic(
                                code="missing-hanzi-data",
                                message=(
                                    f"для иероглифа {char!r} (UID {uid!r}) отсутствуют данные прописи; "
                                    "укажите другой writing_target или '-'"
                                ),
                                source=config.source,
                                line=line,
                                uid=uid,
                            )
                        )
        except ValidationError as exc:
            errors.append(
                Diagnostic(
                    code="missing-hanzi-data",
                    message=str(exc),
                    source=data_package,
                )
            )

    # 4. Замечания к качеству: неоднозначные видимые вопросы и раскрытие ответа в контексте.
    if writing_enabled:
        by_prompt: dict[tuple[str, str], list[CardRecord]] = defaultdict(list)
        for record in loaded.records:
            target = effective_writing_target(record)
            if not target:
                continue
            if record.context:
                revealed = set(target) & set(extract_cjk(record.context))
                if revealed:
                    warnings.append(
                        Diagnostic(
                            code="context-reveals-hanzi",
                            message=(
                                f"контекст у {record.uid!r} раскрывает целевой иероглиф "
                                f"для письма: {''.join(sorted(revealed))}"
                            ),
                            source=config.source,
                            line=record.line,
                            uid=record.uid,
                        )
                    )
            key = (normalize_russian(record.russian), normalize_russian(record.context))
            by_prompt[key].append(record)
        for (_, ctx_key), group in by_prompt.items():
            answers = {
                (effective_writing_target(r), canonical_pinyin_key(r.pinyin))
                for r in group
            }
            if len(answers) > 1:
                uids = ", ".join(r.uid for r in group)
                ctx_note = f" (контекст: {ctx_key!r})" if ctx_key else ""
                warnings.append(
                    Diagnostic(
                        code="ambiguous-prompt",
                        message=(
                            f"одинаковый вопрос в направлении «Письмо» ({group[0].russian!r}{ctx_note}) "
                            f"для разных ответов: {uids}"
                        ),
                        source=config.source,
                        line=group[0].line,
                        uid=group[0].uid,
                    )
                )

    if translation_enabled:
        by_hanzi: dict[tuple[str, str], list[CardRecord]] = defaultdict(list)
        for record in loaded.records:
            key = (record.hanzi, normalize_russian(record.context))
            by_hanzi[key].append(record)
        for (hanzi, ctx_key), group in by_hanzi.items():
            answers = {
                (canonical_pinyin_key(r.pinyin), normalize_russian(r.russian))
                for r in group
            }
            if len(answers) > 1:
                uids = ", ".join(r.uid for r in group)
                ctx_note = f" (контекст: {ctx_key!r})" if ctx_key else ""
                warnings.append(
                    Diagnostic(
                        code="ambiguous-hanzi",
                        message=(
                            f"одинаковый вопрос в направлении «Перевод» ({hanzi!r}{ctx_note}) "
                            f"для разных ответов: {uids}"
                        ),
                        source=config.source,
                        line=group[0].line,
                        uid=group[0].uid,
                    )
                )

    # 5. Дублирующиеся варианты после нормализации.
    for record in loaded.records:
        if record.russian_accepted:
            ru_items = [normalize_russian(item) for item in record.russian_accepted.split("|")]
            if len(ru_items) != len(set(ru_items)):
                warnings.append(
                    Diagnostic(
                        code="duplicate-accepted",
                        message=f"дублирующиеся варианты в russian_accepted у {record.uid!r}",
                        source=config.source,
                        line=record.line,
                        uid=record.uid,
                    )
                )
        if record.pinyin_accepted:
            py_items = [canonical_pinyin_key(item) for item in record.pinyin_accepted.split("|")]
            primary_py = canonical_pinyin_key(record.pinyin)
            if len(py_items) != len(set(py_items)) or primary_py in py_items:
                warnings.append(
                    Diagnostic(
                        code="duplicate-accepted",
                        message=f"дублирующиеся или повторяющие основной pinyin варианты в pinyin_accepted у {record.uid!r}",
                        source=config.source,
                        line=record.line,
                        uid=record.uid,
                    )
                )

    promoted_codes = set(config.validation.error_codes)
    remaining_warnings: list[Diagnostic] = []
    for diag in warnings:
        if strict or diag.code in promoted_codes:
            errors.append(diag)
        else:
            remaining_warnings.append(diag)

    return CheckResult(errors=tuple(errors), warnings=tuple(remaining_warnings))
