import hashlib
import json
from pathlib import Path

import pytest

from audio import load_audio_files
from validators import ValidationError


def test_load_audio_files_validates_manifest_and_checksums(tmp_path: Path):
    mp3 = tmp_path / "_forvo-ni-001.mp3"
    payload = b"audio-bytes" * 100
    mp3.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"entries": {"ni-001": {"filename": mp3.name, "sha256": digest}}}),
        encoding="utf-8",
    )

    loaded = load_audio_files(manifest_path)
    assert set(loaded) == {"ni-001"}
    assert loaded["ni-001"].path == mp3


def test_load_audio_files_missing_or_corrupt_manifest(tmp_path: Path):
    missing = tmp_path / "manifest.json"
    with pytest.raises(ValidationError, match="Аудиоманифест не найден"):
        load_audio_files(missing)

    missing.write_text("{broken json", encoding="utf-8")
    with pytest.raises(ValidationError, match="Не удалось прочитать аудиоманифест"):
        load_audio_files(missing)


@pytest.mark.parametrize("filename", ["plain.mp3", "../_escape.mp3", "_missing.mp3"])
def test_load_audio_files_rejects_unsafe_or_missing_files(tmp_path: Path, filename: str):
    (tmp_path / "plain.mp3").write_bytes(b"123")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"entries": {"ni-001": {"filename": filename, "sha256": "0" * 64}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="отсутствует или имеет небезопасное имя"):
        load_audio_files(manifest_path)


def test_load_audio_files_rejects_checksum_mismatch(tmp_path: Path):
    mp3 = tmp_path / "_forvo-ni-001.mp3"
    mp3.write_bytes(b"actual-audio")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps({"entries": {"ni-001": {"filename": mp3.name, "sha256": "f" * 64}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValidationError, match="Контрольная сумма аудиофайла"):
        load_audio_files(manifest_path)


@pytest.mark.parametrize("payload", ["[]", '{"entries": null}', '{"entries": {"ni-001": "bad"}}'])
def test_load_audio_files_rejects_non_dict_structures(tmp_path: Path, payload: str):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(payload, encoding="utf-8")
    with pytest.raises(ValidationError):
        load_audio_files(manifest_path)


def test_bootstrap_audio_skips_changed_hanzi_or_pinyin_and_reads_universal_schema(tmp_path: Path):
    from audio import validate_audio_coverage
    from bootstrap_audio import bootstrap_audio
    from build_course import build_course
    from course import read_course_tsv
    from download_audio import reusable_entry

    # 1. Пакет курса с 3 озвучками: затем в новом TSV меняем hanzi у u2 и pinyin у u3.
    cdir = tmp_path / "c1"
    (cdir / "audio").mkdir(parents=True)
    for uid in ("u1", "u2", "u3"):
        (cdir / "audio" / f"{uid}.mp3").write_bytes(b"ID3\x03\x00" + uid.encode("ascii") * 64)
    (cdir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "u1\t你\tni3\tты\taudio/u1.mp3\n"
        "u2\t好\thao3\tхорошо\taudio/u2.mp3\n"
        "u3\t我\two3\tя\taudio/u3.mp3\n",
        encoding="utf-8",
    )
    (cdir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "66666666-6666-4666-8666-666666666661"\n'
        'name = "Тест аудио"\n'
        'version = "1.0.0"\n'
        'deck_root = "Тест аудио [66666666]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )
    pkg = build_course(cdir, tmp_path / "out1")[0]

    updated_tsv = tmp_path / "cards_updated.tsv"
    updated_tsv.write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "u1\t你\tni3\tты\n"
        "u2\t茶\thao3\tчай\n"
        "u3\t我\two4\tя\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "extracted"
    manifest = bootstrap_audio(pkg, updated_tsv, out_dir)
    assert set(manifest["entries"]) == {"u1"}
    assert set(manifest["missing"]) == {"u2", "u3"}
    assert {item["uid"] for item in manifest["mismatched"]} == {"u2", "u3"}
    assert len(list(out_dir.glob("*.mp3"))) == 1

    # 2. Универсальный 11-польный пакет + его родной 5-колоночный cards.tsv (плюс эквивалентная эризация).
    ucourse = tmp_path / "ucourse"
    (ucourse / "audio").mkdir(parents=True)
    (ucourse / "audio" / "zher.mp3").write_bytes(b"ID3\x03\x00" + b"C" * 128)
    (ucourse / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "zher\t这儿\tzhe4r\tздесь\taudio/zher.mp3\n",
        encoding="utf-8",
    )
    (ucourse / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "66666666-6666-4666-8666-666666666666"\n'
        'name = "Чай"\n'
        'version = "1.0.0"\n'
        'deck_root = "Чай [66666666]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )
    upkg = build_course(ucourse, tmp_path / "uout")[0]
    (ucourse / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "zher\t这儿\tzher4\tздесь\taudio/zher.mp3\n",
        encoding="utf-8",
    )
    uextracted = tmp_path / "uextracted"
    umanifest = bootstrap_audio(upkg, ucourse / "cards.tsv", uextracted)
    assert set(umanifest["entries"]) == {"zher"}
    assert not umanifest["mismatched"]

    u_records = read_course_tsv(ucourse / "cards.tsv")
    u_loaded = load_audio_files(uextracted / "manifest.json")
    validate_audio_coverage(u_records, u_loaded)
    entry = dict(umanifest["entries"]["zher"])
    entry["provider"] = "forvo"
    assert reusable_entry(u_records[0], entry, uextracted) is True
