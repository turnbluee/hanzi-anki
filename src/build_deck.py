"""Сборка офлайн-пакетов Anki для курсов hanzi-anki."""

from __future__ import annotations

import html
import itertools
import json
import os
import re
import sqlite3
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

import genanki

from audio import AudioFile
from build_assets import (
    DATA_PACKAGE,
    DEFAULT_OUTPUT,
    build_assets,
    build_font_asset,
    resolve_card_script,
    resolve_templates_dir,
)
from course import (
    CourseConfig,
    course_guid,
    course_model_id,
    course_model_name,
    effective_pinyin_accepted,
    effective_russian_accepted,
    effective_writing_target,
)
from validators import CardRecord, ValidationError

ROOT = Path(__file__).resolve().parents[1]

UNIVERSAL_FIELDS = (
    "UID",
    "Hanzi",
    "WritingTarget",
    "Pinyin",
    "PinyinAccepted",
    "Russian",
    "RussianAccepted",
    "Context",
    "Notes",
    "Audio",
    "TranslateEnabled",
)

FONT_FORMAT_BY_SUFFIX = {
    ".woff2": "woff2",
    ".woff": "woff",
    ".ttf": "truetype",
    ".otf": "opentype",
}

TEMPLATE_MEDIA_NAMES = frozenset({
    "_card.js",
    "_hanzi-data.js",
    "_hanzi-writer.min.js",
    "_handwriting.woff2",
})


class RoutedCard(genanki.Card):
    """Сохраняет номер шаблона, размещая карточку в нужной колоде и порядке."""

    def __init__(self, card: genanki.Card, target_deck_id: int, due: int = 0):
        super().__init__(card.ord, card.suspend)
        self.target_deck_id = target_deck_id
        self.card_due = due

    def write_to_db(self, cursor, timestamp, deck_id, note_id, id_gen, due=0):
        super().write_to_db(cursor, timestamp, self.target_deck_id, note_id, id_gen, self.card_due or due)


_SOUND_TAG_PREFIX_RE = re.compile(r"\[(?=sound:)", re.IGNORECASE)


def _escape_note_field(value: str) -> str:
    """Экранировать HTML и нейтрализовать случайные [sound:...] в текстовых полях."""
    escaped = html.escape(value, quote=False)
    return _SOUND_TAG_PREFIX_RE.sub("&#91;", escaped)


def _escape_template_literal(value: str) -> str:
    """Безопасно подставить строку в HTML-шаблон Anki без XSS, Mustache и [sound:...]-инъекций."""
    escaped = (
        html.escape(value, quote=True)
        .replace("{{", "&#123;&#123;")
        .replace("}}", "&#125;&#125;")
    )
    return _SOUND_TAG_PREFIX_RE.sub("&#91;", escaped)
def read_template(name: str) -> str:
    return (resolve_templates_dir() / name).read_text(encoding="utf-8")


def media_names(media: list[Path]) -> dict[str, str]:
    """Map template media names like _card.js to their hashed build names."""
    mapping: dict[str, str] = {}
    for path in media:
        plain = re.sub(r"-[0-9a-f]{10}(?=\.)", "", path.name, count=1)
        if plain in TEMPLATE_MEDIA_NAMES:
            mapping[plain] = path.name
        elif re.fullmatch(r"_handwriting-[0-9a-f]{10}\.(?:woff2|woff|ttf|otf)", path.name):
            mapping["_handwriting.woff2"] = path.name
    return mapping


def _hanzi_display_html(kind: str, *, with_font: bool) -> str:
    base_class = "prompt hanzi-prompt" if kind == "prompt" else "answer-hanzi"
    if not with_font:
        return f'<div class="{base_class}"><span class="hanzi-standard" lang="zh-Hans">{{{{Hanzi}}}}</span></div>'
    return (
        f'<div class="{base_class} hanzi-comparison">\n'
        '    <span class="hanzi-standard" lang="zh-Hans">{{Hanzi}}</span>\n'
        '    <span class="hanzi-separator" aria-hidden="true">│</span>\n'
        '    <span class="hanzi-handwritten" lang="zh-Hans" aria-hidden="true">{{Hanzi}}</span>\n'
        '  </div>'
    )


def _render_css(
    names: dict[str, str],
    *,
    require_hashed: bool,
    with_font: bool,
) -> str:
    css = read_template("style.css")
    if not with_font:
        css = re.sub(r"@font-face\s*\{[^}]*\}\s*", "", css, count=1)
        css = re.sub(r"\.hanzi-handwritten\s*\{[^}]*\}\s*", "", css, count=1)
        return css

    font_hashed = names.get("_handwriting.woff2")
    if font_hashed:
        css = css.replace('url("_handwriting.woff2")', f'url("{font_hashed}")')
        suffix = Path(font_hashed).suffix.lower()
        fmt = FONT_FORMAT_BY_SUFFIX.get(suffix, "woff2")
        css = css.replace('format("woff2")', f'format("{fmt}")')
        font_tag = re.sub(r"[^0-9a-f]", "", Path(font_hashed).stem.rsplit("-", 1)[-1]) or "custom"
        css = css.replace('"Anki KaiTi"', f'"Anki Handwriting {font_tag}"')
    elif require_hashed:
        raise RuntimeError("В style.css не подставлены медиафайлы: _handwriting.woff2")

    if require_hashed:
        unresolved_css = [plain for plain in TEMPLATE_MEDIA_NAMES if f'url("{plain}")' in css]
        if unresolved_css:
            raise RuntimeError(f"В style.css не подставлены медиафайлы: {', '.join(unresolved_css)}")
    return css


def create_model(
    media: list[Path] | None,
    *,
    course: CourseConfig,
) -> genanki.Model:
    with_font = course.font_path is not None
    names = media_names(media or [])
    require_hashed = media is not None

    def template(name: str) -> str:
        text = read_template(name)
        text = text.replace("__HANZI_DISPLAY_PROMPT__", _hanzi_display_html("prompt", with_font=with_font))
        text = text.replace("__HANZI_DISPLAY_ANSWER__", _hanzi_display_html("answer", with_font=with_font))
        text = text.replace("__COURSE_ID__", _escape_template_literal(course.course_id))
        for plain, hashed in names.items():
            text = text.replace(f'src="{plain}"', f'src="{hashed}"')
            text = text.replace(f'data-src="{plain}"', f'data-src="{hashed}"')
        if require_hashed:
            unresolved = [
                plain
                for plain in TEMPLATE_MEDIA_NAMES
                if f'src="{plain}"' in text or f'data-src="{plain}"' in text
            ]
            if unresolved:
                raise RuntimeError(f"В шаблоне {name} не подставлены медиафайлы: {', '.join(unresolved)}")
        return text.replace("__DECK_VERSION__", _escape_template_literal(course.version))

    css = _render_css(names, require_hashed=require_hashed, with_font=with_font)
    return genanki.Model(
        course_model_id(course),
        course_model_name(course),
        fields=[{"name": name} for name in UNIVERSAL_FIELDS],
        templates=[
            {
                "name": "Russian → Chinese",
                "qfmt": template("ru_to_zh_front.html"),
                "afmt": template("ru_to_zh_back.html"),
            },
            {
                "name": "Chinese → Russian",
                "qfmt": template("zh_to_ru_front.html"),
                "afmt": template("zh_to_ru_back.html"),
            },
        ],
        css=css,
        model_type=genanki.Model.FRONT_BACK,
    )


def stable_guid(uid: str, *, namespace: str) -> str:
    return genanki.guid_for(namespace, uid)


def _audio_button_html(filename: str) -> str:
    quoted_src = html.escape(urllib.parse.quote(filename, safe="_.-~"), quote=True)
    return (
        '<div class="pronunciation-audio">Произношение: '
        '<button type="button" class="pronunciation-play" '
        'aria-label="Воспроизвести произношение">▶</button>'
        f'<audio preload="none" src="{quoted_src}"></audio></div>'
    )


def _sanitize_tag(value: str) -> str:
    return re.sub(r"\s+", "_", value.strip())


def create_deck(
    records: list[CardRecord],
    deck_id: int,
    deck_name: str,
    model: genanki.Model,
    audio_files: dict[str, AudioFile] | None = None,
    *,
    translation_deck_id: int,
    course: CourseConfig,
    due_by_uid: dict[str, int] | None = None,
) -> genanki.Deck:
    writing_enabled = "writing" in course.directions
    translation_enabled = "translation" in course.directions

    deck = genanki.Deck(deck_id, deck_name)
    for position, record in enumerate(records, start=1):
        card_due = due_by_uid.get(record.uid, position) if due_by_uid else position
        audio_html = (
            _audio_button_html(audio_files[record.uid].path.name)
            if audio_files and record.uid in audio_files
            else ""
        )
        writing_target = effective_writing_target(record) if writing_enabled else ""
        tags = [f"kind::{record.kind}"]
        if record.group:
            tags.append(f"group::{_sanitize_tag(record.group)}")
        note = genanki.Note(
            model=model,
            fields=[
                _escape_note_field(record.uid),
                _escape_note_field(record.hanzi),
                _escape_note_field(writing_target),
                _escape_note_field(record.pinyin),
                _escape_note_field(effective_pinyin_accepted(record)),
                _escape_note_field(record.russian),
                _escape_note_field(effective_russian_accepted(record)),
                _escape_note_field(record.context),
                _escape_note_field(record.notes),
                audio_html,
                "1" if translation_enabled else "",
            ],
            tags=tags,
            guid=course_guid(course, record.uid),
        )
        note.cards = [
            RoutedCard(card, deck_id if card.ord == 0 else translation_deck_id, due=card_due)
            for card in note.cards
        ]
        deck.add_note(note)
    return deck


def build_shared_media(
    records: list[CardRecord],
    assets_dir: Path = DEFAULT_OUTPUT,
    *,
    course: CourseConfig,
    data_package: Path = DATA_PACKAGE,
) -> list[Path]:
    """Build shared JS/CSS/font assets once for all packages of a course."""
    writing_enabled = "writing" in course.directions
    media = build_assets(
        records,
        output_dir=assets_dir,
        data_package=data_package,
        card_script=resolve_card_script(),
        strict_all_hanzi=False,
        writing_enabled=writing_enabled,
    )
    if course.font_path is not None:
        media.append(build_font_asset(records, output_dir=assets_dir, font_path=course.font_path))
    return media


def _write_apkg_atomic(package: genanki.Package, output_path: Path) -> None:
    """Упаковать .apkg без утечки временного SQLite-файла genanki и с атомарной заменой."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_apkg_name = tempfile.mkstemp(dir=output_path.parent, prefix=f".{output_path.stem}-", suffix=".apkg.tmp")
    os.close(fd)
    tmp_apkg = Path(tmp_apkg_name)
    try:
        with tempfile.TemporaryDirectory() as db_tmp:
            db_path = Path(db_tmp) / "collection.anki2"
            conn = sqlite3.connect(db_path)
            try:
                cursor = conn.cursor()
                timestamp = time.time()
                id_gen = itertools.count(int(timestamp * 1000))
                package.write_to_db(cursor, timestamp, id_gen)
                conn.commit()
            finally:
                conn.close()

            with zipfile.ZipFile(tmp_apkg, "w", compression=zipfile.ZIP_DEFLATED) as outzip:
                outzip.write(db_path, "collection.anki2")
                media_index = dict(enumerate(package.media_files))
                media_json = {idx: os.path.basename(path) for idx, path in media_index.items()}
                outzip.writestr("media", json.dumps(media_json))
                for idx, path in media_index.items():
                    outzip.write(path, str(idx))
        os.replace(tmp_apkg, output_path)
    except BaseException:
        tmp_apkg.unlink(missing_ok=True)
        raise


def build_package(
    deck_specs: list[tuple[list[CardRecord], int, str]],
    output_path: Path,
    asset_records: list[CardRecord] | None = None,
    audio_files: dict[str, AudioFile] | None = None,
    *,
    translation_decks: dict[int, tuple[int, str]],
    assets_dir: Path = DEFAULT_OUTPUT,
    shared_media: list[Path] | None = None,
    course: CourseConfig,
    due_by_uid: dict[str, int] | None = None,
) -> Path:
    """Build a package; all packages of one course share one note type and stroke data."""
    records = [record for deck_records, _, _ in deck_specs for record in deck_records]
    if not records:
        raise ValidationError("Нельзя собрать пакет без записей")
    uids = [record.uid for record in records]
    if len(uids) != len(set(uids)):
        raise ValidationError("Одна запись попала в несколько наборов одного пакета")
    base_shared_media = (
        list(shared_media)
        if shared_media is not None
        else build_shared_media(asset_records or records, assets_dir=assets_dir, course=course)
    )
    # Шаблонизатор получает только проверенные служебные ассеты, чтобы аудиоманифест не мог
    # подменить _card.js / _hanzi-data.js / _hanzi-writer.min.js / _handwriting.*.
    model = create_model(base_shared_media, course=course)

    package_audio = [audio_files[record.uid].path for record in records if audio_files and record.uid in audio_files]
    media_by_name_cf: dict[str, Path] = {}
    deduped_media: list[Path] = []
    for path in (*base_shared_media, *package_audio):
        name_cf = path.name.casefold()
        existing = media_by_name_cf.get(name_cf)
        if existing is None:
            media_by_name_cf[name_cf] = path
            deduped_media.append(path)
        elif existing.name != path.name or (
            existing.resolve() != path.resolve() and existing.read_bytes() != path.read_bytes()
        ):
            raise ValidationError(
                f"Конфликт имён медиафайлов в пакете: {path.name!r} конфликтует с {existing.name!r} "
                f"({existing} и {path})"
            )
    media = deduped_media
    writing_enabled = "writing" in course.directions
    translation_enabled = "translation" in course.directions

    decks = []
    for deck_records, deck_id, deck_name in deck_specs:
        translation_id, translation_name = translation_decks[deck_id]
        has_writing_cards = writing_enabled and any(effective_writing_target(record) for record in deck_records)
        if has_writing_cards:
            primary_deck = create_deck(
                deck_records,
                deck_id,
                deck_name,
                model,
                audio_files,
                translation_deck_id=translation_id,
                course=course,
                due_by_uid=due_by_uid,
            )
            decks.append(primary_deck)
            if translation_enabled:
                # Запись сериализуется только один раз; вторая колода содержит её ord=1.
                decks.append(genanki.Deck(translation_id, translation_name))
        else:
            decks.append(
                create_deck(
                    deck_records,
                    translation_id,
                    translation_name,
                    model,
                    audio_files,
                    translation_deck_id=translation_id,
                    course=course,
                    due_by_uid=due_by_uid,
                )
            )
    package = genanki.Package(decks, media_files=[str(path) for path in media])
    _write_apkg_atomic(package, output_path)
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise RuntimeError(f"Сборка не создала непустой файл {output_path}")
    return output_path
