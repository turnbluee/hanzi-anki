# Инструкции для агентов (`hanzi-anki`)

Это репозиторий универсального офлайн-генератора колод Anki для китайского языка `hanzi-anki` (Python CLI + шаблоны + JS).

## Базовые инварианты

1. **Язык:** интерфейс карточек, сообщения валидации, ошибки CLI и документация — на русском языке.
2. **Pinyin:** только цифры тонов, нейтральный тон — `0` (никогда `5`), `ü` — `v`; эрхуа принимается как `zhe4r` и `zher4`.
3. **Строго офлайн:** в `templates/`, `web/card.js` и собранных `.apkg` не должно быть внешних `http://` / `https://`.
4. **Не подменять SRS Anki:** автонажатия Again / Hard / Good / Easy запрещены.
5. **Совместимость `schema_version = 1`:** не менять `model_id`, `deck_id`, `guid` и порядок 11 полей / 2 шаблонов (`0` = Письмо, `1` = Перевод).
6. **Независимость от конкретных курсов:** в `hanzi-anki` не должно быть жёстких ссылок на отдельные курсы вроде МФТИ; для примеров и тестов используется `examples/starter/` и временные курсы.
7. **Не коммитить:** `node_modules/`, `.venv/`, `assets/generated/`, `dist/`, `private/`, `build/`, `*.egg-info/`.

## Обязательная проверка перед коммитом

```bash
python -m ruff check src tests
python src/validators.py examples/starter/cards.tsv
python src/build_course.py check examples/starter --strict
python -m pytest -v
npm test
```
