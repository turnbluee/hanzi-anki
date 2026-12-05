# Стартовый пример курса

Минимальный пример курса из 6 записей: обычные слова (`茶`, `你好`, `谢谢`), слово с двумя допустимыми чтениями (`谁`: `shei2` / `shui2`), слово с контекстом (`得`) и ключ с явной целью письма (`人 / 亻` → писать `亻`).

## Как проверить и собрать

```bash
hanzi-anki check examples/starter --strict
hanzi-anki build examples/starter
```

Готовый файл появится в `examples/starter/dist/starter.apkg`.

## Как сделать собственный курс

Лучше создать курс командой `init` — она сразу сгенерирует уникальные `course_id` и `deck_root`:

```bash
hanzi-anki init my-chinese --name "Мой китайский"
hanzi-anki check my-chinese
hanzi-anki build my-chinese
```

> **Важно:** если вы копируете папку `examples/starter/` вручную вместо `hanzi-anki init`, обязательно задайте в `course.toml` новый уникальный `course_id` (UUID в нижнем регистре) и свой `deck_root`, иначе при импорте в Anki карточки нового курса перезапишут стартовый пример.
