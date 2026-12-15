"""Version grammars, identity and order for the four Exposure ecosystems.

Each parser returns a comparison key. Two versions are "the same version" when
their keys are equal, even when the text differs (for example heron 2.0 and
2.0.0). Keys order the same way the stage-2 spec orders versions.
"""

from __future__ import annotations

import functools
import re

ECOSYSTEMS = ("plain", "wren", "heron", "crane")
MAX_VERSION_LENGTH = 64


class VersionError(ValueError):
    """The text is not a version of the named ecosystem."""


_NUMBER = r"(?:0|[1-9][0-9]{0,8})"
_NUMBER_RE = re.compile(r"^(?:0|[1-9][0-9]{0,8})$")


def is_number(text):
    return _NUMBER_RE.fullmatch(text) is not None


def normalize_ecosystem(value, default="plain"):
    if value is None:
        return default
    if not isinstance(value, str) or value not in ECOSYSTEMS:
        raise VersionError("unknown ecosystem")
    return value


# --------------------------------------------------------------------------- #
# plain
# --------------------------------------------------------------------------- #
_PLAIN_RE = re.compile(r"^(%s)\.(%s)\.(%s)$" % (_NUMBER, _NUMBER, _NUMBER))


def _parse_plain(text):
    match = _PLAIN_RE.fullmatch(text)
    if match is None:
        raise VersionError("not a plain version")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


# --------------------------------------------------------------------------- #
# wren
# --------------------------------------------------------------------------- #
_IDENT = r"[0-9A-Za-z-]+"
_WREN_RE = re.compile(
    r"^(%s)\.(%s)\.(%s)(?:-(%s(?:\.%s)*))?(?:\+(%s(?:\.%s)*))?$"
    % (_NUMBER, _NUMBER, _NUMBER, _IDENT, _IDENT, _IDENT, _IDENT))


def _parse_wren(text):
    match = _WREN_RE.fullmatch(text)
    if match is None:
        raise VersionError("not a wren version")
    major, minor, patch = (int(match.group(1)), int(match.group(2)),
                           int(match.group(3)))
    pre_text = match.group(4)
    if pre_text is None:
        return (major, minor, patch, 1, ())
    identifiers = []
    for identifier in pre_text.split("."):
        if identifier.isdigit():
            if not is_number(identifier):
                raise VersionError("a numeric wren pre-release identifier must be a number")
            identifiers.append((1, int(identifier)))
        else:
            identifiers.append((0, identifier))
    return (major, minor, patch, 0, tuple(identifiers))


# --------------------------------------------------------------------------- #
# heron
# --------------------------------------------------------------------------- #
_HERON_RE = re.compile(
    r"^(?:([0-9]+)!)?([0-9]+(?:\.[0-9]+){0,4})"
    r"(?:(a|b|rc)([0-9]+)|\.(post|dev)([0-9]+))?$")

_HERON_SUFFIX_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}


def _parse_heron(text):
    match = _HERON_RE.fullmatch(text)
    if match is None:
        raise VersionError("not a heron version")
    epoch_text = match.group(1)
    if epoch_text is not None and not is_number(epoch_text):
        raise VersionError("the heron epoch must be a number")
    epoch = int(epoch_text) if epoch_text is not None else 0
    release_parts = match.group(2).split(".")
    if not 1 <= len(release_parts) <= 5:
        raise VersionError("a heron release has one to five components")
    release = []
    for part in release_parts:
        if not is_number(part):
            raise VersionError("a heron release component must be a number")
        release.append(int(part))
    release.extend([0] * (5 - len(release)))
    if match.group(3) is not None:
        kind = match.group(3)
        number_text = match.group(4)
    elif match.group(5) is not None:
        kind = match.group(5)
        number_text = match.group(6)
    else:
        kind = None
        number_text = None
    if number_text is not None and not is_number(number_text):
        raise VersionError("a heron suffix number must be a number")
    suffix_number = int(number_text) if number_text is not None else 0
    return (epoch, tuple(release), _HERON_SUFFIX_RANK[kind], suffix_number)


# --------------------------------------------------------------------------- #
# crane
# --------------------------------------------------------------------------- #
_CRANE_RE = re.compile(
    r"^(?:([0-9]+):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?$")

_CRANE_PAD_PAIRS = 70  # 140 runs; a 64-character part has at most 65 runs.


def _crane_non_digit_key(run):
    tokens = []
    for char in run:
        if char == "~":
            tokens.append((0, ""))
        elif char == ".":
            tokens.append((3, ""))
        elif char == "+":
            tokens.append((4, ""))
        elif "A" <= char <= "Z" or "a" <= char <= "z":
            tokens.append((2, char))
        else:  # the grammar allows only the characters handled above
            raise VersionError("unexpected character in a crane version")
    tokens.append((1, ""))  # end of the run
    return tuple(tokens)


def _crane_part_key(part):
    runs = []
    index = 0
    length = len(part)
    while index < length:
        end = index
        while end < length and not part[end].isdigit():
            end += 1
        non_digits = part[index:end]
        index = end
        end = index
        while end < length and part[end].isdigit():
            end += 1
        digits = part[index:end]
        index = end
        if len(digits) > 9:
            raise VersionError("a crane digit run is longer than 9 digits")
        runs.append(_crane_non_digit_key(non_digits))
        runs.append(int(digits) if digits else 0)
    if not runs:
        runs = [_crane_non_digit_key(""), 0]
    empty = _crane_non_digit_key("")
    while len(runs) < _CRANE_PAD_PAIRS * 2:
        runs.append(empty)
        runs.append(0)
    return tuple(runs)


def _parse_crane(text):
    match = _CRANE_RE.fullmatch(text)
    if match is None:
        raise VersionError("not a crane version")
    epoch_text = match.group(1)
    if epoch_text is not None and not is_number(epoch_text):
        raise VersionError("the crane epoch must be a number")
    epoch = int(epoch_text) if epoch_text is not None else 0
    revision = match.group(3)
    if revision is None:
        revision = "0"
    return (epoch, _crane_part_key(match.group(2)), _crane_part_key(revision))


_PARSERS = {
    "plain": _parse_plain,
    "wren": _parse_wren,
    "heron": _parse_heron,
    "crane": _parse_crane,
}


@functools.lru_cache(maxsize=200000)
def _parse_cached(ecosystem, text):
    return _PARSERS[ecosystem](text)


def version_key(ecosystem, text):
    if ecosystem not in _PARSERS:
        raise VersionError("unknown ecosystem")
    if not isinstance(text, str):
        raise VersionError("a version must be text")
    if len(text) > MAX_VERSION_LENGTH:
        raise VersionError("a version is longer than 64 characters")
    return _parse_cached(ecosystem, text)


def range_keys(ecosystem, range_value):
    """(introduced key or None, fixed key or None) for one published range."""
    introduced = range_value["introduced"]
    fixed = range_value["fixed"]
    introduced_key = None if introduced is None else version_key(ecosystem, introduced)
    fixed_key = None if fixed is None else version_key(ecosystem, fixed)
    if (introduced_key is not None and fixed_key is not None
            and not introduced_key < fixed_key):
        raise VersionError("a range's introduced version must be older than fixed")
    return (introduced_key, fixed_key)


def key_in_range(key, bounds):
    introduced_key, fixed_key = bounds
    if introduced_key is not None and key < introduced_key:
        return False
    if fixed_key is not None and not key < fixed_key:
        return False
    return True


def key_in_ranges(key, bounds_list):
    return any(key_in_range(key, bounds) for bounds in bounds_list)