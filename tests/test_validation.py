from pathlib import Path

import pytest

from validators import ValidationError, normalize_russian, read_cards, russian_matches
from validators import main as validate_main


def test_russian_normalization():
    assert normalize_russian("  ЁЖИК   В ТУМАНЕ ") == "ежик в тумане"
    assert russian_matches(" КРАСИВАЯ ", "красивый|красивая|красиво")
    assert russian_matches("всё   хорошо", "все хорошо|ладно")
    assert not russian_matches("красив", "красивый|красивая")


def test_duplicate_uid_reports_tsv_line(tmp_path: Path):
    source = tmp_path / "cards.tsv"
    source.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        "same\t你\tni3\tты\tты\t\n"
        "same\t好\thao3\tхорошо\tхорошо\t\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match=r"Строка 3.*дублируется.*строка 2"):
        read_cards(source)


@pytest.mark.parametrize(
    ("pinyin", "fragment"),
    [("nǐ", "диакритические"), ("ni", "номером"), ("ma5", "тон 5")],
)
def test_invalid_pinyin_reports_line(tmp_path: Path, pinyin: str, fragment: str):
    source = tmp_path / "cards.tsv"
    source.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        f"one\t你\t{pinyin}\tты\tты\t\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match=rf"Строка 2.*{fragment}"):
        read_cards(source)


@pytest.mark.parametrize(
    ("row", "field"),
    [
        ("\t你\tni3\tты\tты\t\n", "UID"),
        ("one\t\tni3\tты\tты\t\n", "Hanzi"),
        ("one\t你\t\tты\tты\t\n", "Pinyin"),
        ("one\t你\tni3\t\tты\t\n", "Russian"),
    ],
)
def test_required_fields_report_line_and_name(tmp_path: Path, row: str, field: str):
    source = tmp_path / "cards.tsv"
    source.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n" + row,
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match=rf"Строка 2.*{field}"):
        read_cards(source)


def test_short_row_reports_validation_error_and_quotes_are_preserved(tmp_path: Path):
    short = tmp_path / "short.tsv"
    short.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        "one\t你\tni3\tты\n",
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match=r"Строка 2.*недостаточно TSV-колонок"):
        read_cards(short)

    quoted = tmp_path / "quoted.tsv"
    quoted.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        'one\t你\tni3\t"ты"\t"ты"\tУрок 1; "цитата"\n',
        encoding="utf-8",
    )
    records = read_cards(quoted)
    assert records[0].russian == '"ты"'
    assert records[0].notes == 'Урок 1; "цитата"'


def test_validate_cli_checks_tsv_and_cross_file_uids(tmp_path: Path):
    good = tmp_path / "good.tsv"
    good.write_text(
        "uid\thanzi\tpinyin\trussian\tnotes\tgroup\n"
        "ni-001\t你\tni3\tты\tместоимение\tСлова::Урок 1\n",
        encoding="utf-8",
    )
    assert validate_main([str(good)]) == 0

    bad_pinyin = tmp_path / "bad_pinyin.tsv"
    bad_pinyin.write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "ni-002\t你\tnǐ\tты\n",
        encoding="utf-8",
    )
    assert validate_main([str(bad_pinyin)]) == 1

    dup_uid = tmp_path / "dup.tsv"
    dup_uid.write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "ni-001\t好\thao3\tхороший\n",
        encoding="utf-8",
    )
    assert validate_main([str(good), str(dup_uid)]) == 1
