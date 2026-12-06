"""Generate isolated-word audio with Azure Speech and exact numeric pinyin."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

from audio import AUDIO_DIR, ROOT
from azure_speech import (
    AZURE_OUTPUT_FORMAT,
    AZURE_VOICE,
    AzureSpeechConfig,
    load_config,
    synthesize_word,
)
from course import read_course_tsv
from pinyin import canonical_pinyin_key
from validators import CardRecord, ValidationError

SOURCE_PAGE = "https://learn.microsoft.com/azure/ai-services/speech-service/text-to-speech"


def safe_uid(uid: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]", "-", uid).strip("-")
    if not value:
        if not uid.strip():
            raise ValidationError(f"UID {uid!r} нельзя использовать в имени аудиофайла")
        return hashlib.sha256(uid.encode("utf-8")).hexdigest()[:12]
    if len(value) > 64:
        suffix = hashlib.sha256(uid.encode("utf-8")).hexdigest()[:8]
        return f"{value[:55]}-{suffix}"
    return value


def _valid_audio_file(entry: dict[str, object], output_dir: Path) -> bool:
    filename = entry.get("filename")
    expected_hash = entry.get("sha256")
    if not isinstance(filename, str) or not isinstance(expected_hash, str) or not filename or not expected_hash:
        return False
    path = output_dir / filename
    return (
        filename.startswith("_")
        and path.name == filename
        and path.is_file()
        and hashlib.sha256(path.read_bytes()).hexdigest() == expected_hash
    )


TTS_PROVIDERS = frozenset({"azure-speech", "edge-tts", "tts", "302ai-doubao", "302ai-minimax"})


def is_human_entry(previous: dict[str, object] | None) -> bool:
    """Return True for live human recordings (Forvo, MDBG, Mandarin Mania), excluding TTS."""
    if not previous:
        return False
    provider = str(previous.get("provider", "")).strip().lower()
    if provider in TTS_PROVIDERS:
        return False
    match = str(previous.get("match", "")).strip().lower()
    if match == "tts":
        return False
    filename = str(previous.get("filename", ""))
    if filename.startswith(("_tts-", "_azure-")):
        return False
    source_label = str(previous.get("source_label", "")).lower()
    return not re.search(r"\btts\b", source_label)


def classify_audio_source(entry: dict[str, object]) -> str:
    """Return a concise Russian label for an entry's origin."""
    provider = str(entry.get("provider", "")).strip().lower()
    filename = str(entry.get("filename", ""))
    if provider == "forvo" or filename.startswith("_forvo-"):
        return "Forvo (живая)"
    if filename.startswith("_mdbg-"):
        return "MDBG (живая)"
    if filename.startswith("_mm-"):
        return "Mandarin Mania (живая)"
    if provider == "azure-speech" or filename.startswith("_azure-"):
        return "Azure Speech (TTS)"
    if not is_human_entry(entry):
        return "Edge / прочий TTS"
    return "Другой живой источник"


def _load_manifest_dict(
    manifest_path: Path,
    *,
    require_entries: bool = True,
    validate_entries: bool = False,
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    try:
        loaded = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"Не удалось прочитать аудиоманифест {manifest_path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ValidationError(f"Аудиоманифест {manifest_path} должен быть JSON-объектом")
    if require_entries and "entries" not in loaded:
        raise ValidationError(f"В аудиоманифесте {manifest_path} отсутствует обязательное поле 'entries'")
    raw_entries = loaded.get("entries", {})
    if not isinstance(raw_entries, dict):
        raise ValidationError(f"Поле entries в аудиоманифесте {manifest_path} должно быть объектом")
    if validate_entries:
        for uid, item in raw_entries.items():
            if not isinstance(item, dict):
                raise ValidationError(f"Некорректная запись аудиоманифеста для {uid!r} (ожидается объект)")
            fname = item.get("filename")
            if not isinstance(fname, str) or not fname.strip():
                raise ValidationError(f"В записи аудиоманифеста для {uid!r} отсутствует корректное поле filename")
    return loaded, dict(raw_entries)


def audio_status_report(records: list[CardRecord], output_dir: Path = AUDIO_DIR) -> str:
    """Build a human-readable coverage summary for cards.tsv vs manifest.json."""
    manifest_path = output_dir / "manifest.json"
    entries: dict[str, object] = {}
    if manifest_path.is_file():
        _, entries = _load_manifest_dict(manifest_path, require_entries=False)

    counts: dict[str, int] = {}
    human = 0
    tts = 0
    missing: list[str] = []
    invalid: list[str] = []
    outdated: list[str] = []
    for record in records:
        entry = entries.get(record.uid)
        if not isinstance(entry, dict):
            missing.append(f"{record.uid} ({record.hanzi})")
            continue
        if not _valid_audio_file(entry, output_dir):
            invalid.append(record.uid)
            continue
        entry_pinyin = entry.get("pinyin")
        if (
            entry.get("hanzi") != record.hanzi
            or not isinstance(entry_pinyin, str)
            or canonical_pinyin_key(entry_pinyin) != canonical_pinyin_key(record.pinyin)
        ):
            outdated.append(f"{record.uid} ({record.hanzi})")
        label = classify_audio_source(entry)
        counts[label] = counts.get(label, 0) + 1
        if is_human_entry(entry):
            human += 1
        else:
            tts += 1

    lines = [
        f"Всего слов: {len(records)}",
        f"Живые записи: {human}",
        f"Синтез (TTS): {tts}",
    ]
    for label, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"  - {label}: {count}")
    if outdated:
        lines.append(f"Устарели (изменились hanzi/pinyin): {len(outdated)} — {', '.join(outdated[:10])}")
    if invalid:
        lines.append(f"Отсутствуют или повреждены MP3: {len(invalid)} — {', '.join(invalid[:10])}")
    if missing:
        lines.append(f"Нет озвучки: {len(missing)} — {', '.join(missing[:10])}")
    else:
        lines.append("Нет озвучки: 0")
    if manifest_path.is_file():
        orphans = prune_orphan_audio(output_dir, dry_run=True)
        lines.append(f"Лишних MP3 вне манифеста: {len(orphans)}")
    return "\n".join(lines)


def reusable_entry(
    record: CardRecord,
    previous: dict[str, object] | None,
    output_dir: Path,
    *,
    force: bool = False,
    overwrite_human: bool = False,
) -> bool:
    if not isinstance(previous, dict) or not previous:
        return False
    prev_pinyin = previous.get("pinyin")
    if previous.get("hanzi") != record.hanzi or not isinstance(prev_pinyin, str):
        return False
    if canonical_pinyin_key(prev_pinyin) != canonical_pinyin_key(record.pinyin):
        return False
    if not _valid_audio_file(previous, output_dir):
        return False
    if is_human_entry(previous):
        return not overwrite_human
    if force:
        return False
    return (
        previous.get("voice") == AZURE_VOICE
        and previous.get("output_format") == AZURE_OUTPUT_FORMAT
    )


def _write_manifest_atomic(manifest_path: Path, manifest: dict[str, object]) -> None:
    payload = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        dir=manifest_path.parent,
        prefix=".manifest-",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_path, manifest_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _build_manifest(
    existing_manifest: dict[str, object],
    entries: dict[str, dict[str, object]],
    used_azure: bool,
) -> dict[str, object]:
    sources = list(existing_manifest.get("sources", [])) if isinstance(existing_manifest.get("sources"), list) else []
    source_urls = (
        list(existing_manifest.get("source_urls", []))
        if isinstance(existing_manifest.get("source_urls"), list)
        else []
    )
    if used_azure:
        azure_source = f"Microsoft Azure Speech ({AZURE_VOICE})"
        if azure_source not in sources:
            sources.append(azure_source)
        if SOURCE_PAGE not in source_urls:
            source_urls.append(SOURCE_PAGE)

    manifest: dict[str, object] = {
        key: value
        for key, value in existing_manifest.items()
        if key not in {"sources", "source_urls", "entries", "missing"}
    }
    manifest["sources"] = sources
    manifest["source_urls"] = source_urls
    if used_azure:
        manifest["voice"] = AZURE_VOICE
        manifest["output_format"] = AZURE_OUTPUT_FORMAT
        manifest["project_neutral_tone"] = "0"
    manifest["entries"] = entries
    manifest["missing"] = []
    return manifest


def generate_audio(
    records: list[CardRecord],
    config: AzureSpeechConfig | None,
    output_dir: Path = AUDIO_DIR,
    force: bool = False,
    overwrite_human: bool = False,
    *,
    prune_missing: bool = False,
) -> dict[str, object]:
    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    existing_manifest: dict[str, object] = {}
    existing: dict[str, dict[str, object]] = {}
    if manifest_path.is_file():
        existing_manifest, existing = _load_manifest_dict(manifest_path, require_entries=False)

    entries: dict[str, dict[str, object]] = {}
    persisted_entries: dict[str, dict[str, object]] = dict(existing)
    for number, record in enumerate(records, start=1):
        previous = existing.get(record.uid)
        if reusable_entry(
            record,
            previous,
            output_dir,
            force=force,
            overwrite_human=overwrite_human,
        ):
            assert isinstance(previous, dict)
            entries[record.uid] = previous
            continue

        if config is None:
            config = load_config()
        print(
            f"Azure Speech: {number}/{len(records)} — "
            f"{record.hanzi} ({record.pinyin})"
        )
        content = synthesize_word(record.hanzi, record.pinyin, config)
        if len(content) < 1000:
            raise RuntimeError(
                f"Azure Speech вернул слишком короткий файл для {record.uid}: {len(content)} байт"
            )
        digest = hashlib.sha256(content).hexdigest()
        filename = f"_azure-{safe_uid(record.uid)}-{digest[:10]}.mp3"
        path = output_dir / filename
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            path.write_bytes(content)
        entry: dict[str, object] = {
            "filename": filename,
            "sha256": digest,
            "hanzi": record.hanzi,
            "pinyin": record.pinyin,
            "provider": "azure-speech",
            "voice": AZURE_VOICE,
            "output_format": AZURE_OUTPUT_FORMAT,
            "source_label": f"Microsoft Azure Speech | {AZURE_VOICE} | exact pinyin",
            "source_page": SOURCE_PAGE,
            "match": "exact-pinyin-ssml",
        }
        entries[record.uid] = entry
        persisted_entries[record.uid] = entry
        _write_manifest_atomic(
            manifest_path,
            _build_manifest(existing_manifest, persisted_entries, used_azure=True),
        )
        time.sleep(0.05)

    final_entries = entries if prune_missing else persisted_entries
    used_azure = any(
        isinstance(item, dict) and item.get("provider") == "azure-speech"
        for item in final_entries.values()
    )
    manifest = _build_manifest(existing_manifest, final_entries, used_azure=used_azure)
    _write_manifest_atomic(manifest_path, manifest)
    return manifest


def prune_orphan_audio(output_dir: Path = AUDIO_DIR, *, dry_run: bool = False) -> list[Path]:
    """Find (and optionally delete) MP3 files in output_dir not referenced by manifest.json."""
    manifest_path = output_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValidationError(f"Аудиоманифест не найден: {manifest_path}")
    _, raw_entries = _load_manifest_dict(manifest_path, require_entries=True, validate_entries=True)
    referenced = {
        item.get("filename")
        for item in raw_entries.values()
        if isinstance(item, dict) and isinstance(item.get("filename"), str)
    }
    orphans = sorted(
        path for path in output_dir.glob("*.mp3") if path.name not in referenced
    )
    if not dry_run:
        for path in orphans:
            path.unlink()
    return orphans


def _read_word_records(path: Path) -> list[CardRecord]:
    return [
        record
        for record in read_course_tsv(path, directions=("translation",))
        if record.kind == "word"
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "examples" / "starter" / "cards.tsv")
    parser.add_argument("--output-dir", type=Path, default=AUDIO_DIR)
    parser.add_argument(
        "--force",
        action="store_true",
        help="Перегенерировать записи Azure Speech, сохраняя живые озвучки (Forvo/MDBG)",
    )
    parser.add_argument(
        "--overwrite-human",
        action="store_true",
        help="Также перезаписывать существующие живые озвучки синтезом Azure Speech",
    )
    parser.add_argument(
        "--prune-orphans",
        action="store_true",
        help="Удалить из output-dir MP3-файлы, не упомянутые в manifest.json (без генерации аудио)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Вместе с --prune-orphans только показать список лишних MP3 без удаления",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Показать отчёт покрытия аудио (живые записи, TTS, отсутствующие слова)",
    )
    args = parser.parse_args(argv)
    try:
        if args.status:
            print(audio_status_report(_read_word_records(args.input), args.output_dir))
            return 0
        if args.dry_run and not args.prune_orphans:
            raise ValidationError("Флаг --dry-run поддерживается только вместе с --prune-orphans")
        if args.prune_orphans:
            orphans = prune_orphan_audio(args.output_dir, dry_run=args.dry_run)
            action = "Найдено лишних MP3 (dry-run)" if args.dry_run else "Удалено лишних MP3"
            print(f"{action}: {len(orphans)}")
            return 0
        manifest = generate_audio(
            _read_word_records(args.input),
            None,
            output_dir=args.output_dir,
            force=args.force,
            overwrite_human=args.overwrite_human,
        )
    except (OSError, RuntimeError, ValidationError, ValueError, json.JSONDecodeError) as exc:
        print(f"Ошибка генерации аудио: {exc}", file=sys.stderr)
        return 1
    print(f"Создано записей: {len(manifest['entries'])}")
    print(f"Манифест: {args.output_dir / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
