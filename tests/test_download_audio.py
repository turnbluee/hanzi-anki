import hashlib
import json
from pathlib import Path

import pytest

import download_audio
from azure_speech import AZURE_OUTPUT_FORMAT, AZURE_VOICE, AzureSpeechConfig
from validators import CardRecord


def _write_mp3(directory: Path, filename: str, payload: bytes) -> str:
    (directory / filename).write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def _record(uid: str, hanzi: str, pinyin: str, line: int = 2) -> CardRecord:
    return CardRecord(uid, hanzi, pinyin, "тест", "тест", "Урок 1", line)


def test_preserves_forvo_and_mdbg_without_calling_azure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    forvo_hash = _write_mp3(tmp_path, "_forvo-nihao-001.mp3", b"F" * 1500)
    mdbg_hash = _write_mp3(tmp_path, "_mdbg-ni-001.mp3", b"M" * 1500)
    initial_manifest = {
        "sources": ["Forvo human Mandarin pronunciations", "MDBG"],
        "source_urls": ["https://forvo.com/languages/zh/"],
        "forvo_selection_policy": "Mandarin zh",
        "entries": {
            "nihao-001": {
                "filename": "_forvo-nihao-001.mp3",
                "sha256": forvo_hash,
                "hanzi": "你好",
                "pinyin": "ni3hao3",
                "provider": "forvo",
            },
            "ni-001": {
                "filename": "_mdbg-ni-001.mp3",
                "sha256": mdbg_hash,
                "hanzi": "你",
                "pinyin": "ni3",
                "source_label": "MDBG pinyin recording | 你 | ni3",
            },
        },
        "missing": [],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(initial_manifest), encoding="utf-8")

    def fail_synthesize(*_args, **_kwargs):
        raise AssertionError("Azure Speech не должен вызываться для валидных живых записей")

    monkeypatch.setattr(download_audio, "synthesize_word", fail_synthesize)

    records = [_record("nihao-001", "你好", "ni3hao3", 2), _record("ni-001", "你", "ni3", 3)]
    manifest = download_audio.generate_audio(records, config=None, output_dir=tmp_path)

    assert manifest["entries"]["nihao-001"]["provider"] == "forvo"
    assert manifest["entries"]["ni-001"]["filename"] == "_mdbg-ni-001.mp3"
    assert manifest["forvo_selection_policy"] == "Mandarin zh"
    assert "Forvo human Mandarin pronunciations" in manifest["sources"]


def test_force_regenerates_only_azure_and_keeps_human_recordings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    forvo_hash = _write_mp3(tmp_path, "_forvo-nihao-001.mp3", b"F" * 1500)
    azure_hash = _write_mp3(tmp_path, "_azure-hao-001-old.mp3", b"A" * 1500)
    initial_manifest = {
        "sources": ["Forvo human Mandarin pronunciations"],
        "source_urls": ["https://forvo.com/languages/zh/"],
        "entries": {
            "nihao-001": {
                "filename": "_forvo-nihao-001.mp3",
                "sha256": forvo_hash,
                "hanzi": "你好",
                "pinyin": "ni3hao3",
                "provider": "forvo",
            },
            "hao-001": {
                "filename": "_azure-hao-001-old.mp3",
                "sha256": azure_hash,
                "hanzi": "好",
                "pinyin": "hao3",
                "provider": "azure-speech",
                "voice": AZURE_VOICE,
                "output_format": AZURE_OUTPUT_FORMAT,
            },
        },
        "missing": [],
    }
    (tmp_path / "manifest.json").write_text(json.dumps(initial_manifest), encoding="utf-8")

    synthesized: list[tuple[str, str]] = []

    def fake_synthesize(hanzi: str, pinyin: str, _config: AzureSpeechConfig) -> bytes:
        synthesized.append((hanzi, pinyin))
        return b"N" * 1600

    monkeypatch.setattr(download_audio, "synthesize_word", fake_synthesize)
    monkeypatch.setattr(download_audio.time, "sleep", lambda _seconds: None)

    records = [_record("nihao-001", "你好", "ni3hao3", 2), _record("hao-001", "好", "hao3", 3)]
    cfg = AzureSpeechConfig(key="k", region="westeurope")
    manifest = download_audio.generate_audio(records, config=cfg, output_dir=tmp_path, force=True)

    assert synthesized == [("好", "hao3")]
    assert manifest["entries"]["nihao-001"]["provider"] == "forvo"
    assert manifest["entries"]["hao-001"]["provider"] == "azure-speech"
    assert manifest["entries"]["hao-001"]["filename"] != "_azure-hao-001-old.mp3"

    # Explicit overwrite_human replaces the human recording as well.
    synthesized.clear()
    manifest = download_audio.generate_audio(
        records, config=cfg, output_dir=tmp_path, force=True, overwrite_human=True
    )
    assert synthesized == [("你好", "ni3hao3"), ("好", "hao3")]
    assert manifest["entries"]["nihao-001"]["provider"] == "azure-speech"


def test_saves_manifest_incrementally_on_mid_run_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    forvo_hash = _write_mp3(tmp_path, "_forvo-ni-001.mp3", b"F" * 1500)
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "sources": ["Forvo human Mandarin pronunciations"],
                "source_urls": [],
                "entries": {
                    "ni-001": {
                        "filename": "_forvo-ni-001.mp3",
                        "sha256": forvo_hash,
                        "hanzi": "你",
                        "pinyin": "ni3",
                        "provider": "forvo",
                    }
                },
                "missing": [],
            }
        ),
        encoding="utf-8",
    )

    calls = 0

    def flaky_synthesize(hanzi: str, _pinyin: str, _config: AzureSpeechConfig) -> bytes:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("network timeout")
        return (hanzi.encode("utf-8") * 500)[:1500]

    monkeypatch.setattr(download_audio, "synthesize_word", flaky_synthesize)
    monkeypatch.setattr(download_audio.time, "sleep", lambda _seconds: None)

    records = [
        _record("ni-001", "你", "ni3", 2),
        _record("wo-001", "我", "wo3", 3),
        _record("hao-001", "好", "hao3", 4),
    ]
    cfg = AzureSpeechConfig(key="k", region="westeurope")
    with pytest.raises(RuntimeError, match="network timeout"):
        download_audio.generate_audio(records, config=cfg, output_dir=tmp_path)

    saved = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert set(saved["entries"]) == {"ni-001", "wo-001"}
    assert saved["entries"]["ni-001"]["provider"] == "forvo"
    assert saved["entries"]["wo-001"]["provider"] == "azure-speech"


def test_prune_orphan_audio_keeps_manifest_files_and_supports_dry_run(tmp_path: Path):
    keep_hash = _write_mp3(tmp_path, "_forvo-ni-001.mp3", b"K" * 1500)
    orphan = tmp_path / "_old-unused.mp3"
    orphan.write_bytes(b"O" * 1500)
    (tmp_path / "manifest.json").write_text(
        json.dumps(
            {
                "entries": {
                    "ni-001": {
                        "filename": "_forvo-ni-001.mp3",
                        "sha256": keep_hash,
                        "hanzi": "你",
                        "pinyin": "ni3",
                        "provider": "forvo",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    found = download_audio.prune_orphan_audio(tmp_path, dry_run=True)
    assert found == [orphan]
    assert orphan.is_file()

    removed = download_audio.prune_orphan_audio(tmp_path, dry_run=False)
    assert removed == [orphan]
    assert not orphan.exists()
    assert (tmp_path / "_forvo-ni-001.mp3").is_file()


def test_legacy_edge_tts_is_not_classified_as_human_and_dry_run_requires_prune(tmp_path: Path):
    assert download_audio.is_human_entry({"filename": "_forvo-a.mp3", "provider": "forvo"}) is True
    assert download_audio.is_human_entry({"filename": "_mdbg-a.mp3", "match": "single-syllable"}) is True
    assert download_audio.is_human_entry({"filename": "_mm-a.mp3", "match": "exact"}) is True
    assert download_audio.is_human_entry({"filename": "_tts-a.mp3", "match": "tts"}) is False
    assert (
        download_audio.is_human_entry(
            {"filename": "_x.mp3", "source_label": "Microsoft Edge TTS | zh-CN"}
        )
        is False
    )
    assert (
        download_audio.is_human_entry(
            {"filename": "_forvo-a.mp3", "source_label": "Forvo | speaker watts"}
        )
        is True
    )
    from azure_speech import pinyin_to_azure_sapi

    with pytest.raises(ValueError):
        pinyin_to_azure_sapi("'ni3")

    assert download_audio.main(["--dry-run", "--output-dir", str(tmp_path)]) == 1


def test_audio_status_report_and_bootstrap_audio_from_apkg(tmp_path: Path):
    from audio import load_audio_files
    from bootstrap_audio import bootstrap_audio
    from build_course import build_course

    audio_src = tmp_path / "src_audio"
    audio_src.mkdir()
    mp3_forvo = audio_src / "_forvo-ni-001-aaaa.mp3"
    mp3_forvo.write_bytes(b"ID3" + b"F" * 1500)
    mp3_tts = audio_src / "_tts-wo-001-bbbb.mp3"
    mp3_tts.write_bytes(b"ID3" + b"T" * 1500)
    manifest = {
        "entries": {
            "ni-001": {
                "filename": mp3_forvo.name,
                "sha256": hashlib.sha256(mp3_forvo.read_bytes()).hexdigest(),
                "hanzi": "你",
                "pinyin": "ni3",
                "provider": "forvo",
            },
            "wo-001": {
                "filename": mp3_tts.name,
                "sha256": hashlib.sha256(mp3_tts.read_bytes()).hexdigest(),
                "hanzi": "我",
                "pinyin": "wo3",
                "match": "tts",
            },
        }
    }
    manifest_path = audio_src / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    records = [_record("ni-001", "你", "ni3", 2), _record("wo-001", "我", "wo3", 3), _record("hao-001", "好", "hao3", 4)]
    report = download_audio.audio_status_report(records, audio_src)
    assert "Всего слов: 3" in report
    assert "Живые записи: 1" in report
    assert "Синтез (TTS): 1" in report
    assert "Нет озвучки: 1" in report

    cdir = tmp_path / "sample_course"
    cdir.mkdir()
    cards_tsv = cdir / "cards.tsv"
    cards_tsv.write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "ni-001\t你\tni3\tты\n"
        "wo-001\t我\two3\tя\n",
        encoding="utf-8",
    )
    (cdir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "77777777-7777-4777-8777-777777777771"\n'
        'name = "Sample"\n'
        'version = "1.0.0"\n'
        'deck_root = "Sample [77777777]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )
    apkg = build_course(cdir, tmp_path / "out", audio_manifest=manifest_path)[0]

    extracted_dir = tmp_path / "extracted_audio"
    extracted = bootstrap_audio(apkg, cards_tsv, extracted_dir)
    assert set(extracted["entries"]) == {"ni-001", "wo-001"}
    assert download_audio.is_human_entry(extracted["entries"]["ni-001"]) is True
    assert download_audio.is_human_entry(extracted["entries"]["wo-001"]) is False
    loaded = load_audio_files(extracted_dir / "manifest.json")
    assert set(loaded) == {"ni-001", "wo-001"}


def test_bootstrap_audio_preserves_azure_reusability(tmp_path: Path):
    from bootstrap_audio import bootstrap_audio
    from build_course import build_course

    audio_src = tmp_path / "src_audio"
    audio_src.mkdir()
    mp3_azure = audio_src / "_azure-hao-001-cccc.mp3"
    mp3_azure.write_bytes(b"ID3" + b"A" * 1500)
    manifest_path = audio_src / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "entries": {
                    "hao-001": {
                        "filename": mp3_azure.name,
                        "sha256": hashlib.sha256(mp3_azure.read_bytes()).hexdigest(),
                        "hanzi": "好",
                        "pinyin": "hao3",
                        "provider": "azure-speech",
                        "voice": AZURE_VOICE,
                        "output_format": AZURE_OUTPUT_FORMAT,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    record = _record("hao-001", "好", "hao3", 2)
    cdir = tmp_path / "azure_course"
    cdir.mkdir()
    cards_tsv = cdir / "cards.tsv"
    cards_tsv.write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "hao-001\t好\thao3\tхороший\n",
        encoding="utf-8",
    )
    (cdir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "77777777-7777-4777-8777-777777777772"\n'
        'name = "Azure"\n'
        'version = "1.0.0"\n'
        'deck_root = "Azure [77777777]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )
    apkg = build_course(cdir, tmp_path / "out", audio_manifest=manifest_path)[0]

    extracted_dir = tmp_path / "extracted_audio"
    extracted = bootstrap_audio(apkg, cards_tsv, extracted_dir)
    entry = extracted["entries"]["hao-001"]
    assert entry["voice"] == AZURE_VOICE
    assert entry["output_format"] == AZURE_OUTPUT_FORMAT
    assert download_audio.reusable_entry(record, entry, extracted_dir) is True
