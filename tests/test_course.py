"""Тесты универсального формата курсов (course.toml + cards.tsv) и CLI hanzi-anki."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

from build_assets import ROOT, StrokeDataStore, build_assets
from build_course import build_course, check_course_path, init_course
from build_course import main as course_main
from build_deck import UNIVERSAL_FIELDS
from course import (
    load_course,
    load_course_config,
)
from validators import CardRecord, ValidationError


def _write_minimal_woff2(path: Path, chars: str = "你茶") -> Path:
    """Создать минимальный валидный WOFF2-шрифт, покрывающий заданные символы."""
    fb = FontBuilder(1000, isTTF=True)
    glyph_order = [".notdef"] + [f"uni{ord(c):04X}" for c in chars]
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap({ord(c): f"uni{ord(c):04X}" for c in chars})
    pen = TTGlyphPen(None)
    empty_glyph = pen.glyph()
    fb.setupGlyf({name: empty_glyph for name in glyph_order})
    fb.setupHorizontalMetrics({name: (1000, 0) for name in glyph_order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "TestHandwriting", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    fb.font.flavor = "woff2"
    path.parent.mkdir(parents=True, exist_ok=True)
    fb.save(str(path))
    return path


def _write_minimal_course(
    course_dir: Path,
    *,
    course_id: str = "aaaaaaaa-1111-4222-8333-bbbbbbbbbbbb",
    name: str = "Мини-курс",
    deck_root: str = "Мини-курс [aaaaaaaa]",
    tsv: str = "uid\thanzi\tpinyin\trussian\ntea\t茶\tcha2\tчай\n",
    extra_toml: str = "",
) -> Path:
    course_dir.mkdir(parents=True, exist_ok=True)
    (course_dir / "cards.tsv").write_text(tsv, encoding="utf-8")
    (course_dir / "course.toml").write_text(
        f'schema_version = 1\n'
        f'course_id = "{course_id}"\n'
        f'name = "{name}"\n'
        f'version = "1.0.0"\n'
        f'deck_root = "{deck_root}"\n'
        f'source = "cards.tsv"\n'
        f"{extra_toml}",
        encoding="utf-8",
    )
    return course_dir


def _package_structure(apkg_path: Path, db_path: Path):
    with zipfile.ZipFile(apkg_path) as pkg:
        db_path.write_bytes(pkg.read("collection.anki2"))
    with contextlib.closing(sqlite3.connect(db_path)) as db:
        decks = json.loads(db.execute("select decks from col").fetchone()[0])
        notes = db.execute("select guid, flds from notes order by guid").fetchall()
        cards = [
            (guid, ord_, decks[str(did)]["name"], due)
            for guid, ord_, did, due in db.execute(
                "select n.guid, c.ord, c.did, c.due "
                "from cards c join notes n on n.id=c.nid order by n.guid, c.ord"
            )
        ]
    return notes, cards


def test_minimal_four_column_course_builds_without_audio_font_or_radicals(tmp_path: Path):
    course_dir = _write_minimal_course(tmp_path / "tea-course")
    outputs = build_course(course_dir, tmp_path / "out")
    assert [p.name for p in outputs] == ["tea-course.apkg"]

    with zipfile.ZipFile(outputs[0]) as pkg:
        media = set(json.loads(pkg.read("media")).values())
        col_path = tmp_path / "collection.anki2"
        col_path.write_bytes(pkg.read("collection.anki2"))

    assert not any(name.startswith("_handwriting-") for name in media)
    assert any(name.startswith("_hanzi-data-") for name in media)
    assert any(name.startswith("_hanzi-writer-") for name in media)
    assert any(name.startswith("_card-") for name in media)

    with contextlib.closing(sqlite3.connect(col_path)) as db:
        models = json.loads(db.execute("select models from col").fetchone()[0])
        decks = json.loads(db.execute("select decks from col").fetchone()[0])
        assert len(models) == 1
        model = next(iter(models.values()))
        assert [f["name"] for f in model["flds"]] == list(UNIVERSAL_FIELDS)
        assert "@font-face" not in model["css"]
        assert "hanzi-handwritten" not in model["tmpls"][0]["afmt"]
        assert "hanzi-handwritten" not in model["tmpls"][1]["qfmt"]
        assert db.execute("select count(*) from notes").fetchone()[0] == 1
        assert db.execute("select count(*) from cards").fetchone()[0] == 2
        used_decks = {
            decks[str(did)]["name"]
            for (did,) in db.execute("select distinct did from cards")
        }
        assert used_decks == {
            "Мини-курс [aaaaaaaa]::Письмо",
            "Мини-курс [aaaaaaaa]::Перевод",
        }


def test_starter_example_course_passes_strict_check_and_builds(tmp_path: Path):
    starter = ROOT / "examples" / "starter"
    loaded, result = check_course_path(starter, strict=True)
    assert result.ok
    assert not result.warnings
    assert len(loaded.records) == 6

    outputs = build_course(starter, tmp_path / "out", strict=True)
    assert [p.name for p in outputs] == ["starter.apkg"]

    with zipfile.ZipFile(outputs[0]) as pkg:
        col_path = tmp_path / "starter.anki2"
        col_path.write_bytes(pkg.read("collection.anki2"))
    with contextlib.closing(sqlite3.connect(col_path)) as db:
        notes = {
            flds.split("\x1f")[0]: (flds.split("\x1f"), tags)
            for flds, tags in db.execute("select flds, tags from notes")
        }
        assert set(notes) == {"tea", "hello", "thanks", "who", "must", "rad-person"}
        assert notes["rad-person"][0][2] == "亻"
        assert "kind::radical" in notes["rad-person"][1]
        assert notes["who"][0][4] == "shui2"
        assert "модальный глагол" in notes["must"][0][7]
        assert db.execute("select count(*) from cards").fetchone()[0] == 12


def test_slash_hanzi_requires_explicit_writing_target_and_dash_skips_writing(tmp_path: Path):
    bad_dir = _write_minimal_course(
        tmp_path / "bad-slash",
        tsv="uid\thanzi\tpinyin\trussian\nrad\t人 / 亻\tren2\tчеловек\n",
    )
    with pytest.raises(ValidationError, match="writing_target"):
        load_course(bad_dir)

    skip_dir = _write_minimal_course(
        tmp_path / "skip-writing",
        tsv=(
            "uid\thanzi\tpinyin\trussian\twriting_target\n"
            "rare\t龘\tda2\tвид летящих драконов\t-\n"
            "tea\t茶\tcha2\tчай\t\n"
        ),
    )
    _, skip_check = check_course_path(skip_dir)
    assert skip_check.ok
    outputs = build_course(skip_dir, tmp_path / "out")
    with zipfile.ZipFile(outputs[0]) as pkg:
        col_path = tmp_path / "skip.anki2"
        col_path.write_bytes(pkg.read("collection.anki2"))
    with contextlib.closing(sqlite3.connect(col_path)) as db:
        assert db.execute("select count(*) from notes").fetchone()[0] == 2
        assert db.execute("select ord, count(*) from cards group by ord order by ord").fetchall() == [
            (0, 1),
            (1, 2),
        ]

    missing_stroke_dir = _write_minimal_course(
        tmp_path / "missing-stroke",
        tsv="uid\thanzi\tpinyin\trussian\nrare\t龘\tda2\tдраконы\n",
    )
    _, missing_check = check_course_path(missing_stroke_dir)
    assert not missing_check.ok
    assert any(d.code == "missing-hanzi-data" and "龘" in d.message for d in missing_check.errors)
    with pytest.raises(ValidationError, match=r"龘.*отсутствуют данные прописи"):
        build_course(missing_stroke_dir, tmp_path / "out2")

    empty_dir = _write_minimal_course(
        tmp_path / "no-directions",
        tsv="uid\thanzi\tpinyin\trussian\twriting_target\nrare\t龘\tda2\tдраконы\t-\n",
        extra_toml='directions = ["writing"]\n',
    )
    with pytest.raises(ValidationError, match="не осталось ни одного активного направления"):
        load_course(empty_dir)


def test_check_course_validates_font_glyph_coverage_and_audio_manifest(tmp_path: Path):
    font_dir = tmp_path / "font-check"
    _write_minimal_woff2(font_dir / "fonts" / "custom.woff2", chars="茶")
    _write_minimal_course(
        font_dir,
        tsv="uid\thanzi\tpinyin\trussian\twriting_target\nrare\t龘\tda2\tдраконы\t-\n",
        extra_toml='[font]\npath = "fonts/custom.woff2"\n',
    )
    _, result = check_course_path(font_dir)
    assert not result.ok
    assert any(d.code == "missing-font-glyphs" and "龘" in d.message for d in result.errors)

    audio_course = _write_minimal_course(
        tmp_path / "audio-required",
        extra_toml="[validation]\nrequire_audio = true\n",
    )
    _, bad_audio = check_course_path(
        audio_course,
        audio_manifest=tmp_path / "nonexistent-manifest.json",
    )
    assert not bad_audio.ok
    assert any(d.code == "missing-audio" for d in bad_audio.errors)

    # Пустой валидный манифест {"entries": {}} НЕ должен обходить require_audio = true.
    empty_manifest = tmp_path / "empty-manifest.json"
    empty_manifest.write_text('{"entries": {}}', encoding="utf-8")
    _, empty_audio = check_course_path(
        audio_course,
        audio_manifest=empty_manifest,
    )
    assert not empty_audio.ok
    assert any(d.code == "missing-audio" for d in empty_audio.errors)


def test_local_audio_overrides_manifest_entry(tmp_path: Path):
    cdir = tmp_path / "audio-prio"
    (cdir / "audio").mkdir(parents=True)
    local_bytes = b"ID3\x03\x00" + b"L" * 200
    (cdir / "audio" / "local.mp3").write_bytes(local_bytes)

    manifest_dir = tmp_path / "manifest_audio"
    manifest_dir.mkdir()
    man_mp3 = manifest_dir / "_forvo-tea.mp3"
    man_bytes = b"ID3\x03\x00" + b"M" * 200
    man_mp3.write_bytes(man_bytes)
    manifest_path = manifest_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps({
            "entries": {
                "tea": {
                    "filename": man_mp3.name,
                    "sha256": hashlib.sha256(man_bytes).hexdigest(),
                    "hanzi": "茶",
                    "pinyin": "cha2",
                }
            }
        }),
        encoding="utf-8",
    )

    _write_minimal_course(
        cdir,
        tsv="uid\thanzi\tpinyin\trussian\taudio\ntea\t茶\tcha2\tчай\taudio/local.mp3\n",
        extra_toml=f'[validation]\nrequire_audio = true\n[audio]\nmanifest = "{manifest_path.as_posix()}"\n',
    )
    pkg = build_course(cdir, tmp_path / "out")[0]
    with zipfile.ZipFile(pkg) as zf:
        media_map = json.loads(zf.read("media"))
        audio_keys = [k for k, v in media_map.items() if v.endswith(".mp3")]
        assert len(audio_keys) == 1
        assert zf.read(audio_keys[0]) == local_bytes


def test_course_id_and_package_name_validation(tmp_path: Path):
    bad_id = _write_minimal_course(tmp_path / "bad-id", course_id="a__b")
    with pytest.raises(ValidationError, match="каноническим UUID"):
        load_course_config(bad_id)

    upper_id = _write_minimal_course(
        tmp_path / "upper-id",
        course_id="AAAAAAAA-1111-4222-8333-BBBBBBBBBBBB",
    )
    with pytest.raises(ValidationError, match="каноническим UUID"):
        load_course_config(upper_id)

    bad_pkg = _write_minimal_course(
        tmp_path / "bad-pkg",
        extra_toml='package_name = "../escape"\n',
    )
    with pytest.raises(ValidationError, match="package_name"):
        load_course_config(bad_pkg)

    bad_group_pkg = _write_minimal_course(
        tmp_path / "bad-group-pkg",
        extra_toml='[layout.package_names]\n"Урок 1" = "../bad"\n',
    )
    with pytest.raises(ValidationError, match="layout.package_names"):
        load_course_config(bad_group_pkg)


def test_group_packages_handles_collisions_explicit_names_and_flat_subdecks(tmp_path: Path):
    tsv = (
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "u1\t茶\tcha2\tчай\ta\n"
        "u2\t你\tni3\tты\ta-02\n"
        "u3\t好\thao3\tхороший\tA\n"
    )
    collision_dir = _write_minimal_course(
        tmp_path / "col-groups",
        tsv=tsv,
        extra_toml="[layout]\ngroup_subdecks = true\ngroup_packages = true\n",
    )
    outputs = build_course(collision_dir, tmp_path / "out-col")
    assert len(outputs) == 4
    names = [p.name for p in outputs]
    assert len({n.casefold() for n in names}) == 4
    group_uids = []
    for path in outputs:
        if path.name == "col-groups.apkg":
            continue
        notes, _ = _package_structure(path, tmp_path / f"{path.stem}.anki2")
        assert len(notes) == 1
        group_uids.append(notes[0][1].split("\x1f")[0])
    assert sorted(group_uids) == ["u1", "u2", "u3"]

    flat_dir = _write_minimal_course(
        tmp_path / "flat-groups",
        tsv=(
            "uid\thanzi\tpinyin\trussian\tgroup\n"
            "u1\t茶\tcha2\tчай\tУрок 1\n"
            "u2\t你\tni3\tты\tУрок 2\n"
        ),
        extra_toml=(
            "[layout]\n"
            "group_subdecks = false\n"
            "group_packages = true\n"
            "[layout.package_names]\n"
            '"Урок 1" = "lesson-one"\n'
            '"Урок 2" = "lesson-two"\n'
        ),
    )
    flat_outputs = build_course(flat_dir, tmp_path / "out-flat")
    assert {p.name for p in flat_outputs} == {"flat-groups.apkg", "lesson-one.apkg", "lesson-two.apkg"}
    for path in flat_outputs:
        if path.name == "flat-groups.apkg":
            continue
        notes, cards = _package_structure(path, tmp_path / f"flat-{path.stem}.anki2")
        assert len(notes) == 1
        assert {deck for _, _, deck, _ in cards} == {
            "Мини-курс [aaaaaaaa]::Письмо",
            "Мини-курс [aaaaaaaa]::Перевод",
        }


def test_quality_warnings_including_context_reveals_hanzi(tmp_path: Path):
    tsv = (
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tcontext\n"
        "a\t本\tben3\tкорень\tкорень|корень\t\n"
        "b\t根\tgen1\tкорень\tкорень\t\n"
        "c\t得\tdei3\tбыть должным\tдолжен\t我得上课\n"
    )
    course_dir = _write_minimal_course(tmp_path / "warn-course", tsv=tsv)
    _, result = check_course_path(course_dir, strict=False)
    assert result.ok
    assert {diag.code for diag in result.warnings} == {
        "ambiguous-prompt",
        "duplicate-accepted",
        "context-reveals-hanzi",
    }

    _, strict_result = check_course_path(course_dir, strict=True)
    assert not strict_result.ok
    assert {diag.code for diag in strict_result.errors} == {
        "ambiguous-prompt",
        "duplicate-accepted",
        "context-reveals-hanzi",
    }


def test_local_audio_and_custom_font_are_content_addressed_and_isolated(tmp_path: Path):
    course_dir = tmp_path / "media-course"
    (course_dir / "audio").mkdir(parents=True)
    (course_dir / "audio" / "voice.mp3").write_bytes(b"ID3\x03\x00" + b"A" * 256)
    _write_minimal_woff2(course_dir / "fonts" / "custom.woff2", chars="你")

    _write_minimal_course(
        course_dir,
        tsv="uid\thanzi\tpinyin\trussian\taudio\nni\t你\tni3\tты\taudio/voice.mp3\n",
        extra_toml='[font]\npath = "fonts/custom.woff2"\n',
    )
    outputs = build_course(course_dir, tmp_path / "out")
    with zipfile.ZipFile(outputs[0]) as pkg:
        media = set(json.loads(pkg.read("media")).values())
        col_path = tmp_path / "media.anki2"
        col_path.write_bytes(pkg.read("collection.anki2"))

    assert any(name.startswith("_audio-") and name.endswith(".mp3") for name in media)
    assert any(name.startswith("_handwriting-") and name.endswith(".woff2") for name in media)
    with contextlib.closing(sqlite3.connect(col_path)) as db:
        models = json.loads(db.execute("select models from col").fetchone()[0])
        model = next(iter(models.values()))
        assert "Anki Handwriting " in model["css"]
        assert '"Anki KaiTi"' not in model["css"]
        fields = db.execute("select flds from notes").fetchone()[0].split("\x1f")
        assert '<audio preload="none" src="_audio-' in fields[9]


def test_build_course_cli_check_build_and_bootstrap_audio(tmp_path: Path):
    starter = ROOT / "examples" / "starter"
    assert course_main(["check", str(starter), "--strict"]) == 0
    assert course_main(["build", str(starter), "--output-dir", str(tmp_path / "cli-out")]) == 0
    assert (tmp_path / "cli-out" / "starter.apkg").is_file()

    # Проверяем подкоманду bootstrap-audio на курсе с озвучкой.
    course_dir = tmp_path / "audio-course"
    (course_dir / "audio").mkdir(parents=True)
    (course_dir / "audio" / "tea.mp3").write_bytes(b"ID3\x03\x00" + b"T" * 256)
    _write_minimal_course(
        course_dir,
        tsv="uid\thanzi\tpinyin\trussian\taudio\ntea\t茶\tcha2\tчай\taudio/tea.mp3\n",
    )
    pkg = build_course(course_dir, tmp_path / "audio-out")[0]
    extracted_dir = tmp_path / "extracted-audio"
    assert (
        course_main(
            [
                "bootstrap-audio",
                "--package",
                str(pkg),
                "--input",
                str(course_dir / "cards.tsv"),
                "--output-dir",
                str(extracted_dir),
            ]
        )
        == 0
    )
    manifest = json.loads((extracted_dir / "manifest.json").read_text(encoding="utf-8"))
    assert "tea" in manifest["entries"]


def test_generated_hanzi_data_scripts_isolate_two_courses_in_card_js(tmp_path: Path):
    """Исполняем реально сгенерированные _hanzi-data-*.js и web/card.js в Node (A -> B -> A)."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    assets_a = build_assets([CardRecord("u1", "亻", "ren2", "человек", "человек", "", 2)], tmp_path / "a")
    assets_b = build_assets([CardRecord("u1", "茶", "cha2", "чай", "чай", "", 2)], tmp_path / "b")
    data_a = next(p for p in assets_a if p.name.startswith("_hanzi-data-"))
    data_b = next(p for p in assets_b if p.name.startswith("_hanzi-data-"))

    runner = f"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const cardCode = fs.readFileSync({json.dumps(str(ROOT / "web" / "card.js"))}, "utf8");
const codeA = fs.readFileSync({json.dumps(str(data_a))}, "utf8");
const codeB = fs.readFileSync({json.dumps(str(data_b))}, "utf8");
const srcA = {json.dumps(data_a.name)};
const srcB = {json.dumps(data_b.name)};

function makeNode(tag) {{
  const attrs = {{}};
  return {{
    tagName: tag.toUpperCase(),
    textContent: "",
    value: "",
    hidden: false,
    children: [],
    className: "",
    classList: {{ add() {{}}, contains() {{ return false; }} }},
    setAttribute(k, v) {{ attrs[k] = String(v); }},
    getAttribute(k) {{ return attrs[k] ?? null; }},
    addEventListener() {{}},
    removeEventListener() {{}},
    appendChild(child) {{ this.children.push(child); return child; }},
    replaceChildren() {{ this.children = []; }},
    clientWidth: 160,
  }};
}}

const nodes = {{}};
for (const id of [
  "field-course-id", "field-uid", "field-hanzi", "field-writing-target",
  "field-pinyin", "field-pinyin-accepted", "field-hanzi-data",
  "writers", "writing-status", "pinyin-status", "pinyin-input",
  "retry-writing", "hint-stroke", "show-hint", "check-answer", "hint"
]) nodes[id] = makeNode("div");

const scripts = [];
const head = makeNode("head");
head.appendChild = node => {{ scripts.push(node); return node; }};
const storage = new Map();
const createdChars = [];

const document = {{
  head,
  currentScript: null,
  documentElement: makeNode("html"),
  body: makeNode("body"),
  getElementById: id => nodes[id] || null,
  createElement: tag => makeNode(tag),
  addEventListener() {{}},
  removeEventListener() {{}},
}};
const window = {{
  document,
  navigator: {{ userAgent: "Linux", platform: "Linux", maxTouchPoints: 0 }},
  HanziWriter: {{
    create(_el, ch, opts) {{
      assert.ok(opts.charDataLoader(ch), "missing charData for " + ch);
      createdChars.push(ch);
      return {{ quiz() {{}}, animateCharacter() {{}}, pauseAnimation() {{}}, cancelQuiz() {{}} }};
    }}
  }},
}};
const ctx = vm.createContext({{
  window,
  document,
  sessionStorage: {{
    getItem: k => storage.has(k) ? storage.get(k) : null,
    setItem: (k, v) => storage.set(k, String(v)),
  }},
  Event: function () {{}},
}});
vm.runInContext(cardCode, ctx);

function execScript(scriptNode, code) {{
  scriptNode.setAttribute("src", scriptNode.src);
  document.currentScript = scriptNode;
  vm.runInContext(code, ctx);
  document.currentScript = null;
  scriptNode.onload();
}}

nodes["field-course-id"].textContent = "11111111-1111-4111-8111-111111111111";
nodes["field-uid"].textContent = "u1";
nodes["field-hanzi"].textContent = "人 / 亻";
nodes["field-writing-target"].textContent = "亻";
nodes["field-pinyin"].textContent = "ren2";
nodes["field-hanzi-data"].setAttribute("data-src", srcA);
window.ChineseCards.initRuToZh();
assert.equal(scripts.length, 1);

nodes["field-course-id"].textContent = "22222222-2222-4222-8222-222222222222";
nodes["field-hanzi"].textContent = "茶";
nodes["field-writing-target"].textContent = "茶";
nodes["field-pinyin"].textContent = "cha2";
nodes["field-hanzi-data"].setAttribute("data-src", srcB);
window.ChineseCards.initRuToZh();
assert.equal(scripts.length, 2);

execScript(scripts[1], codeB);
assert.deepEqual(createdChars, ["茶"]);

execScript(scripts[0], codeA);
assert.deepEqual(createdChars, ["茶"]);

nodes["field-course-id"].textContent = "11111111-1111-4111-8111-111111111111";
nodes["field-hanzi"].textContent = "人 / 亻";
nodes["field-writing-target"].textContent = "亻";
nodes["field-pinyin"].textContent = "ren2";
nodes["field-hanzi-data"].setAttribute("data-src", srcA);
window.ChineseCards.initRuToZh();
assert.equal(scripts.length, 2);
assert.deepEqual(createdChars, ["茶", "亻"]);
"""
    subprocess.run([node, "-e", runner], check=True)


def test_vendor_bundle_matches_manifest_licenses_and_stroke_store():
    vendor_dir = ROOT / "assets" / "vendor"
    manifest_path = vendor_dir / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    hw = manifest["hanzi_writer"]
    hwd = manifest["hanzi_writer_data"]
    writer_file = vendor_dir / hw["file"]
    data_zip = vendor_dir / hwd["file"]
    assert writer_file.is_file()
    assert data_zip.is_file()
    assert (vendor_dir / hw["license_file"]).is_file()
    assert (vendor_dir / hwd["license_file"]).is_file()
    assert hashlib.sha256(writer_file.read_bytes()).hexdigest() == hw["sha256"]
    assert hashlib.sha256(data_zip.read_bytes()).hexdigest() == hwd["sha256"]

    with StrokeDataStore(data_zip) as store:
        assert store.has("茶")
        assert store.has("亻")
        assert not store.has("龘")
        cha = store.load("茶")
        assert isinstance(cha, dict) and "strokes" in cha


def test_init_course_and_hanzi_anki_cli(tmp_path: Path):
    from hanzi_anki.cli import main as cli_main

    course_1 = tmp_path / "Мой курс 1"
    course_2 = tmp_path / "Мой курс 2"
    assert cli_main(["init", str(course_1), "--name", 'Мой "Китайский"']) == 0
    assert cli_main(["init", str(course_2), "--name", 'Мой "Китайский"']) == 0

    cfg1 = load_course_config(course_1)
    cfg2 = load_course_config(course_2)
    assert cfg1.course_id != cfg2.course_id
    assert cfg1.deck_root != cfg2.deck_root
    assert cfg1.name == 'Мой "Китайский"'

    with pytest.raises(ValidationError, match="уже есть course.toml"):
        init_course(course_1)
    assert cli_main(["init", str(course_1)]) == 1

    bad_dir = tmp_path / "bad-name"
    with pytest.raises(ValidationError, match="::"):
        init_course(bad_dir, name="::Китайский")
    assert not bad_dir.exists()

    assert cli_main(["check", str(course_1), "--strict"]) == 0
    assert cli_main(["build", str(course_1)]) == 0
    apkgs = list((course_1 / "dist").glob("*.apkg"))
    assert len(apkgs) == 1
    with zipfile.ZipFile(apkgs[0]) as pkg:
        media_map = json.loads(pkg.read("media"))
        writer_key = next(k for k, v in media_map.items() if v.startswith("_hanzi-writer-"))
        data_key = next(k for k, v in media_map.items() if v.startswith("_hanzi-data-"))
        writer_text = pkg.read(writer_key).decode("utf-8")
        data_text = pkg.read(data_key).decode("utf-8")
        mit_full = (ROOT / "assets" / "vendor" / "LICENSE-hanzi-writer.txt").read_text(encoding="utf-8").strip()
        arphic_full = (ROOT / "assets" / "vendor" / "LICENSE-hanzi-writer-data.txt").read_text(encoding="utf-8").strip()
        assert mit_full in writer_text
        assert arphic_full in data_text
        assert "Make Me a Hanzi" in data_text


def test_cli_handles_non_utf8_windows_stdio(tmp_path: Path):
    """CLI не должен падать с UnicodeEncodeError при cp1252 в stdout/stderr (Windows CI)."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "cp1252"
    course_dir = tmp_path / "Мой курс"
    script = str(ROOT / "src" / "build_course.py")
    for args in (
        ["init", str(course_dir), "--name", "Мой китайский"],
        ["check", str(course_dir), "--strict"],
        ["build", str(course_dir)],
    ):
        res = subprocess.run(
            [sys.executable, script, *args],
            env=env,
            capture_output=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr.decode("utf-8", errors="replace")


def test_generator_version_stays_in_sync():
    from hanzi_anki import __version__ as generator_version

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == generator_version
