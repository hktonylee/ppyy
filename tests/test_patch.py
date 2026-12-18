import re

import pytest

from ppyy import patch as p


@pytest.mark.parametrize(
    "marker", ["a.b", re.compile(r"^A\.B", re.IGNORECASE | re.MULTILINE)]
)
@pytest.mark.parametrize(
    "factory, expected",
    [
        (p.insert_line_before, "X\na.b c\n"),
        (p.insert_line_after, "a.b c\nX\n"),
        (p.replace_line, "X\n"),
        (p.insert_before, "Xa.b c\n"),
        (p.insert_after, "a.bX c\n"),
        (p.replace_substr, "X c\n"),
    ],
)
def test_first_match(factory, marker, expected):
    edit = factory(marker, "X")
    assert edit("axb\na.b c\na.b c\n") == "axb\n" + expected + "a.b c\n"
    with pytest.raises(ValueError, match="Missing"):
        edit("axb")
    with pytest.raises(ValueError, match="nonempty"):
        factory("", "x")
    with pytest.raises(ValueError, match="Zero-width"):
        factory(re.compile("^"), "x")("abc")


@pytest.mark.parametrize(
    "factory, expected",
    [
        (p.insert_line_before, "X\nM\n"),
        (p.insert_line_after, "M\nX\n"),
        (p.replace_line, "X\n"),
        (p.insert_before, "XM\n"),
        (p.insert_after, "MX\n"),
        (p.replace_substr, "X\n"),
    ],
)
def test_repeat_and_unrelated_copy(factory, expected):
    edit = factory("M", "X")
    result = edit("X\nother\nM\nother\nX")
    assert result == "X\nother\n" + expected + "other\nX"
    assert edit(result) == result


def test_blocks():
    block = "  one \ntwo\n"
    after = p.insert_line_after(re.compile("M$"), block)
    assert after("M") == "M\n" + block
    before = p.insert_line_before("M", block)
    assert before("M") == block + "M"
    assert before(block + "M") == block + "M"
    replace = p.replace_line("M", block)
    assert replace("M") == "  one \ntwo"
    assert replace("M\r\n") == "  one \r\ntwo\r\n"
    assert replace("  one \r\ntwo\r\n") == "  one \r\ntwo\r\n"
    with pytest.raises(ValueError, match="Missing"):
        replace("prefix  one \ntwo")
    with pytest.raises(ValueError, match="nonempty"):
        p.replace_line("M", "\n")
    with pytest.raises(ValueError, match="nonempty"):
        p.replace_substr("M", "")


def test_regex_replaces_full_span_literally():
    assert p.replace_substr(re.compile(r"\d+"), "1")("123") == "1"
    assert p.replace_substr(re.compile(r"(a)"), r"\1")("a") == r"\1"


def test_nested_composition():
    assert p.compose()("x") == "x"
    edit = p.compose(
        p.insert_after("a", "b"),
        p.compose(p.insert_before("ab", "("), p.insert_after("ab", ")")),
    )
    assert edit("a") == "(ab)"
    assert edit("(ab)") == "(ab)"
