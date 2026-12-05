import pytest

from pinyin import normalize_pinyin, pinyin_matches, validate_stored_pinyin


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("zhi1dao4", "zhi1dao4"),
        (" ZHI1 DAO4 ", "zhi1dao4"),
        ("nv3", "nv3"),
        ("nü3", "nv3"),
        ("nu\u03083", "nv3"),
        ("lv4", "lv4"),
        ("lü4", "lv4"),
        ("lu\u03084", "lv4"),
        ("ma0", "ma0"),
    ],
)
def test_normalize_pinyin(raw, expected):
    assert normalize_pinyin(raw) == expected


@pytest.mark.parametrize("value", ["nǐ", "zhīdào", "xuésheng", "nu\u0308\u030c"])
def test_reject_tone_marks(value):
    assert pinyin_matches(value, "ni3")[0] is False
    assert "номерами" in pinyin_matches(value, "ni3")[1]


@pytest.mark.parametrize("value", ["ni", "zhidao", "zhi1dao", "ni33", "a1234", "ma00", "'ni3", "ni3'"])
def test_reject_missing_tone_number(value):
    assert validate_stored_pinyin(value) is not None
    assert pinyin_matches(value, "ni3")[0] is False


@pytest.mark.parametrize("value", ["zhidao4", "nihao3", "xuesheng0", "zhongguo2"])
def test_validate_stored_pinyin_rejects_missing_middle_syllable_tone(value):
    error = validate_stored_pinyin(value)
    assert error is not None and "неизвестный слог" in error


def test_pinyin_match_accepts_spaces_case_umlaut_and_optional_apostrophe():
    assert pinyin_matches(" ZHI1 DAO4 ", "zhi1dao4")[0]
    assert pinyin_matches("nü3", "nv3")[0]
    assert pinyin_matches("nu\u03083", "nv3")[0]
    assert pinyin_matches("nu:3", "nv3")[0]
    nu_error = validate_stored_pinyin("nu:3")
    assert nu_error is not None and "v вместо ü/u:" in nu_error
    assert validate_stored_pinyin("sei1") is None
    assert pinyin_matches("ke3ai4", "ke3'ai4")[0]
    assert pinyin_matches("ke3 ai4", "ke3'ai4")[0]
    assert pinyin_matches("ke3'ai4", "ke3'ai4")[0]
    assert pinyin_matches("bai2e2luo2si1", "bai2'e2luo2si1")[0]


def test_pinyin_matches_reports_tone_only_mismatch():
    ok, msg = pinyin_matches("ni3hao2", "ni3hao3")
    assert ok is False
    assert msg is not None and "проверьте тоны" in msg
    ok2, msg2 = pinyin_matches("wo3hao3", "ni3hao3")
    assert ok2 is False
    assert msg2 is None


@pytest.mark.parametrize(
    "value",
    [
        "zhi1dao4",
        "ni3",
        "xue2sheng0",
        "piao4liang0",
        "ma0",
        "de0",
        "le0",
        "nv3",
        "nü3",
        "lv4",
        "lü4",
    ],
)
def test_required_numeric_pinyin_is_accepted(value):
    expected = value.replace("ü", "v")
    assert validate_stored_pinyin(expected) is None
    assert pinyin_matches(value, expected)[0]


@pytest.mark.parametrize("value", ["ma5", "de5", "le5", "xue2sheng5", "piao4liang5"])
def test_tone_five_is_rejected_and_not_converted(value):
    assert normalize_pinyin(value) == value
    assert "тон 5" in validate_stored_pinyin(value)
    ok, message = pinyin_matches(value, value.replace("5", "0"))
    assert not ok
    assert "5" in message


@pytest.mark.parametrize(
    "value",
    [
        "zhe4r",
        "zher4",
        "na4r",
        "nar4",
        "yi1dian3r",
        "yi1dianr3",
        "wan2r",
        "wanr2",
        "zhe4rde0",
        "zhe4r'ai4",
        "nv3r",
        "nvr3",
        "ni3ren2",
    ],
)
def test_erhua_pinyin_is_validated(value):
    assert validate_stored_pinyin(value) is None


@pytest.mark.parametrize("value", ["zher4r", "zhe4rr", "err2", "er2r", "nr2", "mr1", "zhe4r5"])
def test_invalid_erhua_pinyin_is_rejected(value):
    assert validate_stored_pinyin(value) is not None


def test_erhua_matching_treats_post_and_pre_tone_r_as_equivalent():
    from azure_speech import pinyin_to_azure_sapi

    assert pinyin_matches("zhe4r", "zher4")[0]
    assert pinyin_matches("zher4", "zhe4r")[0]
    assert pinyin_matches("yi1dian3r", "yi1dianr3")[0]
    assert pinyin_matches("zhe4rde0", "zher4de0")[0]
    assert pinyin_matches("ni3ren2", "ni3ren2")[0]
    ok, msg = pinyin_matches("zhe3r", "zher4")
    assert not ok and msg is not None and "проверьте тоны" in msg
    assert pinyin_to_azure_sapi("yi2hui4r") == "yi 2 hui r 4"
    assert pinyin_to_azure_sapi("zhe4r") == "zhe r 4"
    assert pinyin_to_azure_sapi("zher4") == "zhe r 4"
    assert pinyin_to_azure_sapi("yi1dian3r") == "yi 1 dian r 3"
    assert pinyin_to_azure_sapi("er2") == "er 2"
