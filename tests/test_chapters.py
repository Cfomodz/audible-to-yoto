import pytest

from audible_to_yoto.chapters import (
    Chapter,
    bytes_per_second,
    chapter_number,
    estimate_bytes,
    flatten_raw,
    is_credits,
    normalize_chapters,
    overlay_label,
    plan_tracks,
    track_title,
)


def test_normalize_keeps_real_titles_and_order(hp_raw):
    chs = normalize_chapters(hp_raw)
    assert [c.title for c in chs] == ["Opening Credits", "1: The Boy Who Lived", "2: The Vanishing Glass", "End Credits"]
    assert [c.index for c in chs] == [1, 2, 3, 4]
    assert chs[0].credits and chs[3].credits and not chs[1].credits
    assert chs[1].start_ms == 63970 and chs[1].end_ms == 1794414


def test_normalize_skip_credits_renumbers(hp_raw):
    chs = normalize_chapters(hp_raw, skip_credits=True)
    assert [c.title for c in chs] == ["1: The Boy Who Lived", "2: The Vanishing Glass"]
    assert [c.index for c in chs] == [1, 2]


def test_normalize_drops_zero_length_and_sorts():
    raw = {"content_metadata": {"chapter_info": {"chapters": [
        {"title": "B", "start_offset_ms": 500, "length_ms": 10},
        {"title": "Z", "start_offset_ms": 900, "length_ms": 0},
        {"title": "A", "start_offset_ms": 0, "length_ms": 500},
    ]}}}
    assert [c.title for c in normalize_chapters(raw)] == ["A", "B"]


def test_flatten_nested_prefixes_parent():
    nested = [{"title": "Part One", "start_offset_ms": 0, "length_ms": 0, "chapters": [
        {"title": "Chapter 1", "start_offset_ms": 0, "length_ms": 5},
        {"title": "Chapter 2", "start_offset_ms": 5, "length_ms": 5},
    ]}]
    flat = flatten_raw(nested)
    assert [c["title"] for c in flat] == ["Part One - Chapter 1", "Part One - Chapter 2"]


def test_credits_and_numbers():
    assert is_credits("Opening Credits") and is_credits(" end credits ") and is_credits("Closing Credits")
    assert not is_credits("Credits Roll")
    assert chapter_number("7: The Sorting Hat") == 7
    assert chapter_number("Chapter 12") == 12
    assert chapter_number("12 - Quidditch") == 12
    assert chapter_number("Epilogue") is None


def test_overlay_label():
    assert overlay_label(Chapter(index=3, title="7: The Sorting Hat", start_ms=0, length_ms=1)) == "7"
    assert overlay_label(Chapter(index=3, title="Epilogue", start_ms=0, length_ms=1)) == "3"
    assert overlay_label(Chapter(index=1, title="Opening Credits", start_ms=0, length_ms=1, credits=True)) == ""


def test_bitrate_math():
    assert bytes_per_second("64k") == 8000
    assert bytes_per_second("128K") == 16000
    assert estimate_bytes(3_600_000, "64k") == 28_800_000


def test_plan_tracks_splits_long_chapter():
    hour = 60 * 60 * 1000
    chs = [
        Chapter(index=1, title="Short", start_ms=0, length_ms=1000),
        Chapter(index=2, title="Long", start_ms=1000, length_ms=hour + 60_000),
        Chapter(index=3, title="After", start_ms=hour + 61_000, length_ms=1000),
    ]
    plan_tracks(chs, "64k")
    assert [len(c.tracks) for c in chs] == [1, 2, 1]
    assert [t.no for c in chs for t in c.tracks] == [1, 2, 3, 4]
    long_tracks = chs[1].tracks
    assert long_tracks[0].start_ms == 1000
    assert long_tracks[1].start_ms == 1000 + long_tracks[0].length_ms
    assert sum(t.length_ms for t in long_tracks) == hour + 60_000
    assert all(t.length_ms <= hour for t in long_tracks)
    assert track_title(chs[1], long_tracks[1]) == "Long (2/2)"
    assert track_title(chs[0], chs[0].tracks[0]) == "Short"
    assert chs[1].tracks[0].file == "mp3/002.mp3"


def test_plan_tracks_splits_by_size_at_high_bitrate():
    ch = Chapter(index=1, title="Big", start_ms=0, length_ms=50 * 60 * 1000)
    plan_tracks([ch], "320k")  # 50 min at 40 KB/s = 120 MB > 95 MB cap
    assert len(ch.tracks) == 2


def test_round_trip_dict(chapters):
    d = chapters[1].to_dict()
    assert d["tracks"][0]["file"] == "mp3/002.mp3"
    back = Chapter.from_dict(d)
    assert back == chapters[1]


def _raw(markers):
    return {"content_metadata": {"chapter_info": {"chapters": [
        {"title": t, "start_offset_ms": s, "length_ms": n} for t, s, n in markers
    ]}}}


def test_joins_back_to_back_markers_with_same_title():
    chs = normalize_chapters(_raw([
        ("Intro", 0, 1000),
        ("Chapter 1: Mrs. Whatsit", 1000, 400_000),
        ("Chapter 1: Mrs. Whatsit", 401_000, 450_000),
        ("Chapter 1: Mrs. Whatsit", 851_000, 440_000),
        ("Chapter 2: Mrs. Who", 1_291_000, 460_000),
        ("Chapter 2: Mrs. Who", 1_751_000, 545_000),
    ]))
    assert [(c.index, c.title, c.start_ms, c.length_ms) for c in chs] == [
        (1, "Intro", 0, 1000),
        (2, "Chapter 1: Mrs. Whatsit", 1000, 1_290_000),
        (3, "Chapter 2: Mrs. Who", 1_291_000, 1_005_000),
    ]


def test_join_tolerates_tiny_gap_but_not_real_gap_or_interruption():
    chs = normalize_chapters(_raw([
        ("A", 0, 1000), ("A", 1500, 1000),        # 500 ms gap: joined
        ("A", 10_000, 1000),                       # 7.5 s gap: separate
        ("B", 11_000, 1000), ("A", 12_000, 1000),  # same title, not adjacent: separate
    ]))
    assert [(c.title, c.start_ms, c.length_ms) for c in chs] == [("A", 0, 2500), ("A", 10_000, 1000), ("B", 11_000, 1000), ("A", 12_000, 1000)]


def test_untitled_markers_are_not_joined():
    chs = normalize_chapters(_raw([("", 0, 1000), ("", 1000, 1000)]))
    assert [c.title for c in chs] == ["Chapter 1", "Chapter 2"]


def test_joined_chapter_over_an_hour_is_split_into_parts():
    chs = plan_tracks(normalize_chapters(_raw([("Long", i * 1_800_000, 1_800_000) for i in range(3)])), "64k")
    assert len(chs) == 1 and chs[0].length_ms == 5_400_000
    assert [t.parts for t in chs[0].tracks] == [2, 2]


def test_join_then_skip_credits():
    chs = normalize_chapters(_raw([("Opening Credits", 0, 10), ("Opening Credits", 10, 10), ("1: Go", 20, 100)]), skip_credits=True)
    assert [(c.index, c.title) for c in chs] == [(1, "1: Go")]


def test_parse_overrides_accepts_objects_and_shorthand():
    from audible_to_yoto.chapters import parse_overrides

    got = parse_overrides({"source": "note", "chapters": {"1": {"title": " An Unexpected Party ", "icon": "door"}, "2": "Roast Mutton", "3": {"icon": "ring", "other": 1}}})
    assert got == {1: {"title": "An Unexpected Party", "icon": "door"}, 2: {"title": "Roast Mutton"}, 3: {"icon": "ring"}}


@pytest.mark.parametrize("bad", [
    [], {"chapters": []}, {"chapters": {"one": "x"}}, {"chapters": {"0": "x"}},
    {"chapters": {"1": 5}}, {"chapters": {"1": {"title": ""}}}, {"chapters": {"1": {"icon": 3}}},
])
def test_parse_overrides_rejects_bad_shapes(bad):
    from audible_to_yoto.chapters import parse_overrides

    with pytest.raises(ValueError):
        parse_overrides(bad)


def test_overrides_apply_after_joining_and_count_credits():
    raw = _raw([("Opening Credits", 0, 10), ("Chapter 1", 10, 50), ("Chapter 1", 60, 50), ("Chapter 2", 110, 50), ("End Credits", 160, 10)])
    chs = normalize_chapters(raw, overrides={2: {"title": "The Door", "icon": "door"}, 3: {"icon": "cat"}})
    assert [(c.index, c.title, c.icon_tag) for c in chs] == [
        (1, "Opening Credits", None), (2, "The Door", "door"), (3, "Chapter 2", "cat"), (4, "End Credits", None)]
    # Same numbering with --skip-credits: overrides refer to the book's chapters, not card positions.
    skipped = normalize_chapters(raw, skip_credits=True, overrides={2: {"title": "The Door"}})
    assert [(c.index, c.title) for c in skipped] == [(1, "The Door"), (2, "Chapter 2")]


def test_icon_tag_round_trips_and_is_absent_when_unset():
    plain = Chapter(index=1, title="A", start_ms=0, length_ms=1)
    assert "icon_tag" not in plain.to_dict()
    tagged = Chapter(index=1, title="A", start_ms=0, length_ms=1, icon_tag="cat")
    assert Chapter.from_dict(tagged.to_dict()).icon_tag == "cat"
