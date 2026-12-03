"""Find personal details in text and replace them with labels such as [EMAIL] and [PHONE].

Two rules shape everything here:

1. A number is only called a card, an ID or an IBAN when its check digit is right. A sixteen-digit
   order number is not a card, and treating it as one would destroy data for no reason.
2. Text is never rewritten except where something was found. The rest comes back character for
   character.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

KINDS = ("email", "card", "emirates_id", "iban", "phone", "ip", "name", "dob", "passport")

# Digits written in Arabic-Indic or Persian script are read as 0-9. The swap is one character
# for one character, so positions found in the cleaned text are valid in the original.
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int
    text: str


@dataclass
class Result:
    text: str
    findings: list[Finding] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        totals: dict[str, int] = {}
        for finding in self.findings:
            totals[finding.kind] = totals.get(finding.kind, 0) + 1
        return totals


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def luhn_ok(number: str) -> bool:
    """The check used by payment cards and by Emirates IDs."""
    digits = [int(d) for d in _digits(number)]
    if len(digits) < 2:
        return False
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def iban_ok(value: str) -> bool:
    """The international check for bank account numbers: move four characters, then mod 97."""
    compact = re.sub(r"\s", "", value).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact):
        return False
    moved = compact[4:] + compact[:4]
    as_number = "".join(str(int(ch, 36)) for ch in moved)
    return int(as_number) % 97 == 1


def _ip_ok(value: str) -> bool:
    return all(part.isdigit() and int(part) <= 255 and (part == "0" or not part.startswith("0")) for part in value.split("."))


_LOCAL = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._%+-")
_DOMAIN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-")


def _emails(text: str) -> list[tuple[int, int]]:
    """Find email addresses by starting at each @ and growing outward.

    This reads every character at most a few times, so it stays fast on any input, and it takes
    the whole address however long it is. A pattern with length limits would be just as fast but
    would leave an unusually long address untouched, which is the one thing a redactor must not do.
    """
    spans: list[tuple[int, int]] = []
    done = 0
    at = text.find("@")
    while at != -1:
        start = at
        while start > done and text[start - 1] in _LOCAL:
            start -= 1
        end = at + 1
        while end < len(text) and text[end] in _DOMAIN:
            end += 1
        # An address often runs straight into punctuation ("x@example.com...and"). Keep the part
        # before the first doubled dot, so the real address is still removed.
        domain = text[at + 1:end].split("..", 1)[0].rstrip(".-")
        end = at + 1 + len(domain)
        labels = domain.split(".")
        if start < at and len(labels) >= 2 and all(labels):
            spans.append((start, end))
            done = end
        at = text.find("@", max(at + 1, done))
    return spans


_IBAN = re.compile(r"\b[A-Za-z]{2}\d{2}(?: ?[A-Za-z0-9]{4}){2,7}(?: ?[A-Za-z0-9]{1,4})?\b")
_EMIRATES_ID = re.compile(r"(?<!\d)784[- ]?\d{4}[- ]?\d{7}[- ]?\d(?!\d)")
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
_IP = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.])")
# A phone number starts with + and a country code, or with 00, or with a single 0 (a local number).
_PHONE = re.compile(r"(?<![\w+])(?:\+|00)[1-9]\d{0,2}[ -]?(?:\(?\d{1,4}\)?[ -]?){2,5}\d(?!\d)|(?<![\w.,])0\d{1,2}[ -]?\d{3}[ -]?\d{4}(?!\d)")
# A name is only taken when the sentence says it is one. Guessing names from capital letters
# alone removes product names, cities and the first word of every sentence.
_NAME = re.compile(
    r"(?:\b(?:[Mm]y name is|[Mm]y name's|[Ii] am|[Ii]'m|[Tt]his is|[Cc]all me|[Nn]ame:)\s+|\b(?:Mr|Mrs|Ms|Miss|Dr|Eng|Prof)\.?\s+)"
    r"([A-Z][a-z]+(?:[ -][A-Z][a-z]+){0,2})"
)
# A date of birth is only taken when the sentence says it is one; the marker is kept, only the date goes.
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
_DATE = (
    r"\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})(?!\d)"
    r"|\d{4}[/.-]\d{1,2}[/.-]\d{1,2}(?!\d)"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?(?: of)? {_MONTH}\.?,? \d{{4}}(?!\d)"
    rf"|{_MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?,? \d{{4}}(?!\d)"
)
_DOB = re.compile(
    r"(?:\b(?:[Dd]ate of [Bb]irth|[Bb]irth ?date|[Bb]orn(?: on)?|DOB|D\.O\.B\.?)|\b[Bb]irthday)(?:\s+(?:is|was))?\s*[:\-]?\s*"
    rf"({_DATE})"
)
# A passport number is only taken after the word "passport": six to nine letters and digits with a digit in them.
_PASSPORT = re.compile(r"\b[Pp]assport(?:\s+(?:[Nn]umber|[Nn]o\.?|[Nn]um|#))?(?:\s+(?:is|was))?\s*[:#]?\s*([A-Z0-9]{6,9})\b")
# Words that follow "I'm" or "this is" far more often than a name does.
_NOT_NAMES = {"Sorry", "Looking", "Here", "Fine", "Good", "Not", "Just", "Going", "Calling", "Interested", "Sure", "Happy", "The", "A", "An", "My", "Your", "Our", "It", "That", "This"}


def _hide_digits(value: str, keep: int) -> str:
    """Turn every digit into * except the last `keep`. Spaces, dashes and the + stay where they are."""
    total = sum(ch.isdigit() for ch in value)
    seen = 0
    out = []
    for ch in value:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen > total - keep else "*")
        else:
            out.append(ch)
    return "".join(out)


def _hide_characters(value: str, keep: int) -> str:
    """Like _hide_digits, for values that mix letters and digits (an IBAN)."""
    total = sum(ch.isalnum() for ch in value)
    seen = 0
    out = []
    for ch in value:
        if ch.isalnum():
            seen += 1
            out.append(ch if seen > total - keep else "*")
        else:
            out.append(ch)
    return "".join(out)


def mask_value(kind: str, value: str) -> str:
    """The masked form of one finding: enough left to tell two apart, not enough to use it.

    The email name is always three stars, so its length is not given away either.
    """
    if kind == "email":
        return "***@" + value.rsplit("@", 1)[1]
    if kind == "card" or kind == "emirates_id":
        return _hide_digits(value, 4)
    if kind == "phone":
        return _hide_digits(value, 3)
    if kind == "iban":
        return _hide_characters(value, 4)
    if kind == "ip":
        return "*.*.*." + value.rsplit(".", 1)[1]
    if kind == "name":
        return " ".join(part[0] + "." for part in re.split(r"[ -]+", value) if part)
    if kind == "dob":
        return _hide_characters(value, 0)
    if kind == "passport":
        return _hide_characters(value, 3)
    raise ValueError(f"unknown kind {kind!r}. Choose from: {', '.join(KINDS)}")


def _find(kind: str, text: str) -> list[Finding]:
    found: list[Finding] = []

    def add(match: re.Match[str], group: int = 0) -> None:
        found.append(Finding(kind, match.start(group), match.end(group), match.group(group)))

    if kind == "email":
        for start, end in _emails(text):
            found.append(Finding(kind, start, end, text[start:end]))
    elif kind == "iban":
        for match in _IBAN.finditer(text):
            if iban_ok(match.group()):
                add(match)
    elif kind == "emirates_id":
        for match in _EMIRATES_ID.finditer(text):
            if luhn_ok(match.group()):
                add(match)
    elif kind == "card":
        for match in _CARD.finditer(text):
            if 13 <= len(_digits(match.group())) <= 19 and luhn_ok(match.group()):
                add(match)
    elif kind == "ip":
        for match in _IP.finditer(text):
            if _ip_ok(match.group()):
                add(match)
    elif kind == "phone":
        for match in _PHONE.finditer(text):
            if 8 <= len(_digits(match.group())) <= 15:
                add(match)
    elif kind == "name":
        for match in _NAME.finditer(text):
            if match.group(1).split()[0] not in _NOT_NAMES:
                add(match, 1)
    elif kind == "dob":
        for match in _DOB.finditer(text):
            add(match, 1)
    elif kind == "passport":
        for match in _PASSPORT.finditer(text):
            if any(ch.isdigit() for ch in match.group(1)):
                add(match, 1)
    else:
        raise ValueError(f"unknown kind {kind!r}. Choose from: {', '.join(KINDS)}")
    return found


def redact(text: str, kinds: tuple[str, ...] | list[str] | None = None, names: list[str] | None = None, mask: bool = False) -> Result:
    """Replace personal details in `text` with labels.

    `kinds` limits what is looked for (default: everything in KINDS).
    `names` is an optional list of names to remove wherever they appear, for when you already
    know who is in the conversation.
    `mask` keeps a little of each value (see mask_value) instead of replacing it with a label.
    """
    wanted = tuple(kinds) if kinds else KINDS
    unknown = [kind for kind in wanted if kind not in KINDS]
    if unknown:
        raise ValueError(f"unknown kind {unknown[0]!r}. Choose from: {', '.join(KINDS)}")
    readable = text.translate(_DIGITS)

    candidates: list[Finding] = []
    # The order of KINDS is the order of trust: when two findings overlap, the earlier kind wins.
    # An Emirates ID also passes the card check, and it is the more precise answer.
    for kind in KINDS:
        if kind in wanted:
            candidates.extend(_find(kind, readable))
    for name in names or []:
        if name.strip():
            for match in re.finditer(rf"\b{re.escape(name.strip())}\b", readable, flags=re.IGNORECASE):
                candidates.append(Finding("name", match.start(), match.end(), match.group()))

    rank = {kind: position for position, kind in enumerate(("email", "iban", "emirates_id", "card", "phone", "ip", "dob", "passport", "name"))}
    candidates.sort(key=lambda f: (rank[f.kind], f.start))
    kept: list[Finding] = []
    for candidate in candidates:
        if all(candidate.end <= other.start or candidate.start >= other.end for other in kept):
            kept.append(candidate)
    kept.sort(key=lambda f: f.start)

    pieces: list[str] = []
    cursor = 0
    findings: list[Finding] = []
    for finding in kept:
        pieces.append(text[cursor:finding.start])
        original = text[finding.start:finding.end]
        pieces.append(mask_value(finding.kind, original) if mask else f"[{finding.kind.upper()}]")
        findings.append(Finding(finding.kind, finding.start, finding.end, original))
        cursor = finding.end
    pieces.append(text[cursor:])
    return Result("".join(pieces), findings)
