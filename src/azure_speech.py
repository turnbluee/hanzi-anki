"""Azure Speech synthesis with pronunciation fixed by the card's pinyin."""

from __future__ import annotations

import http.client
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from audio import ROOT
from pinyin import _NON_ERHUA_BASES, VALID_SYLLABLES, canonicalize_erhua

AZURE_VOICE = "zh-CN-XiaoxiaoNeural"
AZURE_OUTPUT_FORMAT = "audio-48khz-192kbitrate-mono-mp3"
CONFIG_PATH = ROOT / "private" / "azure-speech.json"
PROJECT_NEUTRAL_TONE = "0"
# Azure's external zh-CN SAPI protocol calls the neutral tone 5. Project data,
# validation, UI, and manifests continue to use the canonical project value 0.
AZURE_SAPI_NEUTRAL_TONE = "5"
PINYIN_SYLLABLE = re.compile(r"([a-zv]+)([0-4])")


@dataclass(frozen=True)
class AzureSpeechConfig:
    key: str
    region: str

    @property
    def endpoint(self) -> str:
        return f"https://{self.region}.tts.speech.microsoft.com/cognitiveservices/v1"


def validate_region(region: str) -> str:
    normalized = region.strip().lower()
    if not re.fullmatch(r"[a-z0-9-]+", normalized):
        raise ValueError(f"Некорректный регион Azure Speech: {region!r}")
    return normalized


def load_config(config_path: Path = CONFIG_PATH) -> AzureSpeechConfig:
    key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
    region = os.environ.get("AZURE_SPEECH_REGION", "").strip()
    if key or region:
        if not key or not region:
            raise RuntimeError(
                "Нужно задать обе переменные: AZURE_SPEECH_KEY и AZURE_SPEECH_REGION"
            )
        return AzureSpeechConfig(key=key, region=validate_region(region))

    if not config_path.is_file():
        raise RuntimeError(
            f"Нет настроек Azure Speech: {config_path}. "
            "Запустите python src/configure_azure_speech.py"
        )
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось прочитать {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        data = {}
    raw_key = data.get("key")
    raw_region = data.get("region")
    if not isinstance(raw_key, str) or not isinstance(raw_region, str):
        raise RuntimeError(f"В {config_path} поля key и region должны быть строками")  # noqa: TRY004
    key = raw_key.strip()
    region = raw_region.strip()
    if not key or not region:
        raise RuntimeError(f"В {config_path} отсутствуют key или region")
    return AzureSpeechConfig(key=key, region=validate_region(region))


_CURLY_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "＇": "'"})


def pinyin_to_azure_sapi(pinyin: str) -> str:
    """Convert canonical numeric pinyin to Azure's external SAPI phone set."""
    composed = unicodedata.normalize("NFC", pinyin)
    normalized = canonicalize_erhua(
        composed.strip().lower().translate(_CURLY_APOSTROPHES).replace("u:", "v").replace("ü", "v")
    )
    result: list[str] = []
    position = 0
    for match in PINYIN_SYLLABLE.finditer(normalized):
        separator = normalized[position : match.start()]
        allowed_separators = {""} if position == 0 else {"", "'"}
        if separator not in allowed_separators:
            raise ValueError(f"Неподдерживаемый pinyin для Azure Speech: {pinyin!r}")
        syllable, tone = match.groups()
        azure_tone = AZURE_SAPI_NEUTRAL_TONE if tone == PROJECT_NEUTRAL_TONE else tone
        if syllable in VALID_SYLLABLES:
            result.extend((syllable, azure_tone))
        elif syllable.endswith("r") and syllable[:-1] in VALID_SYLLABLES and syllable[:-1] not in _NON_ERHUA_BASES:
            result.extend((syllable[:-1], "r", azure_tone))
        else:
            raise ValueError(f"Неподдерживаемый слог pinyin для Azure Speech: {pinyin!r}")
        position = match.end()
    if not result or position != len(normalized):
        raise ValueError(f"Неподдерживаемый pinyin для Azure Speech: {pinyin!r}")
    return " ".join(result)


def build_ssml(hanzi: str, pinyin: str, voice: str = AZURE_VOICE) -> str:
    pronunciation = pinyin_to_azure_sapi(pinyin)
    return (
        '<speak version="1.0" xml:lang="zh-CN">'
        f"<voice name={quoteattr(voice)}>"
        f'<phoneme alphabet="sapi" ph={quoteattr(pronunciation)}>{escape(hanzi)}</phoneme>'
        "</voice></speak>"
    )


def synthesize_ssml(
    ssml: str,
    config: AzureSpeechConfig,
    output_format: str = AZURE_OUTPUT_FORMAT,
    attempts: int = 3,
) -> bytes:
    request = urllib.request.Request(
        config.endpoint,
        data=ssml.encode("utf-8"),
        headers={
            "Ocp-Apim-Subscription-Key": config.key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": output_format,
            "User-Agent": "hanzi-anki",
        },
        method="POST",
    )
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            try:
                with exc:
                    message = exc.read().decode("utf-8", errors="replace").strip()
            except (OSError, http.client.HTTPException):
                message = ""
            last_error = RuntimeError(
                f"Azure Speech вернул HTTP {exc.code}: {message[:500] or exc.reason}"
            )
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                break
        except (OSError, urllib.error.URLError, http.client.HTTPException) as exc:
            last_error = exc
        if attempt + 1 < attempts:
            time.sleep(1 + attempt * 2)
    raise RuntimeError(f"Не удалось получить аудио Azure Speech: {last_error}")


def synthesize_word(hanzi: str, pinyin: str, config: AzureSpeechConfig) -> bytes:
    return synthesize_ssml(build_ssml(hanzi, pinyin), config)
