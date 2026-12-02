from audible_to_yoto.audible_lib import Book
from audible_to_yoto.pipeline import stage_cards, stage_upload
from audible_to_yoto.pixel import number_icon, png_bytes
from audible_to_yoto.state import WorkDir, load_json


class FakeClient:
    def __init__(self):
        self.audio = []
        self.icons = []
        self.covers = []
        self.cards = []

    def upload_cover(self, jpeg):
        self.covers.append(jpeg)
        return "cov1", "https://cdn/cover.jpg"

    def upload_icon(self, png, filename):
        self.icons.append(filename)
        return f"icon{len(self.icons)}"

    def upload_audio(self, path, sha256, log=print):
        self.audio.append(path.name)
        return {"uploadId": "u", "transcodedSha256": f"t{sha256[:6]}", "duration": 120, "fileSize": 1000, "channels": "mono", "format": "mp3"}

    def create_or_update_card(self, body):
        self.cards.append(body)
        return {"cardId": body.get("cardId") or f"card{len(self.cards)}"}


def _prepare(tmp_path, chapters):
    wd = WorkDir(tmp_path, "ASIN").ensure()
    for ch in chapters:
        for t in ch.tracks:
            wd.track_path(t.no).write_bytes(f"audio{t.no}".encode())
        wd.icon_path(ch.index).write_bytes(png_bytes(number_icon(ch.index)))
    wd.cover_jpg.write_bytes(b"jpegdata")
    return wd


def test_upload_and_cards_are_idempotent(tmp_path, chapters):
    wd = _prepare(tmp_path, chapters)
    client = FakeClient()
    book = Book(asin="ASIN", title="Book", authors="Auth", description="D")
    log = lambda m: None

    track_info, icon_ids, cover_url = stage_upload(wd, chapters, wd.cover_jpg, client, log)
    assert cover_url == "https://cdn/cover.jpg"
    assert len(client.audio) == 4 and len(client.icons) == 4 and len(client.covers) == 1
    assert set(track_info) == {1, 2, 3, 4} and track_info[2]["trackUrl"].startswith("yoto:#t")
    assert icon_ids == {1: "icon1", 2: "icon2", 3: "icon3", 4: "icon4"}

    cards = stage_cards(wd, book, chapters, track_info, icon_ids, cover_url, client, log)
    assert len(cards) == 1 and cards[0]["cardId"] == "card1" and cards[0]["changed"]
    assert client.cards[0]["metadata"]["cover"] == {"imageL": "https://cdn/cover.jpg"}
    assert "cardId" not in client.cards[0]
    state = load_json(wd.card_json)
    assert state["cards"][0]["cardId"] == "card1"

    # Re-run: nothing re-uploaded, card not re-posted.
    track_info2, icon_ids2, cover_url2 = stage_upload(wd, chapters, wd.cover_jpg, client, log)
    assert len(client.audio) == 4 and len(client.icons) == 4 and len(client.covers) == 1
    cards2 = stage_cards(wd, book, chapters, track_info2, icon_ids2, cover_url2, client, log)
    assert cards2[0]["cardId"] == "card1" and not cards2[0]["changed"]
    assert len(client.cards) == 1

    # Change one icon -> that icon re-uploaded, card updated in place with cardId.
    wd.icon_path(2).write_bytes(png_bytes(number_icon(42)))
    track_info3, icon_ids3, cover_url3 = stage_upload(wd, chapters, wd.cover_jpg, client, log)
    assert len(client.icons) == 5 and icon_ids3[2] == "icon5"
    cards3 = stage_cards(wd, book, chapters, track_info3, icon_ids3, cover_url3, client, log)
    assert cards3[0]["changed"] and cards3[0]["cardId"] == "card1"
    assert client.cards[-1]["cardId"] == "card1"


def test_upload_without_cover_or_icon(tmp_path, chapters):
    wd = _prepare(tmp_path, chapters)
    wd.icon_path(3).unlink()
    client = FakeClient()
    track_info, icon_ids, cover_url = stage_upload(wd, chapters, None, client, lambda m: None)
    assert cover_url is None and icon_ids[3] is None and len(client.icons) == 3
    body_cards = stage_cards(wd, Book(asin="ASIN", title="B"), chapters, track_info, icon_ids, None, client, lambda m: None)
    assert body_cards[0]["cardId"] == "card1"
    assert "cover" not in client.cards[0]["metadata"]
    assert "display" not in client.cards[0]["content"]["chapters"][2]


def _stage_chapters_setup(tmp_path, markers):
    import json

    from audible_to_yoto.audible_lib import DownloadSet

    raw = {"content_metadata": {"chapter_info": {"chapters": [{"title": t, "start_offset_ms": s, "length_ms": n} for t, s, n in markers]}}}
    cj = tmp_path / "Book-chapters.json"
    cj.write_text(json.dumps(raw))
    audio = tmp_path / "Book-LC_128_44100_stereo.aax"
    audio.write_bytes(b"x")
    ds = DownloadSet(base="Book", audio_path=audio, kind="aax", chapters_path=cj, cover_path=None)
    wd = WorkDir(tmp_path / "work", "B1").ensure()
    return wd, ds


def _old_plan(wd, ds, chapter_dicts):
    """A chapters.json as written before PLAN_VERSION existed."""
    from audible_to_yoto.state import save_json

    save_json(wd.chapters_json, {"asin": "B1", "source": {"path": str(ds.audio_path), "kind": "aax"}, "bitrate": "64k", "skip_credits": False, "chapters": chapter_dicts})


def test_stage_chapters_rebuilds_old_plan_without_reconverting_unchanged_book(tmp_path):
    from audible_to_yoto.chapters import PLAN_VERSION, Chapter, plan_tracks
    from audible_to_yoto.pipeline import RunOptions, stage_chapters

    wd, ds = _stage_chapters_setup(tmp_path, [("1: A", 0, 60_000), ("2: B", 60_000, 60_000)])
    same = plan_tracks([Chapter(1, "1: A", 0, 60_000), Chapter(2, "2: B", 60_000, 60_000)], "64k")
    _old_plan(wd, ds, [c.to_dict() for c in same])
    wd.mp3_dir.mkdir(parents=True, exist_ok=True)
    (wd.mp3_dir / "001.mp3").write_bytes(b"keep")
    wd.icons_dir.mkdir(parents=True, exist_ok=True)
    (wd.icons_dir / "001.png").write_bytes(b"keep")

    chapters, reconvert = stage_chapters(wd, ds, RunOptions(), log=lambda m: None)
    assert len(chapters) == 2 and not reconvert
    assert (wd.mp3_dir / "001.mp3").exists() and (wd.icons_dir / "001.png").exists()
    assert load_json(wd.chapters_json, {})["plan_version"] == PLAN_VERSION


def test_stage_chapters_rejoins_split_book_and_retires_icons(tmp_path):
    from audible_to_yoto.chapters import Chapter, plan_tracks
    from audible_to_yoto.pipeline import RunOptions, stage_chapters

    markers = [("1: A", 0, 60_000), ("1: A", 60_000, 60_000), ("2: B", 120_000, 60_000)]
    wd, ds = _stage_chapters_setup(tmp_path, markers)
    split = plan_tracks([Chapter(i, t, s, n) for i, (t, s, n) in enumerate(markers, 1)], "64k")
    _old_plan(wd, ds, [c.to_dict() for c in split])
    wd.mp3_dir.mkdir(parents=True, exist_ok=True)
    for n in (1, 2, 3):
        (wd.mp3_dir / f"{n:03d}.mp3").write_bytes(b"old")
    wd.icons_dir.mkdir(parents=True, exist_ok=True)
    (wd.icons_dir / "002.png").write_bytes(b"old")
    wd.icons_json.write_text("{}")
    logs = []

    chapters, reconvert = stage_chapters(wd, ds, RunOptions(), log=logs.append)
    assert [(c.title, c.length_ms) for c in chapters] == [("1: A", 120_000), ("2: B", 60_000)]
    assert reconvert and not list(wd.mp3_dir.glob("*.mp3"))
    assert not wd.icons_json.exists() and (wd.path / "icons.old" / "icons" / "002.png").exists()
    assert any("matched again" in m for m in logs)

    # Second run: plan is current, nothing changes.
    chapters2, reconvert2 = stage_chapters(wd, ds, RunOptions(), log=logs.append)
    assert len(chapters2) == 2 and not reconvert2


def test_stage_chapters_title_override_updates_card_but_not_audio(tmp_path):
    import json

    from audible_to_yoto.pipeline import RunOptions, stage_chapters

    wd, ds = _stage_chapters_setup(tmp_path, [("Chapter 1", 0, 60_000), ("Chapter 2", 60_000, 60_000)])
    ov = tmp_path / "B1.json"
    logs = []
    stage_chapters(wd, ds, RunOptions(), log=logs.append, overrides_path=ov)  # no file yet
    assert "overrides_sha" not in load_json(wd.chapters_json, {})
    wd.mp3_dir.mkdir(parents=True, exist_ok=True)
    (wd.mp3_dir / "001.mp3").write_bytes(b"keep")
    wd.icons_dir.mkdir(parents=True, exist_ok=True)
    (wd.icons_dir / "001.png").write_bytes(b"old")

    ov.write_text(json.dumps({"chapters": {"1": {"title": "The Door", "icon": "door"}}}))
    chapters, reconvert = stage_chapters(wd, ds, RunOptions(), log=logs.append, overrides_path=ov)
    assert [(c.title, c.icon_tag) for c in chapters] == [("The Door", "door"), ("Chapter 2", None)]
    assert not reconvert and (wd.mp3_dir / "001.mp3").exists()  # no re-encode, so no re-upload
    assert (wd.path / "icons.old" / "icons" / "001.png").exists()  # icons matched again
    assert load_json(wd.chapters_json, {})["overrides_sha"]

    # Unchanged file: plan reused as is.
    assert stage_chapters(wd, ds, RunOptions(), log=logs.append, overrides_path=ov)[1] is False
    # Removing the file restores Audible's titles, still without re-encoding.
    ov.unlink()
    chapters, reconvert = stage_chapters(wd, ds, RunOptions(), log=logs.append, overrides_path=ov)
    assert [c.title for c in chapters] == ["Chapter 1", "Chapter 2"] and not reconvert


def test_stage_chapters_bad_overrides_file_is_a_clear_error(tmp_path):
    import pytest

    from audible_to_yoto.pipeline import PipelineError, RunOptions, stage_chapters

    wd, ds = _stage_chapters_setup(tmp_path, [("Chapter 1", 0, 60_000)])
    ov = tmp_path / "B1.json"
    ov.write_text('{"chapters": {"1": {"title": "x",}}}')
    with pytest.raises(PipelineError, match="B1.json"):
        stage_chapters(wd, ds, RunOptions(), log=lambda m: None, overrides_path=ov)


def test_stage_chapters_warns_about_chapters_past_the_end(tmp_path):
    import json

    from audible_to_yoto.pipeline import RunOptions, stage_chapters

    wd, ds = _stage_chapters_setup(tmp_path, [("Chapter 1", 0, 60_000)])
    ov = tmp_path / "B1.json"
    ov.write_text(json.dumps({"chapters": {"1": "One", "9": "Nine"}}))
    logs = []
    stage_chapters(wd, ds, RunOptions(), log=logs.append, overrides_path=ov)
    assert any("[9]" in m and "ignored" in m for m in logs)
