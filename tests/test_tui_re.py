import re

_DELETE_RE = re.compile(
    r'(?:delete|remove|erase|clear|empty|trash)\s+(?:(?:all|every)\s+)?'
    r'(?:files?\s+(?:in|from|inside)\s+)?'
    r'(\S+)',
    re.IGNORECASE,
)


class TestDeleteRe:
    def test_simple_path(self):
        m = _DELETE_RE.match("delete /tmp/foo")
        assert m is not None
        assert m.group(1) == "/tmp/foo"

    def test_relative_path(self):
        m = _DELETE_RE.match("remove ./bar")
        assert m is not None
        assert m.group(1) == "./bar"

    def test_home_path(self):
        m = _DELETE_RE.match("erase ~/Downloads/test")
        assert m is not None
        assert m.group(1) == "~/Downloads/test"

    def test_multi_word_phrase_captures_first_token(self):
        m = _DELETE_RE.match("delete files in the temp directory")
        assert m is not None
        assert m.group(1) == "the"

    def test_with_all_keyword(self):
        m = _DELETE_RE.match("delete all files from /tmp/logs")
        assert m is not None
        assert m.group(1) == "/tmp/logs"

    def test_no_trailing_text(self):
        m = _DELETE_RE.match("clear /var/log")
        assert m is not None
        assert m.group(1) == "/var/log"

    def test_empty_string(self):
        assert _DELETE_RE.match("") is None

    def test_command_without_path_matches_first_word(self):
        m = _DELETE_RE.match("delete files")
        assert m is not None
        assert m.group(1) == "files"
