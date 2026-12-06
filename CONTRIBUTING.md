# Руководство разработчика `hanzi-anki`

Этот файл предназначен для тех, кто дорабатывает сам генератор `hanzi-anki` (ядро, CLI, шаблоны, `web/card.js`, vendor-ассеты). Инструкция для авторов курсов — в [README.md](README.md).

## Настройка окружения

```bash
git clone https://github.com/turnbluee/hanzi-anki.git
cd hanzi-anki
python -m venv .venv
source .venv/bin/activate
make install
python -m pip install -e ".[anki-test]"
```

## Инварианты архитектуры

1. **Единый 11-польный формат модели Anki:** `UID`, `Hanzi`, `WritingTarget`, `Pinyin`, `PinyinAccepted`, `Russian`, `RussianAccepted`, `Context`, `Notes`, `Audio`, `TranslateEnabled`.
2. **Полная изоляция курсов:** каждый курс получает собственные `model_id`, `deck_id`, `guid` (через `course_id`), медиафайлы с content-hash, `HANZI_DATA_BY_SRC` и ключи `sessionStorage`.
3. **Совместимость обновлений:** не меняйте алгоритмы вычисления `model_id`, `deck_id` и `guid` для `schema_version = 1`; не меняйте порядок полей и шаблонов (ord `0` — Письмо, ord `1` — Перевод).
4. **Строго офлайн:** в `templates/`, `web/card.js` и собранных `.apkg` не должно быть `http://` / `https://`.
5. **Anki SRS не подменяется:** оценки Again / Hard / Good / Easy пользователь всегда выбирает сам.
6. **Pinyin:** нейтральный тон — `0` (не `5`), каноническая `ü` — `v`, эрхуа поддерживается в обеих нотациях (`zhe4r` / `zher4`).

## Проверка перед коммитом

```bash
python -m ruff check src scripts tests
python src/validators.py examples/starter/cards.tsv
python src/build_course.py check examples/starter --strict
python -m pytest -v
npm test
```

Также полезно проверить чистую установку wheel без репозитория:

```bash
python -m pip install .
hanzi-anki --version
```

## Обновление `assets/vendor/`

Офлайн-бандл `hanzi-writer.min.js` и `hanzi-writer-data.zip` (с SHA-256 и полными текстами лицензий MIT + Arphic Public License) обновляется из `node_modules/` командой:

```bash
make vendor
```
