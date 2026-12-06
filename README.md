# hanzi-anki — генератор офлайн-колод Anki для китайского языка

[![CI](https://github.com/turnbluee/hanzi-anki/actions/workflows/ci.yml/badge.svg)](https://github.com/turnbluee/hanzi-anki/actions/workflows/ci.yml)
[![Studio](https://github.com/turnbluee/hanzi-anki/actions/workflows/pages.yml/badge.svg)](https://turnbluee.github.io/hanzi-anki/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Инструмент превращает подготовленный автором словарь (`cards.tsv`) в офлайн-колоду Anki с проверкой ответов, рукописной прописью и обновлениями без потери прогресса.

- **Без терминала (в браузере):** откройте веб-конструктор **[hanzi-anki Studio](https://turnbluee.github.io/hanzi-anki/)** — таблица карточек, вставка из Excel / Google Sheets, прикрепление MP3, проверка и скачивание готового `.apkg` прямо в браузере (через Pyodide, данные никуда не отправляются).
- **Из командной строки (CLI):** установка одной командой (`pip install`), `hanzi-anki init / check / build` без Node.js и API-ключей.
- **Эталонный курс:** готовые колоды курса МФТИ A1 (438 записей, 876 карточек, озвучка и шрифт KaiTi) публикуются в отдельном репозитории [turnbluee/chinese-ru-anki](https://github.com/turnbluee/chinese-ru-anki).

Текущая версия генератора: **`hanzi-anki` v0.4.4**.

---

## Как работают карточки

У каждой записи до двух направлений в отдельных подколодах:

- **«Письмо» (русский → китайский):** написать иероглифы от руки (мышью, планшетом, пальцем или стилусом) и ввести pinyin. «Стереть» очищает квадраты; «Следующая черта» подсвечивает одну забытую черту; «Подсказка» показывает pinyin и порядок черт и оставляет контур для обводки. Ответ после любой подсказки засчитывается как «с подсказкой».
- **«Перевод» (китайский → русский):** ввести перевод и pinyin. Если для курса подключён локальный учебный шрифт (`[font]`), рядом через «│» показываются печатное и рукописное начертания; без дополнительного шрифта отображается чистая печатная форма и SVG-пропись.

На обороте pinyin выводится с диакритикой и в числовом виде (`nǐ hǎo · ni3hao3`), а кнопка «Порядок черт» проигрывает анимацию прямо на обороте. Если перевернуть карточку без нажатия «Проверить», введённый черновик проверится автоматически.

Рукописный ввод проверяется через [Hanzi Writer](https://hanziwriter.org/) с учётом порядка и направления черт (в светлой и тёмной темах). Карточки собраны для полностью офлайн-работы в Anki Desktop, AnkiDroid и AnkiMobile. Оценку Anki (Again / Hard / Good / Easy) пользователь всегда выбирает вручную.

---

## Быстрый старт: создать свой курс

Генератор ставится как обычный Python-пакет (`Python 3.11+`; для установки напрямую из GitHub также нужен `Git`), включает офлайн-данные порядка черт (9574 иероглифа) и не требует Node.js, npm или API-ключей.

```bash
python -m pip install "git+https://github.com/turnbluee/hanzi-anki.git"
# Или из локального клона репозитория:
# python -m pip install .

hanzi-anki init my-chinese --name "Мой китайский"
hanzi-anki check my-chinese
hanzi-anki build my-chinese
```

Команда `init` создаёт папку `my-chinese/` с уникальным постоянным `course_id`, файлом настроек `course.toml` и стартовым словарём `cards.tsv`. Готовый пакет появится в `my-chinese/dist/my-chinese.apkg` — его можно импортировать в Anki рядом с другими курсами: типы записей, колоды, медиафайлы и черновики полностью изолированы.

Готовый расширенный пример из 6 записей (слова, альтернативное чтение `谁`, контекст `得`, боковой ключ `亻`) лежит в [`examples/starter/`](examples/starter/).

### Извлечение озвучки из готового `.apkg`

Если вы развиваете уже существующий курс со звуком, `bootstrap-audio` извлечёт MP3 и создаст `manifest.json` из готового `.apkg`:

```bash
hanzi-anki bootstrap-audio --package path/to/course.apkg --input cards.tsv --output-dir audio
```

---

## Формат `cards.tsv`

Обычный UTF-8 TSV (колонки через табуляцию). Для первой сборки достаточно **4 обязательных колонок**:

```text
uid	hanzi	pinyin	russian
tea	茶	cha2	чай
```

Все поддерживаемые необязательные колонки:

| Колонка | Назначение |
|---|---|
| `kind` | `word` (по умолчанию) или `radical` (передаётся в теги Anki `kind::word` / `kind::radical`) |
| `writing_target` | Точная последовательность знаков для прописи (например, `亻` для `人 / 亻`). Значение `-` отключает карточку письма для этой записи |
| `pinyin_accepted` | Дополнительные допустимые чтения через `\|` (например, `shui2` для `谁`). Основной `pinyin` принимается автоматически |
| `russian_accepted` | Дополнительные допустимые переводы через `\|`. Основной `russian` принимается автоматически |
| `context` | Уточнение на лицевой стороне (например, для омонимов `得` или ключей; не должно раскрывать целевой иероглиф в письме) |
| `notes` | Пояснения и примеры на обороте карточки |
| `group` | Урок, тема или раздел (поддерживает иерархию через `::`, например `Слова::Урок 1`) |
| `audio` | Путь к локальному MP3 относительно папки курса (имеет приоритет над `[audio] manifest`); при отсутствии карточка собирается без кнопки звука |

Принцип качества: одна строка проверяет одно значение. Для `谁` (`shei2|shui2`) допустимы два чтения в одной строке; для разных значений с разными чтениями (например, `得` `dei3` и `de0`) заведите отдельные строки и уточните их через `context`.

---

## Настройки `course.toml`

```toml
schema_version = 1
course_id = "38a0a13c-89e6-41f0-ad70-742c8bbcce92"
name = "Мой китайский"
version = "1.0.0"
deck_root = "Мой китайский [38a0a13c]"
source = "cards.tsv"
directions = ["writing", "translation"]

[layout]
group_subdecks = true
group_packages = false
# Необязательно: явные имена файлов для погрупповых .apkg
# [layout.package_names]
# "Урок 1" = "my-course-lesson-01"

[validation]
error_codes = []
require_audio = false

# Необязательно: локальный шрифт включает сравнение печатного и рукописного начертаний.
# [font]
# path = "fonts/handwriting.woff2"

# Необязательно: внешний манифест озвучек (например, после bootstrap-audio).
# [audio]
# manifest = "audio/manifest.json"
```

- `course_id` (канонический UUID в нижнем регистре) и `deck_root` после публикации не меняйте — по ним Anki узнаёт карточки и сохраняет прогресс при обновлениях.
- `directions` принимает `["writing", "translation"]`, `["translation"]` или `["writing"]`.
- `hanzi-anki check <dir>` проверяет ошибки сборки (схема, дубли UID, pinyin, наличие данных прописи, шрифт, аудио) и выводит замечания к качеству (`ambiguous-prompt`, `ambiguous-hanzi`, `duplicate-accepted`, `context-reveals-hanzi`). Замечания можно перевести в ошибки через `validation.error_codes` или флаг `--strict`.

---

## Правила Pinyin и ввод ответов

### Pinyin

Только цифры тонов, строчными буквами, без пробелов:

```text
ni3  zhi1dao4  xue2sheng0  ke3'ai4  lv3xing2  zhe4r  zher4
```

- нейтральный тон — `0` (не `5` и не пропуск);
- `ü` хранится как `v`; при ответе принимаются `v`, `ü` и `u:`;
- эризация поддерживается в обеих нотациях (`zhe4r` и `zher4` → `zhèr`, `yi1dian3r` и `yi1dianr3` → `yī diǎnr`; при проверке ответа обе формы взаимозаменяемы).

### Раскладка при вводе и мобильные клиенты

- На компьютере при открытии карточки «Перевод» курсор сразу в поле перевода. В «Переводе» физические клавиши автоматически читаются как русская ЙЦУКЕН, а в Pinyin — как английская QWERTY (если среди допустимых переводов есть латиница вроде `USB` или `Huawei`, поле «Перевод» использует системную раскладку RU/EN). Клавиша **F8** на обороте повторно воспроизводит аудио.
- На телефоне системная раскладка клавиатуры не перехватывается. В карточке «Перевод» клавиша Enter («Далее») переносит фокус из поля перевода в Pinyin, а Enter («Готово») в Pinyin проверяет ответ: при полностью правильном ответе сразу открывается оборот карточки, при ошибке фокус переходит на кнопку «Проверить». Кнопка «Проверить» при полностью правильном ответе также сразу открывает оборот.

---

## Разработка генератора

Для разработки и запуска тестов нужны Git, Python 3.11+ и Node.js (для JS-тестов и обновления vendor-пакета Hanzi Writer):

```bash
git clone https://github.com/turnbluee/hanzi-anki.git
cd hanzi-anki
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
make install
make validate
make test
make build-starter
```

Для интеграционных тестов настоящим импортёром Anki установите `python -m pip install -e ".[anki-test]"` и повторите `pytest`. Подробная инструкция для разработчиков — в [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Устройство проекта и лицензии

- `src/hanzi_anki/` и `pyproject.toml` — устанавливаемый CLI-пакет `hanzi-anki` (`init`, `check`, `build`, `bootstrap-audio`) и `web_bridge.py` для Pyodide.
- `studio/` и `scripts/build_studio.py` — веб-конструктор [hanzi-anki Studio](https://turnbluee.github.io/hanzi-anki/) (работает в браузере через Pyodide без сервера).
- `src/` — ядро генератора (`course.py`, `build_course.py`, `build_deck.py`, `build_assets.py`, `pinyin.py`, `validators.py`) и утилиты аудио (`audio.py`, `bootstrap_audio.py`, `download_audio.py`, `azure_speech.py`).
- `examples/starter/` — автономный стартовый курс-пример.
- `templates/`, `web/card.js` — 11-польный набор шаблонов Anki и клиентская логика карточек.
- `assets/vendor/` — офлайн-бандл `hanzi-writer@3.7.3` (MIT) и `hanzi-writer-data@2.0.1` (Make Me a Hanzi / Arphic Public License) с SHA-256 и полными текстами лицензий.
- `tests/` — тесты Python (включая реальный импортёр Anki) и JavaScript.

Код генератора распространяется под лицензией [MIT](LICENSE). Сторонние библиотеки и данные порядка черт в `assets/vendor/` сохраняют свои исходные лицензии и включаются в каждый собранный `.apkg`.
