"""The CI-failure dedup store must not fail silently.

A corrupt or unwritable dedup file used to be swallowed with no trace, so a
restart could re-open duplicate Linear tickets and nobody could see why.
A missing file on first boot is normal and must stay quiet.
"""
import logging

from app.server.routes import webhooks


def test_corrupt_dedup_file_is_logged(tmp_path, monkeypatch, caplog):
    bad = tmp_path / "dedup-run-ids.json"
    bad.write_text("{not json")
    monkeypatch.setattr(webhooks, "_DEDUP_FILE", bad)
    with caplog.at_level(logging.WARNING):
        assert webhooks._load_dedup_set() == set()
    assert any("dedup" in r.getMessage().lower() for r in caplog.records)


def test_missing_dedup_file_is_quiet(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(webhooks, "_DEDUP_FILE", tmp_path / "absent.json")
    with caplog.at_level(logging.WARNING):
        assert webhooks._load_dedup_set() == set()
    assert not caplog.records


def test_failed_dedup_save_is_logged(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(webhooks, "_DEDUP_FILE", tmp_path / "no-such-dir" / "d.json")
    with caplog.at_level(logging.WARNING):
        webhooks._save_dedup_set({"k"})
    assert any("dedup" in r.getMessage().lower() for r in caplog.records)


def test_dedup_file_that_is_not_a_list_is_logged_and_ignored(tmp_path, monkeypatch, caplog):
    bad = tmp_path / "dedup-run-ids.json"
    bad.write_text('{"abc": "not a list"}')
    monkeypatch.setattr(webhooks, "_DEDUP_FILE", bad)
    with caplog.at_level(logging.WARNING):
        assert webhooks._load_dedup_set() == set()
    assert any("dedup" in r.getMessage().lower() for r in caplog.records)
