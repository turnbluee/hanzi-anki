"""Универсальный сборщик и валидатор курсов по course.toml."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import re
import sqlite3
import sys
import tempfile
import uuid
import zipfile
from collections import OrderedDict
from pathlib import Path

from audio import AudioFile, load_audio_files
from build_assets import DATA_PACKAGE
from build_deck import build_package, build_shared_media
from course import (
    CheckResult,
    CourseConfig,
    LoadedCourse,
    check_course,
    course_deck_id,
    load_course,
)
from validators import CardRecord, ValidationError


def _unique_group_filename(
    stem: str,
    group: str,
    index: int,
    used_names: set[str],
    explicit_names: dict[str, str],
) -> str:
    """Подобрать уникальное (с учётом case-insensitive ФС) имя .apkg для группы."""
    if group in explicit_names:
        candidate = f"{explicit_names[group]}.apkg"
        if candidate.casefold() in used_names:
            raise ValidationError(
                f"Имя погруппового пакета {candidate!r} конфликтует с другим пакетом этого выпуска"
            )
        used_names.add(candidate.casefold())
        return candidate

    base_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", group.strip().lower()).strip("-._")
    if not base_slug:
        base_slug = f"group-{index:02d}"
    candidate = f"{stem}-{base_slug}.apkg"
    if candidate.casefold() not in used_names:
        used_names.add(candidate.casefold())
        return candidate
    suffix = 2
    while True:
        candidate = f"{stem}-{base_slug}-{suffix:02d}.apkg"
        if candidate.casefold() not in used_names:
            used_names.add(candidate.casefold())
            return candidate
        suffix += 1


def _prepare_course_audio(
    config: CourseConfig,
    records: list[CardRecord],
    assets_dir: Path,
    *,
    audio_manifest: Path | None = None,
) -> dict[str, AudioFile]:
    """Подготовить аудиофайлы курса: локальное поле audio строки перекрывает [audio] manifest."""
    result: dict[str, AudioFile] = {}
    manifest_path = audio_manifest if audio_manifest is not None else config.audio_manifest
    if manifest_path is not None:
        result.update(load_audio_files(manifest_path))

    audio_out = assets_dir / "audio"
    for record in records:
        if not record.audio:
            continue
        raw = Path(record.audio)
        source = raw if raw.is_absolute() else (config.root / raw).resolve()
        if not source.is_file() or source.stat().st_size == 0:
            raise ValidationError(
                f"{config.source}, строка {record.line}: не найден или пуст аудиофайл {record.audio!r} "
                f"для {record.uid!r}"
            )
        payload = source.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()[:12]
        suffix = source.suffix.lower() or ".mp3"
        audio_out.mkdir(parents=True, exist_ok=True)
        target = audio_out / f"_audio-{digest}{suffix}"
        if not target.is_file() or target.read_bytes() != payload:
            target.write_bytes(payload)
        result[record.uid] = AudioFile(
            uid=record.uid,
            path=target,
            hanzi=record.hanzi,
            pinyin=record.pinyin,
        )
    return result


def _group_records_for_subdecks(
    config: CourseConfig,
    records: list[CardRecord],
) -> list[tuple[str, list[CardRecord]]]:
    if not config.layout.group_subdecks or not any(record.group for record in records):
        return [("", list(records))]
    grouped: OrderedDict[str, list[CardRecord]] = OrderedDict()
    for record in records:
        grouped.setdefault(record.group, []).append(record)
    return list(grouped.items())


def _group_records_for_packages(records: list[CardRecord]) -> list[tuple[str, list[CardRecord]]]:
    """Сформировать выборки для отдельных пакетов групп независимо от group_subdecks."""
    grouped: OrderedDict[str, list[CardRecord]] = OrderedDict()
    for record in records:
        if record.group:
            grouped.setdefault(record.group, []).append(record)
    return list(grouped.items())


def _deck_names(config: CourseConfig, group: str) -> tuple[str, str]:
    suffix = f"::{group}" if group else ""
    return (
        f"{config.deck_root}::Письмо{suffix}",
        f"{config.deck_root}::Перевод{suffix}",
    )


def format_diagnostics(result: CheckResult) -> list[str]:
    lines: list[str] = []
    for level, items in (("ОШИБКА", result.errors), ("Предупреждение", result.warnings)):
        for diag in items:
            location = ""
            if diag.source is not None and diag.line is not None:
                location = f"{diag.source.name}:{diag.line}: "
            elif diag.source is not None:
                location = f"{diag.source.name}: "
            lines.append(f"[{level}][{diag.code}] {location}{diag.message}")
    return lines


def check_course_path(
    course_path: str | Path,
    *,
    strict: bool = False,
    data_package: Path = DATA_PACKAGE,
    audio_manifest: Path | None = None,
) -> tuple[LoadedCourse, CheckResult]:
    loaded = load_course(course_path)
    result = check_course(
        loaded,
        strict=strict,
        data_package=data_package,
        audio_manifest=audio_manifest,
    )
    return loaded, result


def build_course(
    course_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    assets_dir: Path | None = None,
    audio_manifest: Path | None = None,
    data_package: Path = DATA_PACKAGE,
    strict: bool = False,
) -> list[Path]:
    """Собрать один или несколько .apkg для курса по его course.toml."""
    loaded, check_result = check_course_path(
        course_path,
        strict=strict,
        data_package=data_package,
        audio_manifest=audio_manifest,
    )
    if not check_result.ok:
        details = "; ".join(diag.message for diag in check_result.errors)
        raise ValidationError(f"Проверка курса не пройдена: {details}")

    config = loaded.config
    target_dir = Path(output_dir) if output_dir is not None else (config.root / "dist")

    records = list(loaded.records)
    subdeck_groups = _group_records_for_subdecks(config, records)
    deck_specs: list[tuple[list[CardRecord], int, str]] = []
    translation_decks: dict[int, tuple[int, str]] = {}
    # Единые стабильные позиции due для конечной колоды (чтобы group_packages при
    # group_subdecks = false не меняли due карточки относительно полного пакета).
    due_by_uid: dict[str, int] = {}

    for group, group_records in subdeck_groups:
        writing_id = course_deck_id(config, "writing", group)
        translation_id = course_deck_id(config, "translation", group)
        writing_name, translation_name = _deck_names(config, group)
        deck_specs.append((group_records, writing_id, writing_name))
        translation_decks[writing_id] = (translation_id, translation_name)
        for pos, rec in enumerate(group_records, start=1):
            due_by_uid[rec.uid] = pos

    target_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[Path] = []
    stem = config.effective_package_stem
    main_filename = f"{stem}.apkg"
    used_names: set[str] = {main_filename.casefold()}
    explicit_names = config.layout.package_names_map

    # При отсутствии явного assets_dir используем изолированный временный каталог,
    # чтобы параллельные сборки не удаляли ассеты друг у друга.
    with contextlib.ExitStack() as stack:
        if assets_dir is not None:
            resolved_assets = assets_dir
        else:
            resolved_assets = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="hanzi-assets-")))

        audio_files = _prepare_course_audio(
            config,
            records,
            resolved_assets,
            audio_manifest=audio_manifest,
        )
        shared_media = build_shared_media(
            records,
            assets_dir=resolved_assets,
            course=config,
            data_package=data_package,
        )

        if config.layout.group_packages:
            package_groups = _group_records_for_packages(records)
            # Заранее резервируем все явно заданные имена пакетов, чтобы автогенерируемые
            # имена ранних групп (например stem-group-01.apkg) не перехватывали их.
            reserved_explicit: set[str] = set()
            for group, _ in package_groups:
                if group in explicit_names:
                    exp_file = f"{explicit_names[group]}.apkg"
                    exp_cf = exp_file.casefold()
                    if exp_cf in used_names or exp_cf in reserved_explicit:
                        raise ValidationError(
                            f"Имя погруппового пакета {exp_file!r} конфликтует с другим пакетом этого выпуска"
                        )
                    reserved_explicit.add(exp_cf)
            used_names.update(reserved_explicit)

            for index, (group, group_records) in enumerate(package_groups, start=1):
                deck_group = group if config.layout.group_subdecks else ""
                writing_id = course_deck_id(config, "writing", deck_group)
                translation_id = course_deck_id(config, "translation", deck_group)
                writing_name, translation_name = _deck_names(config, deck_group)
                pkg_translation = {writing_id: (translation_id, translation_name)}
                if group in explicit_names:
                    filename = f"{explicit_names[group]}.apkg"
                else:
                    filename = _unique_group_filename(stem, group, index, used_names, {})
                outputs.append(
                    build_package(
                        [(group_records, writing_id, writing_name)],
                        target_dir / filename,
                        records,
                        audio_files,
                        translation_decks=pkg_translation,
                        shared_media=shared_media,
                        course=config,
                        due_by_uid=due_by_uid,
                    )
                )

        outputs.append(
            build_package(
                deck_specs,
                target_dir / main_filename,
                records,
                audio_files,
                translation_decks=translation_decks,
                shared_media=shared_media,
                course=config,
                due_by_uid=due_by_uid,
            )
        )
    return outputs


_INIT_TSV_TEMPLATE = (
    "uid\thanzi\tpinyin\trussian\tnotes\tgroup\n"
    "tea\t茶\tcha2\tчай\tСуществительное. Например: 喝茶 (hē chá) — пить чай.\tУрок 1\n"
    "hello\t你好\tni3hao3\tпривет\tБазовое приветствие.\tУрок 1\n"
    "thanks\t谢谢\txie4xie0\tспасибо\tВторой слог — нейтральный тон (0).\tУрок 1\n"
)


def _toml_quote(value: str) -> str:
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\f":
            out.append("\\f")
        elif ch == "\r":
            out.append("\\r")
        elif code < 0x20 or code == 0x7F:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def init_course(
    target_dir: str | Path,
    *,
    name: str | None = None,
) -> Path:
    """Создать новую папку курса с уникальным course_id, course.toml и рабочим cards.tsv."""
    course_dir = Path(target_dir)
    config_path = course_dir / "course.toml"
    tsv_path = course_dir / "cards.tsv"
    if config_path.exists() or tsv_path.exists():
        raise ValidationError(
            f"В каталоге {course_dir} уже есть course.toml или cards.tsv. "
            "Чтобы не потерять словарь и идентификатор курса, укажите другой каталог."
        )

    course_id = str(uuid.uuid4())
    short_id = course_id[:8]
    resolved_name = (name or "").strip()
    if not resolved_name:
        fallback = course_dir.resolve().name.replace("_", " ").replace("-", " ").strip()
        resolved_name = fallback if fallback and fallback not in (".", "..") else "Мой китайский"
    if any(
        not part.strip() or part != part.strip() or part.startswith(":") or part.endswith(":")
        for part in resolved_name.split("::")
    ):
        raise ValidationError(
            f"Недопустимое название курса {resolved_name!r}: нельзя начинать/заканчивать на ':', "
            "использовать пустые уровни '::'/':::' или пробелы вокруг '::'."
        )
    deck_root = f"{resolved_name} [{short_id}]"

    toml_content = (
        "# Конфигурация курса hanzi-anki.\n"
        "# course_id и deck_root задаются один раз — не меняйте их после публикации,\n"
        "# чтобы обновления сохраняли прогресс повторений в Anki.\n"
        "schema_version = 1\n"
        f"course_id = {_toml_quote(course_id)}\n"
        f"name = {_toml_quote(resolved_name)}\n"
        'version = "1.0.0"\n'
        f"deck_root = {_toml_quote(deck_root)}\n"
        'source = "cards.tsv"\n'
        'directions = ["writing", "translation"]\n'
        "\n"
        "[layout]\n"
        "group_subdecks = true\n"
        "group_packages = false\n"
        "\n"
        "[validation]\n"
        "error_codes = []\n"
        "\n"
        "# Необязательно: локальный шрифт включает сравнение печатного и рукописного вида.\n"
        "# [font]\n"
        '# path = "fonts/handwriting.woff2"\n'
    )

    course_dir.mkdir(parents=True, exist_ok=True)
    config_path.write_bytes(toml_content.encode("utf-8"))
    tsv_path.write_bytes(_INIT_TSV_TEMPLATE.encode("utf-8"))
    return course_dir


def _configure_stdio_utf8() -> None:
    """Гарантировать вывод UTF-8 в stdout/stderr (критично на Windows с cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def main(argv: list[str] | None = None, *, prog: str | None = None, version: str | None = None) -> int:
    _configure_stdio_utf8()
    parser = argparse.ArgumentParser(prog=prog, description=__doc__)
    if version is not None:
        parser.add_argument("--version", action="version", version=f"%(prog)s {version}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Создать новый курс с рабочим примером")
    init_parser.add_argument("directory", type=Path, help="Каталог нового курса")
    init_parser.add_argument("--name", default=None, help="Название курса")

    check_parser = subparsers.add_parser("check", help="Проверить курс без сборки .apkg")
    check_parser.add_argument("course", type=Path, help="Путь к папке курса или course.toml")
    check_parser.add_argument("--strict", action="store_true", help="Считать замечания ошибками")

    build_parser = subparsers.add_parser("build", help="Собрать .apkg для курса")
    build_parser.add_argument("course", type=Path, help="Путь к папке курса или course.toml")
    build_parser.add_argument("--output-dir", type=Path, default=None, help="Папка для готовых .apkg")
    build_parser.add_argument("--strict", action="store_true", help="Считать замечания ошибками")

    bootstrap_parser = subparsers.add_parser(
        "bootstrap-audio",
        help="Извлечь готовые MP3-озвучки из .apkg в локальный кэш и manifest.json",
    )
    bootstrap_parser.add_argument("--package", type=Path, required=True, help="Путь к исходному .apkg")
    bootstrap_parser.add_argument("--input", type=Path, required=True, help="Путь к cards.tsv курса")
    bootstrap_parser.add_argument("--output-dir", type=Path, required=True, help="Каталог кэша аудио")
    bootstrap_parser.add_argument(
        "--force",
        action="store_true",
        help="Перезаписать существующий manifest.json",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            created = init_course(args.directory, name=args.name)
            cmd = prog or "hanzi-anki"
            print(f"Курс создан: {created}")
            print(f"Дальше: {cmd} check {created} && {cmd} build {created}")
            return 0

        if args.command == "check":
            loaded, result = check_course_path(args.course, strict=args.strict)
            for line in format_diagnostics(result):
                print(line, file=sys.stderr if line.startswith("[ОШИБКА]") else sys.stdout)
            if not result.ok:
                return 1
            print(
                f"OK: курс {loaded.config.name!r} v{loaded.config.version} "
                f"({len(loaded.records)} записей, предупреждений: {len(result.warnings)})"
            )
            return 0

        if args.command == "bootstrap-audio":
            from bootstrap_audio import bootstrap_audio

            manifest = bootstrap_audio(args.package, args.input, args.output_dir, force=args.force)
            print(f"Извлечено аудиозаписей: {len(manifest['entries'])} -> {args.output_dir}")
            if manifest["mismatched"]:
                print(f"Пропущено из-за изменения hanzi/pinyin: {len(manifest['mismatched'])}")
            if manifest["missing"]:
                print(f"Не найдено актуальных записей в пакете: {len(manifest['missing'])}")
            return 0

        outputs = build_course(args.course, args.output_dir, strict=args.strict)
    except (
        ValidationError,
        ValueError,
        OSError,
        RuntimeError,
        UnicodeDecodeError,
        zipfile.BadZipFile,
        sqlite3.DatabaseError,
        KeyError,
    ) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1

    for output in outputs:
        print(f"Колода создана: {output} ({output.stat().st_size} байт)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
