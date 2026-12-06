"""Регрессионные тесты по итогам комплексного аудита кода и краевых случаев."""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

import audio
import azure_speech
import bootstrap_audio
import build_course
import build_deck
import course as course_mod
import download_audio
import pinyin as pinyin_mod
import validators
from build_assets import ROOT
from hanzi_anki import web_bridge


def _make_raw_ttf(chars: str = "茶你好") -> bytes:
    fb = FontBuilder(1000, isTTF=True)
    glyph_order = [".notdef"] + [f"uni{ord(c):04X}" for c in chars]
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap({ord(c): f"uni{ord(c):04X}" for c in chars})
    empty_glyph = TTGlyphPen(None).glyph()
    fb.setupGlyf({name: empty_glyph for name in glyph_order})
    fb.setupHorizontalMetrics({name: (1000, 0) for name in glyph_order})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "AuditFont", "styleName": "Regular"})
    fb.setupOS2()
    fb.setupPost()
    buf = io.BytesIO()
    fb.save(buf)
    return buf.getvalue()


def _base_studio_project() -> dict:
    return {
        "course_id": "11111111-1111-4111-8111-111111111111",
        "name": "Audit",
        "version": "1.0.0",
        "deck_root": "Audit [11111111]",
        "directions": ["writing", "translation"],
        "rows": [
            {"uid": "tea", "hanzi": "茶", "pinyin": "cha2", "russian": "чай", "kind": "word"},
        ],
    }


def test_version_html_and_mustache_are_escaped_in_templates(tmp_path: Path):
    p = tmp_path / "course"
    build_course.init_course(p, name="EscTest")
    toml_txt = (p / "course.toml").read_text(encoding="utf-8").replace(
        'version = "1.0.0"',
        'version = "1.0<img src=x onerror=alert(1)> {{Hanzi}}"',
    )
    (p / "course.toml").write_text(toml_txt, encoding="utf-8")
    outs = build_course.build_course(p, tmp_path / "dist")
    with zipfile.ZipFile(outs[0]) as zf:
        db = tmp_path / "c.anki2"
        db.write_bytes(zf.read("collection.anki2"))
    conn = sqlite3.connect(db)
    try:
        models = json.loads(conn.execute("SELECT models FROM col").fetchone()[0])
    finally:
        conn.close()
    model = next(iter(models.values()))
    afmts = [tmpl["afmt"] for tmpl in model["tmpls"]]
    for afmt in afmts:
        assert "<img src=x onerror=alert(1)>" not in afmt
        version_chunk = afmt.split("колода v")[1].split("</div>")[0]
        assert "{{Hanzi}}" not in version_chunk
        assert "&lt;img src=x onerror=alert(1)&gt;" in version_chunk
        assert "&#123;&#123;Hanzi&#125;&#125;" in version_chunk


def test_unit_separator_rejected_and_sound_tag_neutralized(tmp_path: Path):
    p = tmp_path / "course"
    build_course.init_course(p, name="ControlTest")
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tnotes\n"
        "u1\t茶\tcha2\tчай\tbad\x1ffield\n",
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="U\\+001F"):
        course_mod.read_course_tsv(p / "cards.tsv")

    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tnotes\n"
        "u1\t茶\tcha2\tчай\tТекст [sound:fake.mp3] конец\n",
        encoding="utf-8",
    )
    outs = build_course.build_course(p, tmp_path / "dist")
    with zipfile.ZipFile(outs[0]) as zf:
        db = tmp_path / "c.anki2"
        db.write_bytes(zf.read("collection.anki2"))
    conn = sqlite3.connect(db)
    try:
        flds = conn.execute("SELECT flds FROM notes").fetchone()[0].split("\x1f")
    finally:
        conn.close()
    assert len(flds) == 11
    assert "&#91;sound:fake.mp3]" in flds[8]
    assert "[sound:fake.mp3]" not in flds[8]


def test_corrupt_and_unsupported_font_produce_diagnostics_not_crashes(tmp_path: Path):
    p = tmp_path / "course"
    build_course.init_course(p, name="FontErr")
    (p / "bad.woff2").write_bytes(b"not a real font")
    (p / "course.toml").write_text(
        (p / "course.toml").read_text(encoding="utf-8") + '\n[font]\npath = "bad.woff2"\n',
        encoding="utf-8",
    )
    _, res = build_course.check_course_path(p)
    assert not res.ok
    assert any(d.code == "invalid-font" for d in res.errors)

    (p / "bad.font").write_bytes(_make_raw_ttf())
    (p / "course.toml").write_text(
        (p / "course.toml").read_text(encoding="utf-8").replace("bad.woff2", "bad.font"),
        encoding="utf-8",
    )
    _, res_ext = build_course.check_course_path(p)
    assert not res_ext.ok
    assert any(d.code == "invalid-font" for d in res_ext.errors)


def test_deck_hierarchy_bom_blank_lines_and_group_case_collision(tmp_path: Path):
    # Triple colon and spaces around :: are rejected
    with pytest.raises(validators.ValidationError):
        build_course.init_course(tmp_path / "c1", name="A:::B")
    with pytest.raises(validators.ValidationError):
        build_course.init_course(tmp_path / "c2", name="A :: B")

    p = tmp_path / "course"
    build_course.init_course(p, name="BomTest")
    # UTF-8 BOM in course.toml is accepted
    raw_toml = (p / "course.toml").read_bytes()
    (p / "course.toml").write_bytes(b"\xef\xbb\xbf" + raw_toml)
    assert course_mod.load_course_config(p).name == "BomTest"

    # Blank lines preserve real line numbers in error messages
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\n\n\n\nu1\t茶\tcha5\tчай\n",
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="строка 5"):
        course_mod.read_course_tsv(p / "cards.tsv")

    # Group case collision emits warning, promoted to error under --strict
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "a\t茶\tcha2\tчай\tУрок 1\n"
        "b\t你好\tni3hao3\tпривет\tурок 1\n",
        encoding="utf-8",
    )
    _, res_warn = build_course.check_course_path(p, strict=False)
    assert res_warn.ok
    assert any(d.code == "group-case-collision" for d in res_warn.warnings)
    _, res_strict = build_course.check_course_path(p, strict=True)
    assert not res_strict.ok
    assert any(d.code == "group-case-collision" for d in res_strict.errors)


def test_toml_quote_escapes_all_control_characters():
    for code in (0x00, 0x07, 0x0B, 0x0C, 0x1B, 0x7F):
        quoted = build_course._toml_quote(f"a{chr(code)}b")
        parsed = tomllib.loads(f"name = {quoted}\n")
        assert parsed["name"] == f"a{chr(code)}b"


def test_explicit_group_package_name_not_stolen_by_auto_slug(tmp_path: Path):
    p = tmp_path / "course"
    p.mkdir()
    (p / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "PkgTest"\n'
        'version = "1.0.0"\n'
        'deck_root = "PkgTest [11111111]"\n'
        'source = "cards.tsv"\n'
        'package_name = "demo"\n'
        '[layout]\n'
        'group_subdecks = true\n'
        'group_packages = true\n'
        '[layout.package_names]\n'
        '"Грамматика" = "demo-group-01"\n',
        encoding="utf-8",
    )
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "a\t茶\tcha2\tчай\tОсновы\n"
        "b\t你好\tni3hao3\tпривет\tГрамматика\n",
        encoding="utf-8",
    )
    outs = build_course.build_course(p, tmp_path / "dist")
    names = sorted(o.name for o in outs)
    assert "demo-group-01.apkg" in names
    assert "demo-group-01-02.apkg" in names
    assert "demo.apkg" in names


def test_duplicate_media_basename_conflict_and_hash_in_audio_filename(tmp_path: Path):
    p = tmp_path / "course"
    (p / "audio_man").mkdir(parents=True)
    (p / "a.mp3").write_bytes(b"LOCAL_AUDIO" * 200)
    local_hash = hashlib.sha256((p / "a.mp3").read_bytes()).hexdigest()[:12]
    man_file = p / "audio_man" / f"_audio-{local_hash}.mp3"
    man_file.write_bytes(b"DIFFERENT_MANIFEST_AUDIO" * 200)
    man_sha = hashlib.sha256(man_file.read_bytes()).hexdigest()
    (p / "audio_man" / "manifest.json").write_text(
        json.dumps({"entries": {"b": {"filename": man_file.name, "sha256": man_sha, "hanzi": "你好", "pinyin": "ni3hao3"}}}),
        encoding="utf-8",
    )
    (p / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "DupMedia"\n'
        'version = "1.0.0"\n'
        'deck_root = "DupMedia [11111111]"\n'
        'source = "cards.tsv"\n'
        '[audio]\n'
        'manifest = "audio_man/manifest.json"\n',
        encoding="utf-8",
    )
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "a\t茶\tcha2\tчай\ta.mp3\n"
        "b\t你好\tni3hao3\tпривет\t\n",
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="Конфликт имён медиафайлов"):
        build_course.build_course(p, tmp_path / "dist")

    # Hash '#' in audio filename is URL-encoded in <audio src="...">
    from build_deck import _audio_button_html

    assert 'src="_clip%231.mp3"' in _audio_button_html("_clip#1.mp3")


def test_missing_local_audio_with_require_audio_not_duplicated(tmp_path: Path):
    p = tmp_path / "course"
    build_course.init_course(p, name="ReqAudio")
    (p / "course.toml").write_text(
        (p / "course.toml").read_text(encoding="utf-8") + "\nrequire_audio = true\n",
        encoding="utf-8",
    )
    (p / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\n"
        "u1\t茶\tcha2\tчай\tmissing.mp3\n",
        encoding="utf-8",
    )
    _, res = build_course.check_course_path(p)
    assert len([d for d in res.errors if d.code == "missing-audio" and d.uid == "u1"]) == 1


def test_russian_nfd_and_pinyin_syllable_boundary():
    assert validators.russian_matches("е\u0308лка", "ёлка")
    assert validators.russian_matches("чаи\u0306", "чай")
    ok, msg = pinyin_mod.pinyin_matches("xian1", "xi1'an1")
    assert not ok
    assert msg is None


def test_azure_download_and_bootstrap_edge_cases(tmp_path: Path, monkeypatch):
    assert azure_speech.pinyin_to_azure_sapi("ke3’ai4") == "ke 3 ai 4"
    assert azure_speech.pinyin_to_azure_sapi("lu\u03084") == "lv 4"
    with pytest.raises(ValueError):
        azure_speech.pinyin_to_azure_sapi("r4")
    with pytest.raises(ValueError):
        azure_speech.pinyin_to_azure_sapi("err2")

    bad_cfg = tmp_path / "azure.json"
    bad_cfg.write_text("[]", encoding="utf-8")
    with pytest.raises(RuntimeError):
        azure_speech.load_config(bad_cfg)

    # IncompleteRead is retried
    attempts = {"n": 0}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            return b"OK_AUDIO"

    def _flaky_urlopen(req, timeout=120):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise http.client.IncompleteRead(b"partial")
        return _FakeResp()

    monkeypatch.setattr(azure_speech.urllib.request, "urlopen", _flaky_urlopen)
    monkeypatch.setattr(azure_speech.time, "sleep", lambda _: None)
    data = azure_speech.synthesize_ssml("<speak/>", azure_speech.AzureSpeechConfig("k", "westeurope"))
    assert data == b"OK_AUDIO"
    assert attempts["n"] == 2

    # download_audio non-dict manifest + long/non-ASCII safe_uid
    bad_man = tmp_path / "manifest.json"
    bad_man.write_text("[]", encoding="utf-8")
    with pytest.raises(validators.ValidationError):
        download_audio.prune_orphan_audio(tmp_path, dry_run=True)
    with pytest.raises(validators.ValidationError):
        download_audio.generate_audio([], None, output_dir=tmp_path)
    assert len(download_audio.safe_uid("a" * 200)) <= 64
    assert download_audio.safe_uid("茶") != download_audio.safe_uid("好")

    # bootstrap_audio handles modern/malformed apkg cleanly
    modern = tmp_path / "modern.apkg"
    with zipfile.ZipFile(modern, "w") as zf:
        zf.writestr("collection.anki21b", b"zstd")
    with pytest.raises(validators.ValidationError, match="collection.anki21b"):
        bootstrap_audio.bootstrap_audio(modern, ROOT / "examples/starter/cards.tsv", tmp_path / "boot")


def test_web_bridge_security_directions_fonts_and_zip_edges(tmp_path: Path):
    # 1. Empty directions fails check (not silently enabled)
    proj_empty_dir = _base_studio_project()
    proj_empty_dir["directions"] = []
    rep = json.loads(web_bridge.check_project(json.dumps(proj_empty_dir)))
    assert rep["ok"] is False

    # 2. Non-dict JSON handled cleanly
    assert json.loads(web_bridge.check_project("[]"))["ok"] is False
    assert json.loads(web_bridge.check_project("null"))["ok"] is False

    # 3. Corrupt and 0-byte font files fail cleanly
    proj = _base_studio_project()
    rep_bad_font = json.loads(web_bridge.check_project(json.dumps(proj), font_file=("bad.woff2", b"nope")))
    assert rep_bad_font["ok"] is False
    rep_zero_font = json.loads(web_bridge.check_project(json.dumps(proj), font_file=("zero.woff2", b"")))
    assert rep_zero_font["ok"] is False

    # 4. Non-ASCII TTF filename preserves .ttf suffix on export (not .woff2 with raw TTF bytes!)
    raw_ttf = _make_raw_ttf("茶")
    _, zbytes = web_bridge.export_project_zip(json.dumps(proj), font_file=("楷体.ttf", raw_ttf))
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        font_entries = [n for n in zf.namelist() if n.startswith("fonts/")]
        assert font_entries == ["fonts/handwriting.ttf"]

    # 5. Unmapped host path in row["audio"] is rejected
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"TOP_SECRET" * 20)
    proj_secret = _base_studio_project()
    proj_secret["rows"][0]["audio"] = str(secret)
    rep_secret = json.loads(web_bridge.check_project(json.dumps(proj_secret)))
    assert rep_secret["ok"] is False

    # 6. U+007F DEL in course name produces valid TOML
    proj_del = _base_studio_project()
    proj_del["name"] = "Test\x7fCourse"
    rep_del = json.loads(web_bridge.check_project(json.dumps(proj_del)))
    assert rep_del["ok"] is True

    # 7. import_project_zip: Windows backslashes, ./cards.tsv, .fonts/, package_names, and ..\ traversal
    buf_win = io.BytesIO()
    with zipfile.ZipFile(buf_win, "w") as zf:
        toml_win = (
            'schema_version = 1\n'
            'course_id = "11111111-1111-4111-8111-111111111111"\n'
            'name = "WinCourse"\n'
            'version = "1.0.0"\n'
            'deck_root = "WinCourse [11111111]"\n'
            'source = "./cards.tsv"\n'
            'package_name = "wincourse"\n'
            '[layout]\n'
            'group_subdecks = true\n'
            'group_packages = true\n'
            '[layout.package_names]\n'
            '"Урок 1" = "win-u1"\n'
            '[font]\n'
            'path = ".fonts/custom.ttf"\n'
        )
        zf.writestr("pkg\\course.toml", toml_win)
        zf.writestr("pkg\\cards.tsv", "uid\thanzi\tpinyin\trussian\tgroup\ntea\t茶\tcha2\tчай\tУрок 1\n")
        zf.writestr("pkg\\.fonts\\custom.ttf", raw_ttf)
    imp_json, _, imp_font = web_bridge.import_project_zip(buf_win.getvalue())
    imp_proj = json.loads(imp_json)
    assert imp_proj["package_name"] == "wincourse"
    assert imp_proj["layout"]["package_names"] == {"Урок 1": "win-u1"}
    assert imp_font is not None and imp_font[0] == "custom.ttf"

    # Backslash traversal rejected
    buf_trav = io.BytesIO()
    with zipfile.ZipFile(buf_trav, "w") as zf:
        zf.writestr("..\\evil.txt", "bad")
    with pytest.raises(validators.ValidationError, match="Небезопасный путь"):
        web_bridge.import_project_zip(buf_trav.getvalue())


def test_build_studio_relative_output_dir_from_another_cwd(tmp_path: Path):
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_studio.py"), "--output-dir", "rel-site"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert (tmp_path / "rel-site" / "index.html").is_file()
    assert list((tmp_path / "rel-site" / "wheels").glob("hanzi_anki-*.whl"))
    assert not (ROOT / "rel-site").exists()


# =====================================================================
# Регрессионные тесты для подтверждённых находок аудита Codex (v0.4.3)
# =====================================================================


def test_build_studio_refuses_repo_root_and_non_studio_dirs(tmp_path: Path):
    # 1. Отказывается трогать корень репозитория и его предков/studio
    for bad_target in (ROOT, ROOT / "studio", ROOT.parent):
        res = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_studio.py"), "--output-dir", str(bad_target)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0
        assert (ROOT / "pyproject.toml").is_file()

    # 2. Отказывается удалять непустой каталог без app-config.json
    unrelated = tmp_path / "important-data"
    unrelated.mkdir()
    keep_file = unrelated / "notes.txt"
    keep_file.write_text("do not delete", encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "build_studio.py"), "--output-dir", str(unrelated)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert keep_file.read_text(encoding="utf-8") == "do not delete"


def test_codex_core_validators_pinyin_and_course_checks(tmp_path: Path):
    # M16: точные диапазоны CJK (исключён U+2E9A, включены Ext-I U+2EBF0 и Compat Supp U+2F800)
    assert validators.extract_cjk("\u2e9a") == ""
    assert validators.extract_cjk("\U0002ebf0\U0002f800") == "\U0002ebf0\U0002f800"

    # M15: эрхуа перед пробелом (zhe4r an1 == zher4an1)
    assert pinyin_mod.canonical_pinyin_key("zhe4r an1") == pinyin_mod.canonical_pinyin_key("zher4an1")

    # L10: паритет пробельных символов с JS (U+0085, U+001C, U+001F не стираются как пробелы, U+FEFF — пробел в JS \s)
    assert pinyin_mod.normalize_pinyin("ni3\u0085hao3") != "ni3hao3"
    assert pinyin_mod.normalize_pinyin("ni3\u001fhao3") != "ni3hao3"
    assert pinyin_mod.normalize_pinyin("ni3\ufeffhao3") == "ni3hao3"

    # M20: csv.Error (>131072 байт в поле) ловится как ValidationError
    huge_tsv = tmp_path / "huge.tsv"
    huge_tsv.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        + f"c1\t茶\tcha2\t{'а' * 200_000}\t\t\n",
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="TSV"):
        validators.read_cards(huge_tsv)

    # M6: NFC-коллизия UID (café NFC vs NFD)
    nfc_tsv = tmp_path / "nfc.tsv"
    nfc_tsv.write_text(
        "uid\thanzi\tpinyin\trussian\trussian_accepted\tnotes\n"
        "caf\u00e9\t茶\tcha2\tчай\tчай\t\n"
        "cafe\u0301\t水\tshui3\tвода\tвода\t\n",
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="NFC"):
        validators.read_cards(nfc_tsv)

    # L12: schema_version = 1.0 и дублирующиеся ключи [layout.package_names]
    bad_float_dir = tmp_path / "bad_float"
    bad_float_dir.mkdir()
    (bad_float_dir / "cards.tsv").write_text("uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n", encoding="utf-8")
    (bad_float_dir / "course.toml").write_text(
        'schema_version = 1.0\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n',
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="schema_version"):
        course_mod.load_course_config(bad_float_dir)

    dup_pkg_dir = tmp_path / "dup_pkg"
    dup_pkg_dir.mkdir()
    (dup_pkg_dir / "cards.tsv").write_text("uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n", encoding="utf-8")
    (dup_pkg_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n'
        '[layout.package_names]\n"A" = "a"\n" A " = "b"\n',
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="повторяющаяся группа"):
        course_mod.load_course_config(dup_pkg_dir)

    # M17: зарезервированные имена Windows (CON, NUL, COM1) в package_name
    for reserved in ("CON", "nul", "COM1"):
        res_dir = tmp_path / f"res_{reserved}"
        res_dir.mkdir()
        (res_dir / "cards.tsv").write_text("uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n", encoding="utf-8")
        (res_dir / "course.toml").write_text(
            'schema_version = 1\n'
            'course_id = "11111111-1111-4111-8111-111111111111"\n'
            'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n'
            f'package_name = "{reserved}"\n',
            encoding="utf-8",
        )
        with pytest.raises(validators.ValidationError, match="Windows"):
            course_mod.load_course_config(res_dir)

    # L11: russian с символом "|" не дублируется в RussianAccepted
    rec_pipe = validators.CardRecord(
        uid="p1", hanzi="茶", pinyin="cha2", russian="чай | напиток", russian_accepted="заварка", notes="", line=2
    )
    assert course_mod.effective_russian_accepted(rec_pipe) == "заварка"

    # M10: локальное поле audio должно иметь допустимое аудио-расширение
    bad_audio_dir = tmp_path / "bad_audio"
    bad_audio_dir.mkdir()
    (bad_audio_dir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\taudio\nc1\t茶\tcha2\tчай\tcards.tsv\n",
        encoding="utf-8",
    )
    (bad_audio_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n',
        encoding="utf-8",
    )
    _, bad_audio_res = build_course.check_course_path(bad_audio_dir)
    assert not bad_audio_res.ok
    assert any(err.code == "invalid-audio" for err in bad_audio_res.errors)


def test_codex_deck_id_collision_audio_smuggling_atomic_apkg_and_flat_due(tmp_path: Path):
    # H6: обнаружение 31-битной коллизии deck_id (G35470 и G49569 для uuid 1111...)
    coll_dir = tmp_path / "coll"
    coll_dir.mkdir()
    (coll_dir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "c1\t茶\tcha2\tчай\tG35470\n"
        "c2\t水\tshui3\tвода\tG49569\n",
        encoding="utf-8",
    )
    (coll_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "11111111-1111-4111-8111-111111111111"\n'
        'name = "Coll"\nversion = "1.0.0"\ndeck_root = "Coll"\nsource = "cards.tsv"\n'
        '[layout]\ngroup_subdecks = true\n',
        encoding="utf-8",
    )
    _, res = build_course.check_course_path(coll_dir)
    assert not res.ok
    assert any(err.code == "deck-id-collision" for err in res.errors)

    # H8: аудиоманифест не может подсунуть _card.js и другие не-аудио расширения
    smug_dir = tmp_path / "smug_audio"
    smug_dir.mkdir()
    fake_js = smug_dir / "_card.js"
    fake_js.write_bytes(b"alert(1)")
    manifest_path = smug_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "entries": {
                    "c1": {
                        "hanzi": "茶",
                        "pinyin": "cha2",
                        "filename": "_card.js",
                        "sha256": hashlib.sha256(b"alert(1)").hexdigest(),
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(validators.ValidationError, match="небезопасное имя"):
        audio.load_audio_files(manifest_path)

    # M17: коллизия имён медиа без учёта регистра (_audio-A.mp3 и _audio-a.mp3)
    case_dir = tmp_path / "case_media"
    case_dir.mkdir()
    a1 = case_dir / "_audio-A.mp3"
    a2 = case_dir / "_audio-a.mp3"
    a1.write_bytes(b"ID3" + b"A" * 200)
    a2.write_bytes(b"ID3" + b"B" * 200)
    (case_dir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\n"
        "c1\t茶\tcha2\tчай\n"
        "c2\t水\tshui3\tвода\n",
        encoding="utf-8",
    )
    (case_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "22222222-2222-4222-8222-222222222222"\n'
        'name = "Case"\nversion = "1 [sound:evil.mp3]"\ndeck_root = "Case"\nsource = "cards.tsv"\n',
        encoding="utf-8",
    )
    loaded_case = course_mod.load_course(case_dir)
    audio_map = {
        "c1": audio.AudioFile(uid="c1", path=a1),
        "c2": audio.AudioFile(uid="c2", path=a2),
    }
    with pytest.raises(validators.ValidationError, match="Конфликт имён медиафайлов"):
        build_deck.build_package(
            [(list(loaded_case.records), 1001, "Case")],
            tmp_path / "case.apkg",
            audio_files=audio_map,
            translation_decks={1001: (1002, "Case T")},
            assets_dir=tmp_path / "case_assets",
            course=loaded_case.config,
        )

    # L6 + M13: [sound:...] в version нейтрализован, а _write_apkg_atomic не оставляет temp sqlite
    tmp_before = set(Path(tempfile.gettempdir()).iterdir())
    out_apkg = tmp_path / "clean.apkg"
    build_deck.build_package(
        [(list(loaded_case.records), 1001, "Case")],
        out_apkg,
        translation_decks={1001: (1002, "Case T")},
        assets_dir=tmp_path / "clean_assets",
        course=loaded_case.config,
    )
    tmp_after = set(Path(tempfile.gettempdir()).iterdir())
    assert not [p for p in (tmp_after - tmp_before) if p.is_file() and p.suffix == ""]
    with zipfile.ZipFile(out_apkg) as zf:
        db_file = tmp_path / "clean.anki2"
        db_file.write_bytes(zf.read("collection.anki2"))
    with contextlib.closing(sqlite3.connect(db_file)) as conn:
        models_json = conn.execute("select models from col").fetchone()[0]
    assert "[sound:evil.mp3]" not in models_json

    # M18: стабильный due для group_packages=true при group_subdecks=false
    flat_dir = tmp_path / "flat_due"
    flat_dir.mkdir()
    (flat_dir / "cards.tsv").write_text(
        "uid\thanzi\tpinyin\trussian\tgroup\n"
        "c1\t茶\tcha2\tчай\tУрок 1\n"
        "c2\t水\tshui3\tвода\tУрок 2\n",
        encoding="utf-8",
    )
    (flat_dir / "course.toml").write_text(
        'schema_version = 1\n'
        'course_id = "33333333-3333-4333-8333-333333333333"\n'
        'name = "Flat"\nversion = "1.0.0"\ndeck_root = "Flat"\nsource = "cards.tsv"\n'
        'package_name = "flat"\n'
        '[layout]\ngroup_subdecks = false\ngroup_packages = true\n'
        '[layout.package_names]\n"Урок 1" = "u1"\n"Урок 2" = "u2"\n',
        encoding="utf-8",
    )
    pkgs = build_course.build_course(flat_dir, tmp_path / "flat_out")
    by_name = {p.name: p for p in pkgs}

    def _due_map(apkg_file: Path) -> dict[str, int]:
        with zipfile.ZipFile(apkg_file) as zf:
            dpath = tmp_path / f"{apkg_file.stem}.anki2"
            dpath.write_bytes(zf.read("collection.anki2"))
        with contextlib.closing(sqlite3.connect(dpath)) as conn:
            return {
                flds.split("\x1f")[0]: due
                for flds, due in conn.execute(
                    "select n.flds, c.due from cards c join notes n on n.id = c.nid where c.ord = 0"
                )
            }

    full_due = _due_map(by_name["flat.apkg"])
    u2_due = _due_map(by_name["u2.apkg"])
    assert full_due == {"c1": 1, "c2": 2}
    assert u2_due == {"c2": 2}


def test_codex_audio_tools_and_azure_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # H5 + L13: prune_orphan_audio и audio_status_report с пустым/битым/BOM манифестом
    audio_dir = tmp_path / "aud"
    audio_dir.mkdir()
    mp3 = audio_dir / "_keep.mp3"
    mp3.write_bytes(b"ID3" + b"K" * 200)
    bad_manifest = audio_dir / "manifest.json"
    bad_manifest.write_text("{}", encoding="utf-8")
    with pytest.raises(validators.ValidationError, match="entries"):
        download_audio.prune_orphan_audio(audio_dir)
    assert mp3.is_file()

    # BOM + строковый previous в reusable_entry
    bom_dir = tmp_path / "aud_bom"
    bom_dir.mkdir()
    (bom_dir / "manifest.json").write_bytes(b'\xef\xbb\xbf{"entries": {}}')
    assert "Всего слов: 0" in download_audio.audio_status_report([], bom_dir)
    rec = validators.CardRecord(uid="c1", hanzi="茶", pinyin="cha2", russian="чай", russian_accepted="", notes="", line=2)
    assert download_audio.reusable_entry(rec, "corrupt", audio_dir) is False  # type: ignore[arg-type]

    # M23: частичный запуск generate_audio сохраняет существующие записи манифеста по умолчанию
    keep_sha = hashlib.sha256(mp3.read_bytes()).hexdigest()
    bad_manifest.write_text(
        json.dumps(
            {
                "version": 1,
                "entries": {
                    "other": {"hanzi": "水", "pinyin": "shui3", "filename": "_keep.mp3", "sha256": keep_sha}
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(download_audio, "synthesize_word", lambda *_args, **_kwargs: b"ID3" + b"N" * 1200)
    cfg = azure_speech.AzureSpeechConfig(key="k", region="eastasia")
    download_audio.generate_audio([rec], cfg, audio_dir)
    saved = json.loads(bad_manifest.read_text(encoding="utf-8"))
    assert "other" in saved["entries"] and "c1" in saved["entries"]

    # M11: bootstrap_audio корректно декодирует percent-encoded имя файла (#, ?, %, кириллица)
    fname = "_кто #?%.mp3"
    encoded = "_%D0%BA%D1%82%D0%BE%20%23%3F%25.mp3"
    parts = ["c1", "谁", "谁", "shei2", "", "кто", "", "", "", f'<audio src="{encoded}"></audio>', "1"]
    field_map = {"UID": 0, "Hanzi": 1, "Pinyin": 3, "Audio": 9}
    extracted = bootstrap_audio._extract_note_audio_record(parts, field_map)
    assert extracted == ("c1", "谁", "shei2", fname)

    # L14: azure_speech отклоняет JSON null для key/region с RuntimeError
    bad_cfg = tmp_path / "azure.json"
    bad_cfg.write_text('{"key": null, "region": "eastasia"}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="должны быть строками"):
        azure_speech.load_config(bad_cfg)


def test_codex_web_bridge_regressions(tmp_path: Path):
    # M6: символ \x1f в поле отвергается (не удаляется молча)
    proj_sep = _base_studio_project()
    proj_sep["rows"][0]["russian"] = "чай\x1fвода"
    rep_sep = json.loads(web_bridge.check_project(json.dumps(proj_sep)))
    assert rep_sep["ok"] is False

    # M21: флаг strict=true переживает ZIP round-trip
    proj_strict = _base_studio_project()
    proj_strict["strict"] = True
    _, zbytes_strict = web_bridge.export_project_zip(json.dumps(proj_strict))
    loaded_json, _, _ = web_bridge.import_project_zip(zbytes_strict)
    assert json.loads(loaded_json)["strict"] is True

    # M2: import_project_zip отклоняет schema_version != 1, отсутствующий course_id, отсутствующий шрифт и CR-only TSV
    def _make_zip(entries: dict[str, bytes | str]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for k, v in entries.items():
                zf.writestr(k, v)
        return buf.getvalue()

    with pytest.raises(validators.ValidationError, match="schema_version"):
        web_bridge.import_project_zip(
            _make_zip(
                {
                    "course.toml": (
                        'schema_version = 2\ncourse_id = "11111111-1111-4111-8111-111111111111"\n'
                        'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n'
                    ),
                    "cards.tsv": "uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n",
                }
            )
        )

    with pytest.raises(validators.ValidationError, match="course_id"):
        web_bridge.import_project_zip(
            _make_zip(
                {
                    "course.toml": 'schema_version = 1\nname = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n',
                    "cards.tsv": "uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n",
                }
            )
        )

    with pytest.raises(validators.ValidationError, match="шрифт"):
        web_bridge.import_project_zip(
            _make_zip(
                {
                    "course.toml": (
                        'schema_version = 1\ncourse_id = "11111111-1111-4111-8111-111111111111"\n'
                        'name = "X"\nversion = "1"\ndeck_root = "X"\nsource = "cards.tsv"\n'
                        '[font]\npath = "fonts/missing.woff2"\n'
                    ),
                    "cards.tsv": "uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n",
                }
            )
        )

    # M20: CR-only перенос строк в cards.tsv внутри ZIP
    cr_zip = _make_zip(
        {
            "course.toml": (
                'schema_version = 1\ncourse_id = "11111111-1111-4111-8111-111111111111"\n'
                'name = "CR"\nversion = "1"\ndeck_root = "CR"\nsource = "cards.tsv"\n'
            ),
            "cards.tsv": "uid\thanzi\tpinyin\trussian\rc1\t茶\tcha2\tчай\rc2\t水\tshui3\tвода\r",
        }
    )
    cr_loaded = json.loads(web_bridge.import_project_zip(cr_zip)[0])
    assert len(cr_loaded["rows"]) == 2

    # H2: import_project_zip импортирует все MP3 из [audio] manifest
    mp3_bytes = b"ID3\x03\x00" + b"M" * 256
    mp3_sha = hashlib.sha256(mp3_bytes).hexdigest()
    manifest_zip = _make_zip(
        {
            "course.toml": (
                'schema_version = 1\ncourse_id = "11111111-1111-4111-8111-111111111111"\n'
                'name = "Man"\nversion = "1"\ndeck_root = "Man"\nsource = "cards.tsv"\n'
                '[audio]\nmanifest = "audio/manifest.json"\n'
            ),
            "cards.tsv": "uid\thanzi\tpinyin\trussian\nc1\t茶\tcha2\tчай\n",
            "audio/manifest.json": json.dumps(
                {"entries": {"c1": {"hanzi": "茶", "pinyin": "cha2", "filename": "_tea.mp3", "sha256": mp3_sha}}}
            ),
            "audio/_tea.mp3": mp3_bytes,
        }
    )
    m_json, m_audio, _ = web_bridge.import_project_zip(manifest_zip)
    m_proj = json.loads(m_json)
    assert m_proj["rows"][0]["audio"] == "audio/_tea.mp3"
    assert m_audio["audio/_tea.mp3"] == mp3_bytes

    # M3: ограничение суммарного размера export_project_zip (64 MiB)
    huge_proj = _base_studio_project()
    huge_proj["rows"][0]["audio"] = "audio/big.mp3"
    with pytest.raises(validators.ValidationError, match="лимит 64 МБ"):
        web_bridge.export_project_zip(
            json.dumps(huge_proj),
            audio_files={"audio/big.mp3": b"ID3" + b"0" * (65 * 1024 * 1024)},
        )
