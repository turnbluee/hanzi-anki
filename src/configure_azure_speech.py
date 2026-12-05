"""Store Azure Speech credentials privately and verify them with one word."""

from __future__ import annotations

import getpass
import json
import os
import sys
import tempfile
from pathlib import Path

from azure_speech import (
    CONFIG_PATH,
    AzureSpeechConfig,
    synthesize_word,
    validate_region,
)


def main() -> int:
    print("Ключ сохраняется только локально в private/ и не попадает в колоду или Git.")
    try:
        region = validate_region(input("Регион Speech Resource [westeurope]: ").strip() or "westeurope")
    except ValueError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    key = getpass.getpass("Azure Speech key: ").strip()
    if not key:
        print("Ключ не введён.", file=sys.stderr)
        return 1

    try:
        content = synthesize_word("键盘", "jian4pan2", AzureSpeechConfig(key=key, region=region))
    except RuntimeError as exc:
        print(f"Проверка не прошла, существующие настройки не изменены: {exc}", file=sys.stderr)
        return 1

    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=CONFIG_PATH.parent, prefix=".azure-speech-", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"region": region, "key": key}, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp_path, CONFIG_PATH)
        os.chmod(CONFIG_PATH, 0o600)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    check_path = CONFIG_PATH.parent / "azure-speech-check-jianpan.mp3"
    check_path.write_bytes(content)
    print(f"Azure Speech работает. Настройки сохранены, проверочная запись: {check_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
