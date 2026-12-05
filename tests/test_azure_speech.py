import json
from pathlib import Path

import pytest

from azure_speech import (
    AzureSpeechConfig,
    build_ssml,
    load_config,
    pinyin_to_azure_sapi,
)


@pytest.mark.parametrize(
    ("pinyin", "expected"),
    [
        ("jian4pan2", "jian 4 pan 2"),
        ("zhi1dao4", "zhi 1 dao 4"),
        ("ke3'ai4", "ke 3 ai 4"),
        ("nv3", "nv 3"),
        ("nü3", "nv 3"),
        ("ma0", "ma 5"),
    ],
)
def test_pinyin_is_converted_to_azure_sapi(pinyin: str, expected: str):
    assert pinyin_to_azure_sapi(pinyin) == expected


@pytest.mark.parametrize("pinyin", ["ma5", "ma", "zhi1 dao4", ""])
def test_invalid_project_pinyin_is_not_sent_to_azure(pinyin: str):
    with pytest.raises(ValueError):
        pinyin_to_azure_sapi(pinyin)


def test_ssml_fixes_pronunciation_and_escapes_text():
    ssml = build_ssml("键盘 &", "jian4pan2")
    assert 'name="zh-CN-XiaoxiaoNeural"' in ssml
    assert 'alphabet="sapi"' in ssml
    assert 'ph="jian 4 pan 2"' in ssml
    assert "键盘 &amp;" in ssml


def test_private_config_can_be_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AZURE_SPEECH_KEY", raising=False)
    monkeypatch.delenv("AZURE_SPEECH_REGION", raising=False)
    path = tmp_path / "azure.json"
    path.write_text(json.dumps({"key": "secret", "region": "WestEurope"}), encoding="utf-8")
    assert load_config(path) == AzureSpeechConfig(key="secret", region="westeurope")
