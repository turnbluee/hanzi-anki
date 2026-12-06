"""Local pronunciation media used by the ordinary deck build."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from pinyin import canonical_pinyin_key
from validators import CardRecord, ValidationError

ROOT = Path(__file__).resolve().parents[1]
AUDIO_DIR = ROOT / "private" / "audio"
MANIFEST_PATH = AUDIO_DIR / "manifest.json"
ALLOWED_AUDIO_SUFFIXES = frozenset({".mp3", ".wav", ".ogg", ".m4a", ".opus", ".flac"})


@dataclass(frozen=True)
class AudioFile:
    uid: str
    path: Path
    hanzi: str | None = None
    pinyin: str | None = None


def load_audio_files(manifest_path: Path = MANIFEST_PATH) -> dict[str, AudioFile]:
    if not manifest_path.is_file():
        raise ValidationError(
            f"Аудиоманифест не найден: {manifest_path}. "
            "Сначала запустите make bootstrap-audio или python src/download_audio.py"
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"Не удалось прочитать аудиоманифест {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValidationError(f"Аудиоманифест {manifest_path} должен быть JSON-объектом")
    raw_entries = manifest.get("entries", {})
    if not isinstance(raw_entries, dict):
        raise ValidationError(f"Поле entries в аудиоманифесте {manifest_path} должно быть объектом")

    result: dict[str, AudioFile] = {}
    for uid, metadata in raw_entries.items():
        if not isinstance(metadata, dict):
            raise ValidationError(f"Некорректная запись аудиоманифеста для {uid!r}")
        filename = metadata.get("filename", "")
        expected_hash = metadata.get("sha256", "")
        if not isinstance(filename, str) or not isinstance(expected_hash, str):
            raise ValidationError(f"Некорректные поля filename/sha256 для {uid!r}")
        path = manifest_path.parent / filename
        if (
            not filename.startswith("_")
            or path.name != filename
            or "/" in filename
            or "\\" in filename
            or path.suffix.lower() not in ALLOWED_AUDIO_SUFFIXES
            or not path.is_file()
        ):
            raise ValidationError(f"Аудиофайл для {uid!r} отсутствует или имеет небезопасное имя: {filename!r}")
        try:
            payload = path.read_bytes()
        except OSError as exc:
            raise ValidationError(f"Не удалось прочитать аудиофайл {filename}: {exc}") from exc
        if not payload:
            raise ValidationError(f"Аудиофайл для {uid!r} пуст: {filename!r}")
        actual_hash = hashlib.sha256(payload).hexdigest()
        if actual_hash != expected_hash:
            raise ValidationError(f"Контрольная сумма аудиофайла {filename} не совпадает с манифестом")
        hanzi = metadata.get("hanzi") if isinstance(metadata.get("hanzi"), str) else None
        pinyin = metadata.get("pinyin") if isinstance(metadata.get("pinyin"), str) else None
        result[uid] = AudioFile(uid=uid, path=path, hanzi=hanzi, pinyin=pinyin)
    return result


def validate_audio_coverage(
    records: list[CardRecord],
    audio_files: dict[str, AudioFile],
) -> None:
    """Verify every record has an audio entry whose hanzi/pinyin match current TSV."""
    missing = [record.uid for record in records if record.uid not in audio_files]
    if missing:
        raise ValidationError(f"Нет аудио для {len(missing)} записей: {', '.join(missing[:10])}")
    mismatched = [
        f"{record.uid} ({record.hanzi}/{record.pinyin} != {audio_files[record.uid].hanzi}/{audio_files[record.uid].pinyin})"
        for record in records
        if (audio_files[record.uid].hanzi is not None and audio_files[record.uid].hanzi != record.hanzi)
        or (
            audio_files[record.uid].pinyin is not None
            and canonical_pinyin_key(audio_files[record.uid].pinyin) != canonical_pinyin_key(record.pinyin)
        )
    ]
    if mismatched:
        raise ValidationError(
            f"Аудиоманифест не соответствует текущим hanzi/pinyin для {len(mismatched)} записей: "
            f"{', '.join(mismatched[:5])}. Обновите аудио через make audio."
        )
