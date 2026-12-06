import hashlib
import json
import re
from pathlib import Path

from build_assets import ROOT, build_assets, is_cjk
from build_deck import create_model
from course import effective_writing_target, load_course_config, read_course_tsv


def test_real_assets_are_offline_minimal_and_anki_safe(tmp_path: Path):
    records = read_course_tsv(ROOT / "examples" / "starter" / "cards.tsv")
    outputs = build_assets(
        records,
        output_dir=tmp_path,
        card_script=ROOT / "web" / "card.js",
    )
    names = {path.name for path in outputs}
    assert len(names) == 3
    assert all(re.fullmatch(r"_(hanzi-data|hanzi-writer|card)-[0-9a-f]{10}(\.min)?\.js", name) for name in names)

    generated_path = next(tmp_path.glob("_hanzi-data-*.js"))
    raw_bytes = generated_path.read_bytes()
    assert b"\r\n" not in raw_bytes
    expected_digest = hashlib.sha256(raw_bytes).hexdigest()[:10]
    assert generated_path.name == f"_hanzi-data-{expected_digest}.js"
    generated = raw_bytes.decode("utf-8")
    used = {
        char
        for record in records
        for char in (record.hanzi + effective_writing_target(record))
        if is_cjk(char)
    }
    first_line = generated.splitlines()[0]
    data = json.loads(first_line.removeprefix("window.HANZI_DATA=").removesuffix(";"))
    assert set(data) == used
    assert "window.HANZI_DATA_BY_SRC" in generated
    assert "window.HANZI_DATA_BY_KEY" in generated
    all_media = "\n".join(path.read_text(encoding="utf-8") for path in outputs)
    assert "http://" not in all_media
    assert "https://" not in all_media


def test_cjk_radical_supplement_characters_are_handwriting_targets():
    assert is_cjk("⺮")
    assert is_cjk("⺌")


def test_templates_and_project_script_have_no_external_urls():
    paths = list((ROOT / "templates").glob("*")) + [ROOT / "web" / "card.js"]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    assert "http://" not in combined
    assert "https://" not in combined


def test_templates_have_expected_controls_and_no_extra_show_answer_button():
    ru_front = (ROOT / "templates" / "ru_to_zh_front.html").read_text(encoding="utf-8")
    zh_front = (ROOT / "templates" / "zh_to_ru_front.html").read_text(encoding="utf-8")
    fronts = ru_front + "\n" + zh_front
    assert "show-answer" not in fronts
    assert "answer-notice" not in fronts
    assert 'type="button">Стереть</button>' in ru_front
    assert 'id="show-hint" class="secondary tappable" type="button">Подсказка</button>' in ru_front
    assert all('id="check-answer" class="tappable"' in front for front in (ru_front, zh_front))


def test_hanzi_display_is_regular_weight_and_writer_squares_have_copybook_cross():
    css = (ROOT / "templates" / "style.css").read_text(encoding="utf-8")
    assert "font-weight: 400" in css
    square = css.split(".writer-square {", 1)[1].split("}", 1)[0]
    assert square.count("repeating-linear-gradient") == 2
    assert "background-size: 1px 100%, 100% 1px;" in square


def test_answer_inputs_request_no_keyboard_suggestions():
    ru_front = (ROOT / "templates" / "ru_to_zh_front.html").read_text(encoding="utf-8")
    zh_front = (ROOT / "templates" / "zh_to_ru_front.html").read_text(encoding="utf-8")
    fronts = ru_front + "\n" + zh_front
    assert fronts.count('autocomplete="off"') == 2
    assert fronts.count('autocorrect="off"') == 2
    assert fronts.count('autocapitalize="none"') == 3
    assert fronts.count('spellcheck="false"') == 2
    assert fronts.count('id="pinyin-input" class="tappable" type="text"') == 2
    assert 'id="russian-input" class="tappable" lang="ru" type="text" inputmode="text" autocomplete="on" autocorrect="on" autocapitalize="none" spellcheck="true" enterkeyhint="next"' in zh_front
    assert fronts.count('enterkeyhint="done"') == 2
    assert fronts.count('id="answer-form"') == 2
    assert 'type="password"' not in fronts


def test_templates_and_css_support_dark_mode_and_cjk_locale():
    css = (ROOT / "templates" / "style.css").read_text(encoding="utf-8")
    assert "color-mix(" not in css
    assert '"PingFang SC"' in css
    assert "color-scheme: light;" in css
    assert "color-scheme: dark;" in css
    assert ".nightMode, .night_mode, .night-mode {" in css
    assert ".writer-square.writer-square-compact {" in css
    assert ".writer-square:not(.writer-square-compact)" in css
    assert "--hanzi-base-size" not in css
    assert "clamp(38.4px, 12vw, 86.4px)" in css
    for var in ("--hw-stroke", "--hw-drawing", "--hw-outline", "--btn-bg", "--btn-text", "--accent-ring"):
        assert var in css

    model = create_model(None, course=load_course_config(ROOT / "examples" / "starter"))
    assert 'lang="zh-Hans"' in model.templates[0]["afmt"]
    assert 'lang="zh-Hans"' in model.templates[1]["qfmt"]
    assert 'lang="zh-Hans"' in model.templates[1]["afmt"]

    for path in (ROOT / "templates").glob("*.html"):
        html_text = path.read_text(encoding="utf-8")
        # Non-JS <script type="..." src="..."> deadlocks Anki reviewer.js!
        assert not re.search(r'<script[^>]*\btype="[^"]+"[^>]*\bsrc=', html_text)
        assert not re.search(r'<script[^>]*\bsrc=[^>]*\btype="[^"]+"', html_text)


def test_starter_prompts_and_context_do_not_reveal_cjk_characters_to_write():
    records = read_course_tsv(ROOT / "examples" / "starter" / "cards.tsv")
    for record in records:
        target = effective_writing_target(record)
        answer_characters = {char for char in target if is_cjk(char)}
        revealed_prompt = {char for char in record.russian if is_cjk(char)}
        revealed_context = {char for char in record.context if is_cjk(char)}
        assert not (answer_characters & revealed_prompt), record.uid
        assert not (answer_characters & revealed_context), record.uid
