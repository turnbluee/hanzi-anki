"""Интеграционные проверки настоящим импортёром Anki (необязательная зависимость)."""

from __future__ import annotations

import pytest

pytest.importorskip("anki")

from anki import import_export_pb2 as anki_pb
from anki.collection import (
    Collection,
    ImportAnkiPackageOptions,
    ImportAnkiPackageRequest,
)

from build_course import build_course, init_course
from build_deck import ROOT, UNIVERSAL_FIELDS
from course import course_model_id, course_model_name, load_course_config

IF_NEWER = anki_pb.ImportAnkiPackageUpdateCondition.IMPORT_ANKI_PACKAGE_UPDATE_CONDITION_IF_NEWER


@pytest.fixture
def collection(tmp_path):
    col = Collection(str(tmp_path / "collection.anki2"))
    yield col
    col.close()


def import_package(col, path, *, update_notes=IF_NEWER, update_notetypes=IF_NEWER):
    return col.import_anki_package(ImportAnkiPackageRequest(
        package_path=str(path),
        options=ImportAnkiPackageOptions(
            update_notes=update_notes,
            update_notetypes=update_notetypes,
        ),
    ))


def shift_collection_timestamps(col, delta_seconds: int):
    """Сдвинуть mod заметок и mtime_secs моделей (со сбросом кэша Rust-бэкенда Anki)."""
    col.db.execute("update notes set mod = mod + ?", delta_seconds)
    col.db.execute("update notetypes set mtime_secs = mtime_secs + ?", delta_seconds)
    col.close()
    col.reopen()


def identities_and_schedule(col):
    return col.db.all(
        "select n.guid, c.ord, c.id, c.nid, c.type, c.queue, c.due, c.ivl, "
        "c.factor, c.reps, c.lapses, c.left, c.odue, c.odid, c.flags, c.data "
        "from cards c join notes n on n.id=c.nid order by n.guid, c.ord"
    )


def assert_clean_media(col, *, allow_unused=False):
    report = col.media.check()
    assert not report.missing, f"Пропущенные медиафайлы: {report.missing}"
    if not allow_unused:
        assert not report.unused, f"Лишние медиафайлы: {report.unused}"


def test_starter_import_and_idempotent_reimport(collection, tmp_path):
    starter_dir = ROOT / "examples" / "starter"
    config = load_course_config(starter_dir)
    pkg = build_course(starter_dir, tmp_path / "out", strict=True)[0]

    import_package(collection, pkg)
    assert collection.note_count() == 6
    assert collection.card_count() == 12
    notetype = collection.models.get(course_model_id(config))
    assert notetype is not None
    assert notetype["name"] == course_model_name(config)
    assert [field["name"] for field in notetype["flds"]] == list(UNIVERSAL_FIELDS)
    assert [tmpl["ord"] for tmpl in notetype["tmpls"]] == [0, 1]
    assert_clean_media(collection)

    for idx, cid in enumerate(collection.find_cards('"UID:hello"')):
        card = collection.get_card(cid)
        card.type = card.queue = 2
        card.reps = 7
        card.ivl = 16
        card.due = 250 + idx
        collection.update_card(card)

    before = identities_and_schedule(collection)
    shift_collection_timestamps(collection, -60)
    import_package(collection, pkg)
    assert identities_and_schedule(collection) == before
    assert_clean_media(collection)


def test_multiple_courses_with_same_uid_coexist_and_update_independently(collection, tmp_path):
    starter_pkg = build_course(ROOT / "examples" / "starter", tmp_path / "starter-out", strict=True)[0]
    import_package(collection, starter_pkg)

    course_a = tmp_path / "course-a"
    (course_a / "audio").mkdir(parents=True)
    (course_a / "audio" / "voice.mp3").write_bytes(b"ID3\x03\x00" + b"A" * 512)
    (course_a / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "hello\t你好\tni3hao3\tпривет (курс A)\taudio/voice.mp3\n"
        "tea\t茶\tcha2\tчай\t\n",
        encoding="utf-8",
    )
    (course_a / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "Курс A"\n'
        'version = "1.0.0"\n'
        'deck_root = "Курс A [11111111]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )

    course_b = tmp_path / "course-b"
    (course_b / "audio").mkdir(parents=True)
    (course_b / "audio" / "voice.mp3").write_bytes(b"ID3\x03\x00" + b"B" * 512)
    (course_b / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "hello\t你好\tni3hao3\tпривет (курс B)\taudio/voice.mp3\n"
        "tea\t茶\tcha2\tчай (курс B)\t\n",
        encoding="utf-8",
    )
    (course_b / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "22222222-2222-4222-8222-222222222222"\n'
        'name = "Курс B"\n'
        'version = "1.0.0"\n'
        'deck_root = "Курс B [22222222]"\n'
        'source = "cards.tsv"\n'
        'directions = ["translation"]\n',
        encoding="utf-8",
    )

    apkg_a_v1 = build_course(course_a, tmp_path / "out-a-v1")[0]
    apkg_b = build_course(course_b, tmp_path / "out-b")[0]
    import_package(collection, apkg_a_v1)
    import_package(collection, apkg_b)

    assert collection.note_count() == 6 + 2 + 2
    assert collection.card_count() == 12 + 4 + 2
    assert_clean_media(collection)
    deck_names = {d.name for d in collection.decks.all_names_and_ids()}
    assert "Курс B [22222222]::Перевод" in deck_names
    assert "Курс B [22222222]::Письмо" not in deck_names

    starter_cids = collection.find_cards('deck:"Стартовый курс китайского [38a0a13c]::Письмо" "UID:hello"')
    a_cids = collection.find_cards('deck:"Курс A [11111111]" "UID:hello"')
    b_cids = collection.find_cards('deck:"Курс B [22222222]"')
    assert len(starter_cids) == 1
    assert len(a_cids) == 2
    assert len(b_cids) == 2

    for idx, cid in enumerate([*starter_cids, *a_cids]):
        card = collection.get_card(cid)
        card.type = card.queue = 2
        card.reps = 5
        card.ivl = 12
        card.factor = 2500
        card.due = 300 + idx
        collection.update_card(card)
        collection.db.execute(
            "insert into revlog values (?, ?, -1, 3, 12, 5, 2500, 900, 1)",
            1700002000000 + idx, cid,
        )

    before_others = collection.db.all(
        "select n.guid, c.ord, c.ivl, c.reps, c.due, d.name "
        "from cards c join notes n on n.id=c.nid join decks d on d.id=c.did "
        "where d.name like 'Стартовый курс%' or d.name like 'Курс B%' "
        "order by n.guid, c.ord"
    )
    before_a_nihao = collection.db.all(
        "select n.guid, c.ord, c.ivl, c.reps, c.due "
        "from cards c join notes n on n.id=c.nid "
        "where c.id in (?, ?) order by c.ord",
        a_cids[0],
        a_cids[1],
    )
    before_reviews = collection.db.all("select * from revlog order by id")

    shift_collection_timestamps(collection, -60)

    (course_a / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "hello\t你好\tni3hao3\tпривет (обновлено)\taudio/voice.mp3\n"
        "tea\t茶\tcha2\tчай\t\n"
        "hao\t好\thao3\tхороший\t\n",
        encoding="utf-8",
    )
    (course_a / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "Курс A"\n'
        'version = "1.1.0"\n'
        'deck_root = "Курс A [11111111]"\n'
        'source = "cards.tsv"\n',
        encoding="utf-8",
    )
    apkg_a_v2 = build_course(course_a, tmp_path / "out-a-v2")[0]
    import_package(collection, apkg_a_v2)

    assert collection.note_count() == 6 + 3 + 2
    assert collection.card_count() == 12 + 6 + 2
    after_others = collection.db.all(
        "select n.guid, c.ord, c.ivl, c.reps, c.due, d.name "
        "from cards c join notes n on n.id=c.nid join decks d on d.id=c.did "
        "where d.name like 'Стартовый курс%' or d.name like 'Курс B%' "
        "order by n.guid, c.ord"
    )
    assert after_others == before_others
    after_a_nihao = collection.db.all(
        "select n.guid, c.ord, c.ivl, c.reps, c.due "
        "from cards c join notes n on n.id=c.nid "
        "where c.id in (?, ?) order by c.ord",
        a_cids[0],
        a_cids[1],
    )
    assert after_a_nihao == before_a_nihao
    assert collection.db.all("select * from revlog order by id") == before_reviews
    updated_note = collection.get_card(a_cids[0]).note()
    assert updated_note["Russian"] == "привет (обновлено)"
    assert "колода v1.1.0" in updated_note.note_type()["tmpls"][0]["afmt"]
    b_note = collection.get_card(b_cids[0]).note()
    assert "колода v1.0.0" in b_note.note_type()["tmpls"][0]["afmt"]
    assert_clean_media(collection, allow_unused=True)


def test_old_group_package_in_if_newer_mode_does_not_downgrade_full_course(collection, tmp_path):
    course = tmp_path / "course-downgrade"
    course.mkdir()
    (course / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "u1\t茶\tcha2\tчай (v1)\tУрок 1\n"
        "u2\t你\tni3\tты (v1)\tУрок 2\n",
        encoding="utf-8",
    )
    (course / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "33333333-3333-4333-8333-333333333333"\n'
        'name = "Курс обновления"\n'
        'version = "1.0.0"\n'
        'deck_root = "Курс обновления [33333333]"\n'
        'source = "cards.tsv"\n'
        '[layout]\ngroup_subdecks = true\ngroup_packages = true\n',
        encoding="utf-8",
    )
    v1_outputs = build_course(course, tmp_path / "out-v1")
    old_group_pkg = next(p for p in v1_outputs if p.name != "course-downgrade.apkg" and p.name.endswith("-1.apkg"))

    (course / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "u1\t茶\tcha2\tчай (v2)\tУрок 1\n"
        "u2\t你\tni3\tты (v2)\tУрок 2\n",
        encoding="utf-8",
    )
    (course / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "33333333-3333-4333-8333-333333333333"\n'
        'name = "Курс обновления"\n'
        'version = "2.0.0"\n'
        'deck_root = "Курс обновления [33333333]"\n'
        'source = "cards.tsv"\n'
        '[layout]\ngroup_subdecks = true\ngroup_packages = true\n',
        encoding="utf-8",
    )
    v2_full = next(p for p in build_course(course, tmp_path / "out-v2") if p.name == "course-downgrade.apkg")

    import_package(collection, v2_full, update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    shift_collection_timestamps(collection, 120)

    import_package(collection, old_group_pkg, update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    cids = collection.find_cards('"UID:u1"')
    note = collection.get_card(cids[0]).note()
    assert note["Russian"] == "чай (v2)"
    assert "колода v2.0.0" in note.note_type()["tmpls"][0]["afmt"]


def test_adding_direction_to_existing_universal_course_preserves_progress(collection, tmp_path):
    course = tmp_path / "course-dir"
    course.mkdir()
    (course / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "tea\t茶\tcha2\tчай\n",
        encoding="utf-8",
    )
    (course / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "44444444-4444-4444-8444-444444444444"\n'
        'name = "Направления"\n'
        'version = "1.0.0"\n'
        'deck_root = "Направления [44444444]"\n'
        'source = "cards.tsv"\n'
        'directions = ["translation"]\n',
        encoding="utf-8",
    )
    v1 = build_course(course, tmp_path / "v1")[0]
    import_package(collection, v1, update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    assert collection.note_count() == 1
    assert collection.card_count() == 1

    tr_cid = collection.find_cards('"UID:tea"')[0]
    card = collection.get_card(tr_cid)
    assert card.ord == 1
    card.type = card.queue = 2
    card.reps = 6
    card.ivl = 14
    card.due = 400
    collection.update_card(card)
    shift_collection_timestamps(collection, -60)

    (course / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "44444444-4444-4444-8444-444444444444"\n'
        'name = "Направления"\n'
        'version = "1.1.0"\n'
        'deck_root = "Направления [44444444]"\n'
        'source = "cards.tsv"\n'
        'directions = ["writing", "translation"]\n',
        encoding="utf-8",
    )
    v2 = build_course(course, tmp_path / "v2")[0]
    import_package(collection, v2, update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    assert collection.note_count() == 1
    assert collection.card_count() == 2
    updated_tr = collection.get_card(tr_cid)
    assert updated_tr.ord == 1
    assert updated_tr.reps == 6
    assert updated_tr.ivl == 14
    assert updated_tr.due == 400
    assert_clean_media(collection, allow_unused=True)


def test_mixed_group_with_skipped_writing_target_and_group_package_import(collection, tmp_path):
    course = tmp_path / "mixed-course"
    course.mkdir()
    (course / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\twriting_target\tgroup\n"
        "tea\t茶\tcha2\tчай\t\tБаза\n"
        "rare\t龘\tda2\tдраконы\t-\tБаза\n"
        "ni\t你\tni3\tты\t\tДиалог\n",
        encoding="utf-8",
    )
    (course / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "55555555-5555-4555-8555-555555555555"\n'
        'name = "Смешанный"\n'
        'version = "1.0.0"\n'
        'deck_root = "Смешанный [55555555]"\n'
        'source = "cards.tsv"\n'
        '[layout]\ngroup_subdecks = true\ngroup_packages = true\n',
        encoding="utf-8",
    )
    outputs = build_course(course, tmp_path / "out")
    full_pkg = next(p for p in outputs if p.name == "mixed-course.apkg")
    group_pkgs = sorted(p for p in outputs if p != full_pkg)
    assert len(group_pkgs) == 2

    import_package(collection, group_pkgs[0], update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    assert collection.note_count() == 2
    assert collection.card_count() == 3

    import_package(collection, full_pkg, update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    import_package(collection, group_pkgs[0], update_notes=IF_NEWER, update_notetypes=IF_NEWER)
    assert collection.note_count() == 3
    assert collection.card_count() == 5
    assert_clean_media(collection)

    rows = {
        (flds.split("\x1f")[0], ord_): collection.decks.name(did)
        for flds, ord_, did in collection.db.all(
            "select n.flds, c.ord, c.did from cards c join notes n on n.id=c.nid"
        )
    }
    assert rows == {
        ("tea", 0): "Смешанный [55555555]::Письмо::База",
        ("tea", 1): "Смешанный [55555555]::Перевод::База",
        ("rare", 1): "Смешанный [55555555]::Перевод::База",
        ("ni", 0): "Смешанный [55555555]::Письмо::Диалог",
        ("ni", 1): "Смешанный [55555555]::Перевод::Диалог",
    }


def test_two_init_courses_import_cleanly_alongside_starter(collection, tmp_path):
    starter_pkg = build_course(ROOT / "examples" / "starter", tmp_path / "starter-out", strict=True)[0]
    import_package(collection, starter_pkg)
    c1 = init_course(tmp_path / "first", name="Китайский с нуля")
    c2 = init_course(tmp_path / "second", name="Китайский с нуля")
    pkg1 = build_course(c1, tmp_path / "out1")[0]
    pkg2 = build_course(c2, tmp_path / "out2")[0]
    import_package(collection, pkg1)
    import_package(collection, pkg2)
    assert collection.note_count() == 6 + 3 + 3
    assert collection.card_count() == 12 + 6 + 6
    assert_clean_media(collection)
