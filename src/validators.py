"""Input validation for the deck TSV."""

from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from pinyin import validate_stored_pinyin

REQUIRED_COLUMNS = ("uid", "hanzi", "pinyin", "russian", "russian_accepted", "notes")
LESSON_TAG_RE = re.compile(r"(?:^|;\s*)Урок ([1-9]\d*)(?=;|$)")


@dataclass(frozen=True)
class CardRecord:
    uid: str
    hanzi: str
    pinyin: str
    russian: str
    russian_accepted: str
    notes: str
    line: int
    kind: str = "word"
    writing_target: str = ""
    pinyin_accepted: str = ""
    context: str = ""
    group: str = ""
    audio: str = ""


class ValidationError(ValueError):
    pass


def is_cjk(char: str) -> bool:
    cp = ord(char)
    return (
        cp == 0x3007
        or 0x2E80 <= cp <= 0x2E99
        or 0x2E9B <= cp <= 0x2EF3
        or 0x2F00 <= cp <= 0x2FD5
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xF900 <= cp <= 0xFAFF
        or 0x20000 <= cp <= 0x2EE5F
        or 0x2F800 <= cp <= 0x2FA1F
        or 0x30000 <= cp <= 0x323AF
    )


def extract_cjk(text: str) -> str:
    return "".join(char for char in text if is_cjk(char))


def normalize_russian(value: str) -> str:
    composed = unicodedata.normalize("NFC", value)
    return re.sub(r"\s+", " ", composed.strip().lower().replace("ё", "е"))


def russian_matches(value: str, accepted: str) -> bool:
    actual = normalize_russian(value)
    return any(actual == normalize_russian(option) for option in accepted.split("|"))


def read_cards(path: str | Path) -> list[CardRecord]:
    path = Path(path)
    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ValidationError(f"Не удалось открыть TSV {path}: {exc}") from exc

    with handle:
        reader = csv.DictReader(handle, delimiter="\t", quoting=csv.QUOTE_NONE)
        try:
            fieldnames = reader.fieldnames
        except (OSError, UnicodeDecodeError) as exc:
            raise ValidationError(f"Не удалось прочитать TSV {path} как UTF-8: {exc}") from exc
        if fieldnames != list(REQUIRED_COLUMNS):
            raise ValidationError(
                "Строка 1: ожидаются колонки в точном порядке: " + "\t".join(REQUIRED_COLUMNS)
            )
        records: list[CardRecord] = []
        seen: dict[str, int] = {}
        seen_nfc: dict[str, tuple[str, int]] = {}
        try:
            for row in reader:
                line = reader.line_num
                if None in row:
                    raise ValidationError(f"Строка {line}: лишние TSV-колонки")
                if any(row.get(column) is None for column in REQUIRED_COLUMNS):
                    raise ValidationError(
                        f"Строка {line}: недостаточно TSV-колонок (ожидается {len(REQUIRED_COLUMNS)})"
                    )
                if any("\x1f" in (row[column] or "") for column in REQUIRED_COLUMNS):
                    raise ValidationError(
                        f"Строка {line}: недопустимый управляющий символ U+001F (разделитель полей Anki)"
                    )
                uid = row["uid"].strip()
                uid_nfc = unicodedata.normalize("NFC", uid)
                hanzi = row["hanzi"].strip()
                pinyin = row["pinyin"].strip()
                russian = row["russian"].strip()
                accepted = row["russian_accepted"].strip()
                notes = row["notes"].strip()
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
                pinyin_error = validate_stored_pinyin(pinyin)
                if pinyin_error:
                    errors.append(pinyin_error)
                if not accepted:
                    errors.append("RussianAccepted пуст")
                elif any(not normalize_russian(item) for item in accepted.split("|")):
                    errors.append("RussianAccepted содержит пустой вариант")
                if errors:
                    raise ValidationError(f"Строка {line}: " + "; ".join(errors))
                seen[uid] = line
                seen_nfc[uid_nfc] = (uid, line)
                records.append(CardRecord(uid, hanzi, pinyin, russian, accepted, notes, line))
        except (UnicodeDecodeError, csv.Error) as exc:
            raise ValidationError(f"Не удалось прочитать TSV {path}: {exc}") from exc
    if not records:
        raise ValidationError("TSV не содержит записей (после строки 1)")
    return records


def validate_lesson_and_prompts(records: list[CardRecord], source: Path) -> None:
    """Validate project-level invariants (lesson tag and self-accepted Russian prompt)."""
    for record in records:
        lessons = LESSON_TAG_RE.findall(record.notes)
        if len(lessons) != 1:
            raise ValidationError(
                f"{source}, строка {record.line}: запись {record.uid!r} должна содержать "
                "ровно одну пометку 'Урок N' в Notes"
            )
        if not russian_matches(record.russian, record.russian_accepted):
            raise ValidationError(
                f"{source}, строка {record.line}: перевод {record.russian!r} для {record.uid!r} "
                "не принимается полем RussianAccepted"
            )


def main(argv: list[str] | None = None) -> int:
    from course import read_course_tsv

    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Проверка TSV-файлов колоды без сборки пакетов.")
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        default=[root / "examples" / "starter" / "cards.tsv"],
    )
    args = parser.parse_args(argv)
    seen_uids: dict[str, tuple[Path, int]] = {}
    total = 0
    try:
        for path in args.files:
            records = read_course_tsv(path)
            for record in records:
                if record.uid in seen_uids:
                    prev_path, prev_line = seen_uids[record.uid]
                    raise ValidationError(
                        f"{path}, строка {record.line}: UID {record.uid!r} дублирует "
                        f"запись из {prev_path}, строка {prev_line}"
                    )
                seen_uids[record.uid] = (path, record.line)
            total += len(records)
            print(f"OK: {path} ({len(records)} записей)")
    except ValidationError as exc:
        print(f"Ошибка валидации: {exc}", file=sys.stderr)
        return 1
    print(f"Проверка завершена: всего {total} записей, ошибок нет.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

