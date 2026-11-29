"""Title and video features, and how often videos with each one win.

Pure functions with no database access: `mcp_server.find_patterns` loads the
videos and passes them in. See docs/specs/2026-11-28-mcp-server.md.
"""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
CAPS_WORD = re.compile(r"\b[A-Z]{4,}\b")  # 4+ letters leaves out most acronyms (API, GPT)
FIRST_PERSON = re.compile(r"\b(?:i|i'm|i've|my|me)\b", re.IGNORECASE)
YOU = re.compile(r"\b(?:you|your|you're)\b", re.IGNORECASE)


def _plain(title: str) -> str:
    return title.replace("’", "'")  # curly apostrophes, as in "I’m"


def has_year(title: str) -> bool:
    return bool(YEAR.search(title))


def has_number(title: str) -> bool:
    return any(ch.isdigit() for ch in YEAR.sub("", title))


def starts_with_number(title: str) -> bool:
    return title.lstrip()[:1].isdigit()


def has_question(title: str) -> bool:
    return "?" in title


def has_colon_or_dash(title: str) -> bool:
    return any(s in title for s in (":", " - ", "–", "—"))


def has_brackets(title: str) -> bool:
    return "(" in title or "[" in title


def has_caps_word(title: str) -> bool:
    return bool(CAPS_WORD.search(title))


def has_first_person(title: str) -> bool:
    return bool(FIRST_PERSON.search(_plain(title)))


def has_you(title: str) -> bool:
    return bool(YOU.search(_plain(title)))


def has_money(title: str) -> bool:
    return any(s in title for s in ("$", "£", "€"))


def title_length(title: str) -> str:
    n = len(title)
    return "under_40" if n < 40 else "40_to_59" if n < 60 else "60_plus"


def duration_bucket(seconds: int | None) -> str | None:
    if seconds is None or seconds <= 0:  # sync stores an unknown duration as 0
        return None
    if seconds < 480:
        return "under_8m"
    if seconds < 900:
        return "8_to_14m"
    if seconds < 1500:
        return "15_to_24m"
    return "25m_plus"


TITLE_FLAGS: dict[str, Callable[[str], bool]] = {
    "has_number": has_number,
    "starts_with_number": starts_with_number,
    "has_question": has_question,
    "has_colon_or_dash": has_colon_or_dash,
    "has_brackets": has_brackets,
    "has_caps_word": has_caps_word,
    "has_first_person": has_first_person,
    "has_you": has_you,
    "has_year": has_year,
    "has_money": has_money,
}
TITLE_BUCKETS = ("under_40", "40_to_59", "60_plus")
DURATION_BUCKETS = ("under_8m", "8_to_14m", "15_to_24m", "25m_plus")

MIN_COUNT = 10  # below this on either side, a result is marked insufficient
MIN_PER_CHANNEL = 3  # videos with and without a feature for a channel to count in channels_agree


@dataclass(frozen=True)
class Video:
    channel_id: str
    title: str
    duration_seconds: int | None
    win: bool


def wilson(wins: int, count: int, z: float = 1.96) -> list[float] | None:
    """Wilson score interval for a proportion. Behaves well for small counts and rates near 0 or 1."""
    if count == 0:
        return None
    p = wins / count
    denom = 1 + z * z / count
    centre = (p + z * z / (2 * count)) / denom
    half = z * math.sqrt(p * (1 - p) / count + z * z / (4 * count * count)) / denom
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


def _side(wins: int, count: int) -> dict:
    return {
        "count": count,
        "wins": wins,
        "win_rate": round(wins / count, 3) if count else None,
        "ci95": wilson(wins, count),
    }


def compare(videos: list[Video], has: Callable[[Video], bool]) -> dict:
    """Win rate of videos with a feature against videos without it, pooled and per channel."""
    w_wins = w_count = o_wins = o_count = 0
    per_channel: dict[str, list[int]] = {}  # channel -> [with_wins, with_count, without_wins, without_count]
    for v in videos:
        c = per_channel.setdefault(v.channel_id, [0, 0, 0, 0])
        if has(v):
            w_count += 1
            w_wins += v.win
            c[0] += v.win
            c[1] += 1
        else:
            o_count += 1
            o_wins += v.win
            c[2] += v.win
            c[3] += 1
    higher = lower = of = 0
    for ww, wc, ow, oc in per_channel.values():
        if wc >= MIN_PER_CHANNEL and oc >= MIN_PER_CHANNEL:
            of += 1
            if ww / wc > ow / oc:
                higher += 1
            elif ww / wc < ow / oc:
                lower += 1
    return {
        "with": _side(w_wins, w_count),
        "without": _side(o_wins, o_count),
        "channels_agree": {"higher": higher, "lower": lower, "of": of},
        "insufficient": w_count < MIN_COUNT or o_count < MIN_COUNT,
    }


def features(videos: list[Video], long_form: bool) -> dict:
    """Every feature, compared. Duration only applies to long-form videos."""
    out: dict = {name: compare(videos, lambda v, f=fn: f(v.title)) for name, fn in TITLE_FLAGS.items()}
    out["title_length"] = {b: compare(videos, lambda v, b=b: title_length(v.title) == b) for b in TITLE_BUCKETS}
    if long_form:
        timed = [v for v in videos if duration_bucket(v.duration_seconds) is not None]
        out["duration"] = {b: compare(timed, lambda v, b=b: duration_bucket(v.duration_seconds) == b) for b in DURATION_BUCKETS}
    return out

