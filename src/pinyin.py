"""Normalization and strict validation for numbered-tone pinyin."""

from __future__ import annotations

import re
import unicodedata

TONE_MARKED = frozenset(
    "āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜ"
    "ĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛ"
)
_CURLY_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "＇": "'"})
# Явный набор пробельных символов, совпадающий с JS RegExp \s (без U+0085/U+001C/U+001F, с U+FEFF).
_PINYIN_WHITESPACE = re.compile(r"[ \t\r\n\f\v\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")
_ERHUA_SUFFIX = r"(?:r(?=$|'|[^aeiouv0-4]))"
_VALID_PINYIN = re.compile(rf"[a-zv]+[0-4]{_ERHUA_SUFFIX}?(?:'?[a-zv]+[0-4]{_ERHUA_SUFFIX}?)*")
_SYLLABLE_TOKEN = re.compile(rf"([a-zv]+)([0-4])({_ERHUA_SUFFIX})?")
_TRAILING_ERHUA = re.compile(rf"([a-zv]+)([0-4]){_ERHUA_SUFFIX}")
_NON_ERHUA_BASES = frozenset({"er", "m", "n", "ng", "hm", "hng"})

# Official Hanyu Pinyin syllable table (canonical 'v' for 'ü', including standard interjections).
VALID_SYLLABLES = frozenset({
    "a", "ai", "an", "ang", "ao",
    "ba", "bai", "ban", "bang", "bao", "bei", "ben", "beng", "bi", "bian", "biao", "bie", "bin", "bing", "bo", "bu",
    "ca", "cai", "can", "cang", "cao", "ce", "cei", "cen", "ceng", "cha", "chai", "chan", "chang", "chao", "che",
    "chen", "cheng", "chi", "chong", "chou", "chu", "chua", "chuai", "chuan", "chuang", "chui", "chun", "chuo",
    "ci", "cong", "cou", "cu", "cuan", "cui", "cun", "cuo",
    "da", "dai", "dan", "dang", "dao", "de", "dei", "den", "deng", "di", "dia", "dian", "diao", "die", "ding",
    "diu", "dong", "dou", "du", "duan", "dui", "dun", "duo",
    "e", "ei", "en", "eng", "er",
    "fa", "fan", "fang", "fei", "fen", "feng", "fiao", "fo", "fou", "fu",
    "ga", "gai", "gan", "gang", "gao", "ge", "gei", "gen", "geng", "gong", "gou", "gu", "gua", "guai", "guan",
    "guang", "gui", "gun", "guo",
    "ha", "hai", "han", "hang", "hao", "he", "hei", "hen", "heng", "hm", "hng", "hong", "hou", "hu", "hua", "huai",
    "huan", "huang", "hui", "hun", "huo",
    "ji", "jia", "jian", "jiang", "jiao", "jie", "jin", "jing", "jiong", "jiu", "ju", "juan", "jue", "jun",
    "ka", "kai", "kan", "kang", "kao", "ke", "kei", "ken", "keng", "kong", "kou", "ku", "kua", "kuai", "kuan",
    "kuang", "kui", "kun", "kuo",
    "la", "lai", "lan", "lang", "lao", "le", "lei", "leng", "li", "lia", "lian", "liang", "liao", "lie", "lin",
    "ling", "liu", "lo", "long", "lou", "lu", "luan", "lun", "luo", "lv", "lve",
    "m", "ma", "mai", "man", "mang", "mao", "me", "mei", "men", "meng", "mi", "mian", "miao", "mie", "min", "ming",
    "miu", "mo", "mou", "mu",
    "n", "na", "nai", "nan", "nang", "nao", "ne", "nei", "nen", "neng", "ng", "ni", "nian", "niang", "niao", "nie",
    "nin", "ning", "niu", "nong", "nou", "nu", "nuan", "nun", "nuo", "nv", "nve",
    "o", "ou",
    "pa", "pai", "pan", "pang", "pao", "pei", "pen", "peng", "pi", "pian", "piao", "pie", "pin", "ping", "po",
    "pou", "pu",
    "qi", "qia", "qian", "qiang", "qiao", "qie", "qin", "qing", "qiong", "qiu", "qu", "quan", "que", "qun",
    "ran", "rang", "rao", "re", "ren", "reng", "ri", "rong", "rou", "ru", "rua", "ruan", "rui", "run", "ruo",
    "sa", "sai", "san", "sang", "sao", "se", "sei", "sen", "seng", "sha", "shai", "shan", "shang", "shao", "she", "shei",
    "shen", "sheng", "shi", "shou", "shu", "shua", "shuai", "shuan", "shuang", "shui", "shun", "shuo", "si",
    "song", "sou", "su", "suan", "sui", "sun", "suo",
    "ta", "tai", "tan", "tang", "tao", "te", "tei", "teng", "ti", "tian", "tiao", "tie", "ting", "tong", "tou",
    "tu", "tuan", "tui", "tun", "tuo",
    "wa", "wai", "wan", "wang", "wei", "wen", "weng", "wo", "wu",
    "xi", "xia", "xian", "xiang", "xiao", "xie", "xin", "xing", "xiong", "xiu", "xu", "xuan", "xue", "xun",
    "ya", "yan", "yang", "yao", "ye", "yi", "yin", "ying", "yo", "yong", "you", "yu", "yuan", "yue", "yun",
    "za", "zai", "zan", "zang", "zao", "ze", "zei", "zen", "zeng", "zha", "zhai", "zhan", "zhang", "zhao", "zhe",
    "zhei", "zhen", "zheng", "zhi", "zhong", "zhou", "zhu", "zhua", "zhuai", "zhuan", "zhuang", "zhui", "zhun",
    "zhuo", "zi", "zong", "zou", "zu", "zuan", "zui", "zun", "zuo",
})


def contains_tone_marks(value: str) -> bool:
    """Return True for precomposed or combining pinyin tone marks."""
    if any(char in TONE_MARKED for char in value):
        return True
    decomposed = unicodedata.normalize("NFD", value)
    return any(char in "\u0304\u0301\u030c\u0300" for char in decomposed)


def _normalize_preserving_spaces(value: str) -> str:
    composed = unicodedata.normalize("NFC", value)
    return (
        composed.lower()
        .translate(_CURLY_APOSTROPHES)
        .replace("u:", "v")
        .replace("ü", "v")
    )


def normalize_pinyin(value: str) -> str:
    """Normalize accepted user spelling without inventing tone numbers."""
    return _PINYIN_WHITESPACE.sub("", _normalize_preserving_spaces(value))


def canonicalize_erhua(value: str) -> str:
    """Привести пост-тональную эризацию (zhe4r) к каноническому виду (zher4) для сравнения."""
    return _TRAILING_ERHUA.sub(r"\1r\2", value)


def canonical_pinyin_key(value: str) -> str:
    """Ключ сравнения пиньиня (с учётом эквивалентности zhe4r и zher4, границ пробелов и без апострофов)."""
    with_erhua = canonicalize_erhua(_normalize_preserving_spaces(value))
    return _PINYIN_WHITESPACE.sub("", with_erhua).replace("'", "")


def _is_valid_syllable(syllable: str, has_trailing_r: bool) -> bool:
    if has_trailing_r:
        return syllable in VALID_SYLLABLES and syllable not in _NON_ERHUA_BASES
    if syllable in VALID_SYLLABLES:
        return True
    if syllable.endswith("r"):
        base = syllable[:-1]
        return base in VALID_SYLLABLES and base not in _NON_ERHUA_BASES
    return False


def validate_stored_pinyin(value: str) -> str | None:
    """Return a human-readable error, or None for valid stored pinyin."""
    if not value:
        return "Pinyin пуст"
    if contains_tone_marks(value):
        return "Pinyin содержит диакритические знаки тона; используйте номера 0–4"
    if "5" in value:
        return "Pinyin содержит запрещённый тон 5; нейтральный тон всегда обозначается 0"
    if value != value.lower():
        return "Pinyin должен храниться в lowercase"
    normalized = normalize_pinyin(value)
    if normalized != value:
        return "Pinyin должен храниться без пробелов, с v вместо ü/u: и с ASCII-апострофом"
    if not _VALID_PINYIN.fullmatch(normalized):
        return "каждый слог Pinyin должен оканчиваться номером тона 0–4"
    unknown = [
        f"{syl}{tone}{erhua or ''}" if erhua else syl
        for syl, tone, erhua in _SYLLABLE_TOKEN.findall(normalized)
        if not _is_valid_syllable(syl, bool(erhua))
    ]
    if unknown:
        return f"неизвестный слог Pinyin (возможно, пропущен номер тона): {', '.join(unknown)}"
    return None


def _syllables_without_tones(canonical_clean: str) -> list[str]:
    return [syl for syl, _tone, _erhua in _SYLLABLE_TOKEN.findall(canonical_clean)]


def pinyin_matches(user_value: str, expected: str) -> tuple[bool, str | None]:
    """Compare user input and return a specific format error when useful."""
    if contains_tone_marks(user_value):
        return False, "Требуется pinyin с номерами тонов, без диакритики."
    spaced = _normalize_preserving_spaces(user_value)
    normalized = _PINYIN_WHITESPACE.sub("", spaced)
    if "5" in normalized:
        return False, "Тон 5 запрещён: нейтральный тон обозначается 0."
    # Канонизируем эризацию до склейки пробелов, чтобы 'zhe4r an1' не превращалось в 'zhe4ran1'.
    normalized_erhua = _PINYIN_WHITESPACE.sub("", canonicalize_erhua(spaced))
    if not _VALID_PINYIN.fullmatch(normalized_erhua):
        return False, "Каждый слог должен содержать номер тона 0–4."
    actual_clean = normalized_erhua.replace("'", "")
    expected_clean = canonical_pinyin_key(expected)
    if actual_clean == expected_clean:
        return True, None
    if _syllables_without_tones(actual_clean) == _syllables_without_tones(expected_clean):
        return False, "Слоги верны, проверьте тоны."
    return False, None
