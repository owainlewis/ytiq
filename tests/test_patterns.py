from ytiq import patterns
from ytiq.patterns import Video


def test_title_features():
    assert patterns.has_number("Top 10 tips") and patterns.starts_with_number("10 tips")
    assert not patterns.starts_with_number("Top 10 tips")
    # A year is its own feature, not a number.
    assert patterns.has_year("Best laptops 2026") and not patterns.has_number("Best laptops 2026")
    assert patterns.has_number("Best 5 laptops of 2026")
    # Short acronyms don't count as shouting.
    assert not patterns.has_caps_word("GPT vs Claude")
    assert patterns.has_caps_word("I tried THIS")
    assert patterns.has_first_person("I tried THIS") and patterns.has_first_person("Why I’m quitting")
    assert not patterns.has_first_person("Mindset matters")  # "me" inside a word
    assert patterns.has_you("What you're missing") and not patterns.has_you("Young creators")
    assert patterns.has_question("Is it worth it?")
    assert patterns.has_colon_or_dash("Claude: a review") and patterns.has_colon_or_dash("Claude — a review")
    assert not patterns.has_colon_or_dash("Self-hosted AI")
    assert patterns.has_brackets("My setup (2026)") and patterns.has_money("$100 vs $1000")


def test_buckets_are_half_open():
    assert patterns.title_length("x" * 39) == "under_40"
    assert patterns.title_length("x" * 40) == "40_to_59"
    assert patterns.title_length("x" * 60) == "60_plus"
    assert patterns.duration_bucket(479) == "under_8m"
    assert patterns.duration_bucket(480) == "8_to_14m"
    assert patterns.duration_bucket(900) == "15_to_24m"
    assert patterns.duration_bucket(1500) == "25m_plus"
    assert patterns.duration_bucket(None) is None
    assert patterns.duration_bucket(0) is None  # unknown, as sync stores it


def test_wilson_interval():
    assert patterns.wilson(0, 0) is None
    low, high = patterns.wilson(6, 10)
    assert 0.31 < low < 0.32 and 0.83 < high < 0.84
    assert patterns.wilson(0, 10)[0] == 0.0


def spec_dataset() -> list[Video]:
    """The dataset in the spec's test plan."""
    a = [Video("A", f"{i} ideas", 600, True) for i in range(4)]
    a += [Video("A", f"{i} tips", 600, False) for i in range(2)]
    a += [Video("A", "Plain title", 600, False) for _ in range(4)]
    b = [Video("B", f"{i} ideas", 600, True) for i in range(2)]
    b += [Video("B", f"{i} tips", 600, False) for i in range(2)]
    b += [Video("B", "Plain title", 600, False) for _ in range(6)]
    return a + b


def test_compare_matches_spec_dataset():
    result = patterns.compare(spec_dataset(), lambda v: patterns.has_number(v.title))
    assert result["with"]["count"] == 10 and result["with"]["wins"] == 6 and result["with"]["win_rate"] == 0.6
    assert result["without"]["count"] == 10 and result["without"]["wins"] == 0 and result["without"]["win_rate"] == 0.0
    assert result["channels_agree"] == {"higher": 2, "lower": 0, "of": 2}
    assert result["insufficient"] is False


def test_compare_marks_small_samples():
    result = patterns.compare(spec_dataset(), lambda v: patterns.has_question(v.title))
    assert result["with"] == {"count": 0, "wins": 0, "win_rate": None, "ci95": None}
    assert result["insufficient"] is True


def test_features_skip_duration_for_shorts():
    assert "duration" in patterns.features(spec_dataset(), long_form=True)
    assert "duration" not in patterns.features(spec_dataset(), long_form=False)


def test_unknown_durations_are_left_out_of_duration_only():
    videos = spec_dataset() + [Video("A", "10 unknown", 0, True)]
    out = patterns.features(videos, long_form=True)
    assert out["duration"]["under_8m"]["with"]["count"] == 0
    assert out["duration"]["8_to_14m"]["with"]["count"] == 20
    assert out["has_number"]["with"]["count"] == 11  # still counted for title features
