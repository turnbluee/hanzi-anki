"""Регрессионные тесты по итогам комплексного аудита кода и краевых случаев."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import sqlite3
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen

import azure_speech
import bootstrap_audio
import build_course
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
