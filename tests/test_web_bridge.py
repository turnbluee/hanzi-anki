"""Тесты Python-моста веб-студии (hanzi_anki.web_bridge)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from hanzi_anki.web_bridge import (
    build_project,
    check_project,
    export_project_zip,
    import_project_zip,
)
from validators import ValidationError


def _sample_project(*, group_packages: bool = False, strict: bool = False) -> dict:
    return {
        "course_id": "99999999-9999-4999-8999-999999999999",
        "name": "Студийный курс",
        "version": "1.0.0",
        "deck_root": "Студийный курс [99999999]",
        "directions": ["writing", "translation"],
        "layout": {
            "group_subdecks": True,
            "group_packages": group_packages,
        },
        "validation": {"require_audio": False, "error_codes": []},
        "strict": strict,
        "rows": [
            {
                "uid": "tea",
                "hanzi": "茶",
                "pinyin": "cha2",
                "russian": "чай",
                "kind": "word",
                "writing_target": "",
                "pinyin_accepted": "",
                "russian_accepted": "чайный лист",
                "context": "",
                "notes": "Напиток",
                "group": "Урок 1",
                "audio": "audio/tea.mp3",
            },
            {
                "uid": "hello",
                "hanzi": "你好",
                "pinyin": "ni3hao3",
                "russian": "привет",
                "kind": "word",
                "writing_target": "",
                "pinyin_accepted": "",
                "russian_accepted": "",
                "context": "",
                "notes": "",
                "group": "Урок 2",
                "audio": "",
            },
        ],
    }


def test_web_bridge_check_build_and_zip_roundtrip():
    proj = _sample_project()
    audio = {"audio/tea.mp3": b"ID3\x03\x00" + b"A" * 256}

    report = json.loads(check_project(json.dumps(proj), audio_files=audio))
    assert report["ok"] is True
    assert report["summary"] == {"records": 2, "errors": 0, "warnings": 0}

    meta_json, apkg_bytes = build_project(json.dumps(proj), audio_files=audio)
    meta = json.loads(meta_json)
    assert meta["filename"].endswith(".apkg")
    assert len(meta["packages"]) == 1
    assert len(apkg_bytes) > 20_000

    # Проверяем, что MP3 реально попал внутрь .apkg
    import io

    with zipfile.ZipFile(io.BytesIO(apkg_bytes)) as zf:
        media = set(json.loads(zf.read("media")).values())
        assert any(name.startswith("_audio-") and name.endswith(".mp3") for name in media)

    # Round-trip через CLI-совместимый ZIP-проект
    zip_meta_json, zip_bytes = export_project_zip(json.dumps(proj), audio_files=audio)
    zip_meta = json.loads(zip_meta_json)
    assert zip_meta["filename"].endswith("-project.zip")

    loaded_json, loaded_audio, loaded_font = import_project_zip(zip_bytes)
    loaded = json.loads(loaded_json)
    assert loaded["course_id"] == proj["course_id"]
    assert loaded["name"] == proj["name"]
    assert len(loaded["rows"]) == 2
    assert loaded["rows"][0]["audio"] == "audio/tea.mp3"
    assert loaded_audio == audio
    assert loaded_font is None


def test_web_bridge_group_packages_returns_zip():
    proj = _sample_project(group_packages=True)
    audio = {"audio/tea.mp3": b"ID3\x03\x00" + b"B" * 256}
    meta_json, zip_bytes = build_project(json.dumps(proj), audio_files=audio)
    meta = json.loads(meta_json)
    assert meta["filename"].endswith("-decks.zip")
    assert len(meta["packages"]) == 3

    import io

    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        assert sorted(zf.namelist()) == sorted(meta["packages"])


def test_web_bridge_check_reports_pinyin_and_ambiguity_errors():
    proj = _sample_project(strict=True)
    proj["rows"][0]["pinyin"] = "cha5"  # запрещённый тон 5
    report = json.loads(check_project(json.dumps(proj)))
    assert report["ok"] is False
    assert report["errors"]
    assert report["errors"][0]["line"] == 2


def test_web_bridge_rejects_unsafe_zip_paths(tmp_path: Path):
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../evil.txt", "nope")
    with pytest.raises(ValidationError, match="Небезопасный путь"):
        import_project_zip(bad_zip.read_bytes())


def test_web_bridge_subsets_font_on_build():
    import io

    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    chars = "茶你好猫狗书水"
    fb = FontBuilder(1000, isTTF=True)
    glyph_order = [".notdef"] + [f"uni{ord(c):04X}" for c in chars]
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap({ord(c): f"uni{ord(c):04X}" for c in chars})
    empty_glyph = TTGlyphPen(None).glyph()
    fb.setupGlyf({name: empty_glyph for name in glyph_order})
    fb.setupHorizontalMetrics({name: (1000, 0) for name in glyph_order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "TestKaiTi", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    raw_buf = io.BytesIO()
    fb.save(raw_buf)

    proj = _sample_project()
    meta_json, apkg_bytes = build_project(
        json.dumps(proj),
        audio_files={"audio/tea.mp3": b"ID3\x03\x00" + b"A" * 256},
        font_file=("TestKaiTi.ttf", raw_buf.getvalue()),
    )
    meta = json.loads(meta_json)
    assert meta["filename"].endswith(".apkg")
    with zipfile.ZipFile(io.BytesIO(apkg_bytes)) as zf:
        media = json.loads(zf.read("media"))
        font_key = next(k for k, v in media.items() if v.startswith("_handwriting-"))
        with TTFont(io.BytesIO(zf.read(font_key))) as sub_font:
            cmap = sub_font.getBestCmap()
            assert ord("茶") in cmap and ord("你") in cmap and ord("好") in cmap
            # Лишние символы (猫, 狗, 书, 水) должны быть вырезаны при subsetting!
            assert ord("猫") not in cmap and ord("水") not in cmap
