"""Тесты сборки курсов и общих инвариантов пакетов .apkg."""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import zipfile
from pathlib import Path

import pytest

from audio import AudioFile, validate_audio_coverage
from build_assets import build_assets
from build_course import build_course
from build_deck import (
    ROOT,
    UNIVERSAL_FIELDS,
    build_package,
    create_deck,
    create_model,
    stable_guid,
)
from course import (
    course_deck_id,
    course_model_id,
    course_model_name,
    load_course_config,
)
from validators import CardRecord, ValidationError


def fake_record(hanzi: str, line: int = 2) -> CardRecord:
    return CardRecord("uid", hanzi, "ni3", "тест", "тест", "", line)


def _create_grouped_course(tmp_path: Path) -> Path:
    course_dir = tmp_path / "grouped-course"
    (course_dir / "audio").mkdir(parents=True)
    for name in ("ni.mp3", "hao.mp3", "cha.mp3"):
        (course_dir / "audio" / name).write_bytes(b"ID3\x03\x00" + name.encode("ascii") * 64)
    (course_dir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tkind\twriting_target\tgroup\taudio\n"
        "ni-001\t你\tni3\tты\tword\t\tСлова::Урок 1\taudio/ni.mp3\n"
        "hao-001\t好\thao3\tхороший\tword\t\tСлова::Урок 1\taudio/hao.mp3\n"
        "cha-002\t茶\tcha2\tчай\tword\t\tСлова::Урок 2\taudio/cha.mp3\n"
        "rad-ren\t人 / 亻\tren2\tчеловек\tradical\t人\tКлючи::Урок 1\t\n",
        encoding="utf-8",
    )
    (course_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "66666666-6666-4666-8666-666666666666"\n'
        'name = "Учебный курс"\n'
        'version = "1.2.3"\n'
        'deck_root = "Учебный курс"\n'
        'source = "cards.tsv"\n'
        'package_name = "demo-full"\n'
        '[layout]\n'
        'group_subdecks = true\n'
        'group_packages = true\n'
        '[layout.package_names]\n'
        '"Слова::Урок 1" = "demo-lesson-01"\n'
        '"Слова::Урок 2" = "demo-lesson-02"\n'
        '"Ключи::Урок 1" = "demo-radicals-01"\n',
        encoding="utf-8",
    )
    return course_dir


def test_stable_genanki_guid():
    ns = "7b9e6c14-3f2a-4c8d-9b5e-1a4d7c2e8f01"
    assert stable_guid("zhidao-001", namespace=ns) == stable_guid("zhidao-001", namespace=ns)
    assert stable_guid("zhidao-001", namespace=ns) != stable_guid("ni-001", namespace=ns)


def test_model_has_exactly_two_card_types_and_universal_fields():
    config = load_course_config(ROOT / "examples" / "starter")
    model = create_model(None, course=config)
    assert model.model_id == course_model_id(config)
    assert model.name == course_model_name(config)
    assert [f["name"] for f in model.fields] == list(UNIVERSAL_FIELDS)
    assert len(model.templates) == 2
    assert [item["name"] for item in model.templates] == ["Russian → Chinese", "Chinese → Russian"]


def test_deck_version_is_shown_on_every_back_template():
    config = load_course_config(ROOT / "examples" / "starter")
    model = create_model(None, course=config)
    assert re.fullmatch(r"\d+\.\d+\.\d+", config.version)
    for item in model.templates:
        assert f"колода v{config.version}" in item["afmt"]
        assert "__DECK_VERSION__" not in item["qfmt"] + item["afmt"]


def test_asset_generation_contains_only_requested_hanzi(tmp_path: Path):
    data_package = tmp_path / "data-package"
    output = tmp_path / "generated"
    data_package.mkdir()
    for char in "你好没":
        (data_package / f"{char}.json").write_text(json.dumps({"character": char}), encoding="utf-8")
    writer = tmp_path / "writer.js"
    writer.write_text("window.HanziWriter = {};", encoding="utf-8")
    card = tmp_path / "card.js"
    card.write_text("window.ChineseCards = {};", encoding="utf-8")

    outputs = build_assets([fake_record("你 A好!")], output, data_package, writer, card)
    generated = next(output.glob("_hanzi-data-*.js")).read_text(encoding="utf-8")
    assert '"你"' in generated and '"好"' in generated
    assert '"没"' not in generated
    assert all(path.name.startswith("_") for path in outputs)
    assert not any(path.is_symlink() for path in outputs)


def test_missing_hanzi_data_has_useful_error(tmp_path: Path):
    writer = tmp_path / "writer.js"
    writer.write_text("writer", encoding="utf-8")
    with pytest.raises(ValidationError, match=r"Строка 17.*Hanzi.*龘.*отсутствует"):
        build_assets([fake_record("龘", 17)], tmp_path / "out", tmp_path / "data", writer)


def test_grouped_packages_are_built_with_expected_routing_and_due_order(tmp_path: Path):
    course_dir = _create_grouped_course(tmp_path)
    outputs = build_course(
        course_dir,
        tmp_path / "out",
        assets_dir=tmp_path / "assets",
        strict=True,
    )
    assert {path.name for path in outputs} == {
        "demo-full.apkg",
        "demo-lesson-01.apkg",
        "demo-lesson-02.apkg",
        "demo-radicals-01.apkg",
    }
    assert all(path.stat().st_size > 1000 for path in outputs)

    with zipfile.ZipFile(tmp_path / "out" / "demo-full.apkg") as package:
        collection = tmp_path / "collection.anki2"
        collection.write_bytes(package.read("collection.anki2"))
    with contextlib.closing(sqlite3.connect(collection)) as db:
        decks = json.loads(db.execute("select decks from col").fetchone()[0])
        used = {did for (did,) in db.execute("select distinct did from cards")}
        deck_names = {decks[str(did)]["name"] for did in used}
        assert len(deck_names) == 6
        assert all(
            name.startswith(("Учебный курс::Письмо::", "Учебный курс::Перевод::"))
            for name in deck_names
        )
        assert db.execute("select count(*) from notes").fetchone()[0] == 4
        assert db.execute("select ord, count(*) from cards group by ord").fetchall() == [(0, 4), (1, 4)]
        for did, ordinal, count in db.execute("select did, ord, count(*) from cards group by did, ord"):
            assert ordinal == (1 if "::Перевод::" in decks[str(did)]["name"] else 0)
            assert count > 0

        config = load_course_config(course_dir)
        lesson1_did = course_deck_id(config, "writing", "Слова::Урок 1")
        lesson1_dues = [
            due
            for (due,) in db.execute(
                "select due from cards where did=? order by due", (lesson1_did,)
            )
        ]
        assert lesson1_dues == [1, 2]


def test_every_package_references_its_media_and_shares_hanzi_data(tmp_path: Path):
    course_dir = _create_grouped_course(tmp_path)
    outputs = build_course(
        course_dir,
        tmp_path / "out",
        assets_dir=tmp_path / "assets",
        strict=True,
    )
    data_names = set()
    for output in outputs:
        with zipfile.ZipFile(output) as package:
            media = set(json.loads(package.read("media")).values())
            collection = tmp_path / f"{output.stem}.anki2"
            collection.write_bytes(package.read("collection.anki2"))
        with contextlib.closing(sqlite3.connect(collection)) as db:
            models = json.loads(db.execute("select models from col").fetchone()[0])
            fields = "\n".join(value for (value,) in db.execute("select flds from notes"))
            decks = json.loads(db.execute("select decks from col").fetchone()[0])
            for did, ordinal in db.execute("select distinct did, ord from cards"):
                branch = "Учебный курс::Письмо::" if ordinal == 0 else "Учебный курс::Перевод::"
                assert decks[str(did)]["name"].startswith(branch)
            assert db.execute("select count(*) from cards").fetchone()[0] == 2 * db.execute("select count(*) from notes").fetchone()[0]
        templates = "".join(t["qfmt"] + t["afmt"] for m in models.values() for t in m["tmpls"])
        referenced = set(re.findall(r'(?:data-)?src="([^"]+)"', templates)) | set(
            re.findall(r'<audio[^>]+src="([^"]+)"', fields)
        )
        assert referenced == media, output.name
        assert "[sound:" not in fields
        assert "autoplay" not in fields.lower()
        assert "<audio controls" not in fields
        data_names |= {name for name in media if name.startswith("_hanzi-data-")}
    assert len(data_names) == 1


def test_html_special_characters_in_fields_are_escaped(tmp_path: Path):
    config = load_course_config(ROOT / "examples" / "starter")
    audio_path = tmp_path / "_forvo-test.mp3"
    audio_path.write_bytes(b"0" * 100)
    record = CardRecord(
        "u&1",
        "你",
        "ni3",
        "a < b & c > d",
        "a < b|c > d",
        "<script>alert(1)</script> & note",
        2,
        context="контекст <1> & 2",
    )
    deck = create_deck(
        [record],
        course_deck_id(config, "writing"),
        f"{config.deck_root}::Письмо",
        create_model(None, course=config),
        audio_files={"u&1": AudioFile("u&1", audio_path)},
        translation_deck_id=course_deck_id(config, "translation"),
        course=config,
    )
    fields = deck.notes[0].fields
    assert fields[0] == "u&amp;1"
    assert fields[5] == "a &lt; b &amp; c &gt; d"
    assert fields[6] == "a &lt; b &amp; c &gt; d|a &lt; b|c &gt; d"
    assert fields[7] == "контекст &lt;1&gt; &amp; 2"
    assert fields[8] == "&lt;script&gt;alert(1)&lt;/script&gt; &amp; note"
    assert '<audio preload="none" src="_forvo-test.mp3"></audio>' in fields[9]


def test_create_model_rejects_unresolved_template_media(tmp_path: Path):
    config = load_course_config(ROOT / "examples" / "starter")
    with pytest.raises(RuntimeError, match="не подставлены медиафайлы"):
        create_model([tmp_path / "_card-0123456789.js"], course=config)


def test_build_package_rejects_empty_and_duplicate_uids(tmp_path: Path):
    config = load_course_config(ROOT / "examples" / "starter")
    w_id = course_deck_id(config, "writing")
    t_id = course_deck_id(config, "translation")

    with pytest.raises(ValidationError, match="без записей"):
        build_package(
            [([], w_id, f"{config.deck_root}::Письмо")],
            tmp_path / "empty.apkg",
            translation_decks={w_id: (t_id, f"{config.deck_root}::Перевод")},
            assets_dir=tmp_path / "assets",
            course=config,
        )

    rec = fake_record("你")
    with pytest.raises(ValidationError, match="несколько наборов"):
        build_package(
            [([rec], w_id, f"{config.deck_root}::Письмо"), ([rec], w_id + 1, f"{config.deck_root}::Письмо::2")],
            tmp_path / "dup.apkg",
            translation_decks={
                w_id: (t_id, f"{config.deck_root}::Перевод"),
                w_id + 1: (t_id + 1, f"{config.deck_root}::Перевод::2"),
            },
            assets_dir=tmp_path / "assets",
            course=config,
        )


def test_validate_audio_coverage_rejects_mismatched_hanzi_or_pinyin(tmp_path: Path):
    mp3 = tmp_path / "_forvo-ni.mp3"
    mp3.write_bytes(b"ID3" + b"\x00" * 100)
    record = fake_record("你")

    validate_audio_coverage([record], {"uid": AudioFile("uid", mp3, "你", "ni3")})
    with pytest.raises(ValidationError, match="не соответствует текущим hanzi/pinyin"):
        validate_audio_coverage([record], {"uid": AudioFile("uid", mp3, "你", "ni4")})
    with pytest.raises(ValidationError, match="не соответствует текущим hanzi/pinyin"):
        validate_audio_coverage([record], {"uid": AudioFile("uid", mp3, "好", "ni3")})
