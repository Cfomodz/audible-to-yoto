import pytest

from audible_to_yoto.cli import build_parser


def test_run_requires_selector():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["run"])
    with pytest.raises(SystemExit):
        parser.parse_args(["run", "--asin", "A", "--title", "T"])


def test_run_defaults():
    args = build_parser().parse_args(["run", "--asin", "B017V4IM1G"])
    assert args.asin == "B017V4IM1G" and args.bitrate == "64k"
    assert not args.no_upload and not args.skip_credits


def test_run_all_and_options():
    args = build_parser().parse_args(["run", "--all", "--no-upload", "--bitrate", "96k", "--skip-credits", "--force-icons", "--preview"])
    assert args.all and args.no_upload and args.bitrate == "96k" and args.skip_credits
    assert args.force_icons and args.preview


def test_no_model_or_effort_flags():
    parser = build_parser()
    for argv in (["run", "--asin", "A", "--model", "opus"], ["run", "--asin", "A", "--effort", "high"], ["run", "--asin", "A", "--icons", "numbers"]):
        with pytest.raises(SystemExit):
            parser.parse_args(argv)


def test_icons_has_no_all():
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["icons", "--all"])
    args = parser.parse_args(["icons", "--title", "matilda", "--regenerate"])
    assert args.title == "matilda" and args.regenerate


def test_setup_and_login_flags():
    parser = build_parser()
    assert parser.parse_args(["setup", "--skip-login", "--no-browser"]).skip_login
    assert parser.parse_args(["login", "--no-browser"]).no_browser
    assert parser.parse_args(["list", "--refresh"]).refresh


def test_run_downloaded_selector():
    parser = build_parser()
    args = parser.parse_args(["run", "--downloaded"])
    assert args.downloaded and args.asin is None and not args.all
    for argv in (["run", "--downloaded", "--all"], ["run", "--downloaded", "--asin", "A"], ["icons", "--downloaded"]):
        with pytest.raises(SystemExit):
            parser.parse_args(argv)


def test_books_downloaded_uses_local_files_only(tmp_path, monkeypatch):
    import json

    from audible_to_yoto import audible_lib, cli
    from audible_to_yoto.audible_lib import AudibleError
    from audible_to_yoto.config import Config

    cfg = Config(data_dir=str(tmp_path))
    cfg.aax_dir.mkdir()
    (cfg.aax_dir / "library.json").write_text(json.dumps([{"asin": "B1", "title": "Matilda"}, {"asin": "B2", "title": "The BFG"}]))
    monkeypatch.setattr(audible_lib, "is_configured", lambda: True)
    monkeypatch.setattr(audible_lib, "download", lambda *a, **k: pytest.fail("must not download"))
    args = build_parser().parse_args(["run", "--downloaded"])

    with pytest.raises(AudibleError, match="No downloaded books"):
        cli._books(cfg, args)

    (cfg.aax_dir / "Matilda-chapters.json").write_text(json.dumps({"content_metadata": {"content_reference": {"asin": "B1"}}}))
    (cfg.aax_dir / "Matilda-LC_128_44100_stereo.aax").write_bytes(b"x")
    assert [b.asin for b in cli._books(cfg, args)] == ["B1"]
