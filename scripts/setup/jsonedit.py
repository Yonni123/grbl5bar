"""Change single values inside a JSON text without reformatting it.

config.json repeats the "_comment" key, so a load/dump round trip would delete comments."""

import json
import re

_WS = re.compile(r"\s*")
_SCALAR = re.compile(r'"(?:\\.|[^"\\])*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null')


def _skip(text, i):
    return _WS.match(text, i).end()


def _spans(text, i, path, out):
    i = _skip(text, i)
    start = i
    if text[i] in "{[":
        is_object, index = text[i] == "{", 0
        i = _skip(text, i + 1)
        while text[i] not in "}]":
            if is_object:
                match = _SCALAR.match(text, i)
                key = json.loads(match.group())
                i = _skip(text, match.end()) + 1          # skip ':'
            else:
                key = index
            i = _skip(text, _spans(text, i, path + (key,), out))
            index += 1
            if text[i] == ",":
                i = _skip(text, i + 1)
        i += 1
    else:
        i = _SCALAR.match(text, i).end()
    out[path] = (start, i)
    return i


def set_values(text, changes):
    """changes: {(key, ..): value}. Returns the new text; raises KeyError for a missing path."""
    json.loads(text)
    spans = {}
    _spans(text, 0, (), spans)
    edits = []
    for path, value in changes.items():
        start, end = spans[path]
        if json.loads(text[start:end]) != value:
            edits.append((start, end, json.dumps(value)))
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    json.loads(text)
    return text
