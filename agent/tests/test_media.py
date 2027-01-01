from __future__ import annotations

import sqlite3
from pathlib import Path

from app.media import (
    MediaService,
    QBittorrentClient,
    _split_size,
    extract_title_episodes,
    extract_title_from_filename,
    is_batch_title,
    parse_episode,
    passes_quality_filters,
)
from app.store import Store


def _create_shoko_db(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript(
        """
        CREATE TABLE AnimeSeries (
            AnimeSeriesID INTEGER PRIMARY KEY, AniDB_ID INTEGER, MissingEpisodeCount INTEGER
        );
        CREATE TABLE AniDB_Anime (
            AnimeID INTEGER PRIMARY KEY, MainTitle TEXT, BeginYear INTEGER, EndDate TEXT
        );
        CREATE TABLE AnimeEpisode (
            AnimeEpisodeID INTEGER PRIMARY KEY, AnimeSeriesID INTEGER,
            AniDB_EpisodeID INTEGER, IsHidden INTEGER DEFAULT 0
        );
        CREATE TABLE AniDB_Episode (
            EpisodeID INTEGER PRIMARY KEY, AnimeID INTEGER, EpisodeType INTEGER,
            EpisodeNumber TEXT
        );
        CREATE TABLE CrossRef_File_Episode (
            Hash TEXT, FileSize INTEGER, EpisodeID INTEGER
        );
        CREATE TABLE VideoLocal (
            VideoLocalID INTEGER PRIMARY KEY, Hash TEXT, FileSize INTEGER,
            IsIgnored INTEGER DEFAULT 0
        );
        CREATE TABLE VideoLocal_Place (
            ID INTEGER PRIMARY KEY, VideoID INTEGER, RelativePath TEXT
        );
        CREATE TABLE Metadata_Title (
            EntitySource INTEGER, EntityType INTEGER, EntityID TEXT,
            Value TEXT, IsEnabled INTEGER DEFAULT 1
        );
        CREATE TABLE AniDB_Anime_Relation (
            AnimeID INTEGER, RelatedAnimeID INTEGER, RelationType TEXT, Verified INTEGER DEFAULT 1
        );
        """
    )
    con.execute("INSERT INTO AniDB_Anime VALUES (187, 'Sakamoto Days (2025)', 2025, '2025-09-16')")
    con.execute("INSERT INTO AnimeSeries VALUES (187, 187, 2)")
    con.execute("INSERT INTO AniDB_Episode VALUES (101, 187, 1, '1')")
    con.execute("INSERT INTO AniDB_Episode VALUES (102, 187, 1, '2')")
    con.execute("INSERT INTO AnimeEpisode VALUES (201, 187, 101, 0)")
    con.execute("INSERT INTO AnimeEpisode VALUES (202, 187, 102, 0)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '187', 'SAKAMOTO DAYS', 1)")
    con.commit()
    con.close()


def _rss(items: list[tuple[str, str, str, str]]) -> list[dict]:
    out = []
    for title, info_hash, seeders, size in items:
        out.append(
            {
                "title": title,
                "info_hash": info_hash,
                "seeders": int(seeders),
                "leechers": 1,
                "trusted": False,
                "size_text": size,
                "size_bytes": _split_size(size),
                "magnet": f"magnet:?xt=urn:btih:{info_hash}&dn=x",
                "link": f"https://nyaa.si/download/{info_hash}.torrent",
                "category": "Anime - English-translated",
                "published": "",
                "description": title,
            }
        )
    return out


class FakeQB:
    def __init__(self):
        self.categories = []
        self.added = []
        self.files = {}

    def ensure_category(self, category: str, save_path: str) -> None:
        self.categories.append((category, save_path))

    def add_torrent(self, url: str, category: str, save_path: str) -> dict:
        self.added.append((url, category, save_path))
        return {"added_torrent_ids": ["h1"], "failure_count": 0, "success_count": 1}

    def torrent_info(self, info_hash: str):
        return {"hash": info_hash, "progress": 1.0, "state": "uploading"}

    def torrent_files(self, info_hash: str):
        return self.files.get(info_hash, [])


def test_should_parse_episode_and_filter_dual_or_multi_audio_1080p():
    assert parse_episode("[FAV] Death Note - 10 [BD 540p].mkv")[2] == 10
    assert parse_episode("[Group] Show - S02E05 (1080p).mkv")[2] == 5
    assert passes_quality_filters("Show S01E05 1080p [Dual Audio]")
    assert passes_quality_filters("Show S01E05 (1080p) [Multi-Audio]")
    assert not passes_quality_filters("Show S01E05 720p [Dual Audio]")
    assert not passes_quality_filters("Show S01E05 1080p [English Dub]")
    assert extract_title_episodes("[Group] Show - 05 (1080p)") == {5}
    assert is_batch_title("[Group] Show (Season 01) [1080p] (Batch)")


def test_should_search_nyaa_and_require_approval_before_qbittorrent(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    library = tmp_path / "anime"
    staging = library / "_downloads"
    library.mkdir()
    staging.mkdir()
    store = Store(":memory:")

    items = _rss(
        [
            ("[Group] Sakamoto Days S01E01 1080p Dual Audio", "h1", "50", "1.2 GiB"),
            ("[Group] Sakamoto Days (Season 01) Complete 1080p Multi-Audio Batch", "h2", "90", "9.0 GiB"),
            ("[Group] Sakamoto Days S01E02 720p Dual Audio", "h3", "100", "1.0 GiB"),
            ("[Group] Sakamoto Days S01E02 1080p English Dub", "h4", "100", "1.0 GiB"),
        ]
    )
    service = MediaService(
        store,
        shoko_db=str(db),
        library_root=str(library),
        staging_dir=str(staging),
        nyaa_fetcher=lambda query: items,
    )
    fake_qb = FakeQB()
    monkeypatch.setattr(service, "_qb", lambda: fake_qb)

    missing = service.missing()
    assert missing["total"] == 1
    assert missing["series"][0]["missing_regular"] == [1, 2]

    search = service.search_nyaa(187)
    assert search["added"] == 2
    assert all(r["status"] == "pending_review" for r in search["results"])
    assert fake_qb.added == []

    single = next(r for r in search["results"] if not r["is_batch"])
    service.approve_review(single["id"])
    assert len(fake_qb.added) == 1
    fake_qb.files["h1"] = [{"name": "Sakamoto Days - 01.mkv"}]
    (staging / "Sakamoto Days - 01.mkv").write_text("video")
    service.poll_downloads()
    rec = store.get_media_review(single["id"])
    assert rec["status"] == "imported"
    dest = library / "Sakamoto Days (2025)" / "Season 01" / "Sakamoto Days - 01.mkv"
    assert dest.is_file()


def test_should_reject_review_without_downloading(tmp_path):
    store = Store(":memory:")
    rec = store.add_media_review(
        {
            "series_id": 1,
            "series_title": "Show",
            "episode_key": "1",
            "episode_numbers": [1],
            "result_title": "Show S01E01 1080p Dual Audio",
            "info_hash": "abc",
            "magnet": "magnet:?xt=urn:btih:abc",
        }
    )
    service = MediaService(store, shoko_db=str(tmp_path / "missing.db"))
    updated = service.reject_review(rec["id"])["review"]
    assert updated["status"] == "rejected"


def test_should_accept_qbittorrent_json_add_response_and_record_logs(monkeypatch):
    class FakeResponse:
        def __init__(self, status_code, text, payload=None):
            self.status_code = status_code
            self.text = text
            self._payload = payload

        def json(self):
            return self._payload

    class FakeHttpClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, path, **kwargs):
            if path.endswith("/auth/login"):
                return FakeResponse(204, "")
            return FakeResponse(
                200,
                '{"added_torrent_ids":["abc"],"failure_count":0,"pending_count":0,"success_count":1}',
                {"added_torrent_ids": ["abc"], "failure_count": 0, "pending_count": 0, "success_count": 1},
            )

    monkeypatch.setattr(QBittorrentClient, "_client", lambda self: FakeHttpClient())
    result = QBittorrentClient("http://qbit", "u", "p").add_torrent("magnet:?xt=urn:btih:abc", "cat", "/save")
    assert result["success_count"] == 1

    store = Store(":memory:")
    store.log_media("error", "approve_failed", "qBittorrent add failed", target="rev1", detail={"http": 200})
    logs = store.list_media_logs()
    assert logs[0]["action"] == "approve_failed"
    assert "http" in logs[0]["detail"]


def _create_desktop_db(path: Path) -> None:
    _create_shoko_db(path)
    con = sqlite3.connect(path)
    con.execute("INSERT INTO AniDB_Anime VALUES (1, 'Sample Show (2025)', 2025, '2025-09-16')")
    con.execute("INSERT INTO AnimeSeries VALUES (1, 1, 1)")
    con.execute("INSERT INTO AniDB_Episode VALUES (301, 1, 1, '1')")
    con.execute("INSERT INTO AniDB_Episode VALUES (302, 1, 1, '2')")
    con.execute("INSERT INTO AnimeEpisode VALUES (401, 1, 301, 0)")
    con.execute("INSERT INTO AnimeEpisode VALUES (402, 1, 302, 0)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '1', 'Sample Show', 1)")
    # Episode 1 already exists/linked in the library -> should be treated as duplicate.
    con.execute("INSERT INTO VideoLocal VALUES (900, 'hash1', 100, 0)")
    con.execute("INSERT INTO VideoLocal_Place VALUES (901, 900, 'Sample Show (2025)/Season 01/Sample Show - S01E01.mkv')")
    con.execute("INSERT INTO CrossRef_File_Episode VALUES ('hash1', 100, 301)")
    con.commit()
    con.close()


def test_desktop_import_moves_non_duplicates_and_skips_linked_episodes(tmp_path):
    import os
    import time

    db = tmp_path / "shoko.db3"
    _create_desktop_db(db)
    completed = tmp_path / "completed"
    ugreen_anime = tmp_path / "ugreen_anime"
    ugreen_anime.mkdir()
    src_dir = completed / "Sample Show" / "Season 1"
    src_dir.mkdir(parents=True)
    dup = src_dir / "Sample Show - S01E01.mkv"
    new = src_dir / "Sample Show - S01E02.mkv"
    dup.write_text("dup")
    new.write_text("new")
    old = time.time() - 3600
    os.utime(dup, (old, old))
    os.utime(new, (old, old))
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        ugreen_anime_root=str(ugreen_anime),
        desktop_downloads_dir=str(completed),
        library_root=str(tmp_path / "nfs_anime"),
    )
    result = service.import_desktop_completed(dry_run=False)
    assert len(result["moved"]) == 1
    assert len(result["duplicates"]) == 1
    assert result["moved"][0]["dest"].endswith("Sample Show (2025)/Season 01/Sample Show - S01E02.mkv")
    assert (ugreen_anime / "Sample Show (2025)" / "Season 01" / "Sample Show - S01E02.mkv").is_file()
    assert dup.is_file()  # duplicate left in completed folder
    assert not new.exists()
    logs = store.list_media_logs()
    assert logs[0]["action"] == "desktop_import"

    undone = service.undo_last_desktop_import()
    assert undone["ok"] is True
    assert len(undone["undone"]) == 1
    assert new.is_file()
    assert not (ugreen_anime / "Sample Show (2025)" / "Season 01" / "Sample Show - S01E02.mkv").exists()


def test_desktop_import_maps_absolute_episode_numbering_to_sequel_season(tmp_path):
    import os
    import time

    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO AniDB_Anime VALUES (101, 'Sample Show (2023)', 2023, '2023-12-01')")
    con.execute("INSERT INTO AniDB_Anime VALUES (102, 'Sample Show 2nd Season', 2024, '2024-12-01')")
    con.execute("INSERT INTO AniDB_Anime VALUES (103, 'Sample Show 3rd Season', 2025, '2025-12-01')")
    con.execute("INSERT INTO AnimeSeries VALUES (2, 101, 1)")
    con.execute("INSERT INTO AnimeSeries VALUES (3, 102, 1)")
    con.execute("INSERT INTO AnimeSeries VALUES (4, 103, 2)")
    for idx, (aid, ep) in enumerate([(101, 1), (101, 2), (102, 1), (102, 2), (103, 1), (103, 2)]):
        con.execute("INSERT INTO AniDB_Episode VALUES (?, ?, 1, ?)", (700 + idx, aid, str(ep)))
    # Series 2 (2nd season) has 2 episodes, series 1 has 2 -> offset 4 for 3rd season.
    for idx, (sid, eid) in enumerate([(2, 700), (2, 701), (3, 702), (3, 703), (4, 704), (4, 705)]):
        con.execute("INSERT INTO AnimeEpisode VALUES (?, ?, ?, 0)", (800 + idx, sid, eid))
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '101', 'Sample Show', 1)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '102', 'Sample Show 2nd Season', 1)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '102', 'Sample Show Season 2', 1)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '103', 'Sample Show 3rd Season', 1)")
    con.execute("INSERT INTO Metadata_Title VALUES (0, 2, '103', 'Sample Show Season 3', 1)")
    con.execute("INSERT INTO AniDB_Anime_Relation(AnimeID, RelatedAnimeID, RelationType) VALUES (102, 101, 'prequel')")
    con.execute("INSERT INTO AniDB_Anime_Relation(AnimeID, RelatedAnimeID, RelationType) VALUES (103, 102, 'prequel')")
    # Existing folder evidence for season 2 (the prequel of season 3).
    con.execute("INSERT INTO VideoLocal VALUES (910, 'hash2', 200, 0)")
    con.execute("INSERT INTO VideoLocal_Place VALUES (911, 910, 'Sample Show (2023)/Season 02/Sample Show - S02E01.mkv')")
    con.execute("INSERT INTO CrossRef_File_Episode VALUES ('hash2', 200, 702)")
    con.commit()
    con.close()

    completed = tmp_path / "completed"
    ugreen_anime = tmp_path / "ugreen_anime"
    ugreen_anime.mkdir()
    src_dir = completed / "Sample Show S3"
    src_dir.mkdir(parents=True)
    src = src_dir / "Sample Show - 05 [BD 1080p FLAC].mkv"
    src.write_text("episode")
    old = time.time() - 3600
    os.utime(src, (old, old))
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        ugreen_anime_root=str(ugreen_anime),
        desktop_downloads_dir=str(completed),
        library_root=str(tmp_path / "nfs_anime"),
    )
    result = service.import_desktop_completed(dry_run=False)
    assert len(result["moved"]) == 1
    dest = ugreen_anime / "Sample Show (2023)" / "Season 03" / "Sample Show - S03E01 [BD 1080p FLAC].mkv"
    assert dest.is_file()
    assert not src.exists()


def test_autolink_links_imported_file_when_shoko_leaves_it_unrecognized(tmp_path, monkeypatch):
    import os
    import time

    db = tmp_path / "shoko.db3"
    _create_desktop_db(db)
    completed = tmp_path / "completed"
    ugreen_anime = tmp_path / "ugreen_anime"
    ugreen_anime.mkdir()
    src_dir = completed / "Sample Show" / "Season 1"
    src_dir.mkdir(parents=True)
    src = src_dir / "Sample Show - S01E02.mkv"
    src.write_text("episode 2")
    old = time.time() - 3600
    os.utime(src, (old, old))
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        ugreen_anime_root=str(ugreen_anime),
        desktop_downloads_dir=str(completed),
        library_root=str(tmp_path / "nfs_anime"),
    )
    result = service.import_desktop_completed(dry_run=False)
    assert len(result["moved"]) == 1
    pending = store.list_media_autolinks(status="pending")
    assert len(pending) == 1
    assert pending[0]["episode_id"] == 402
    # Simulate Shoko having scanned the moved file but not linked it.
    con = sqlite3.connect(db)
    con.execute("INSERT INTO VideoLocal VALUES (950, 'newhash', 999, 0)")
    con.execute(
        "INSERT INTO VideoLocal_Place VALUES (951, 950, 'Sample Show (2025)/Season 01/Sample Show - S01E02.mkv')"
    )
    con.commit()
    con.close()
    calls = []

    class FakeResponse:
        status_code = 200
        text = "OK"

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("app.media.httpx.request", fake_request)
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    monkeypatch.setattr(service, "backup_shoko_db", lambda: tmp_path / "shoko.bak")
    service.poll_autolinks()
    linked = store.list_media_autolinks(status="linked")
    assert len(linked) == 1
    assert linked[0]["file_id"] == 950
    assert calls and calls[0][1].endswith("/File/950/Link")
    assert calls[0][2]["json"] == {"EpisodeIDs": [402]}


def test_vfs_health_reports_missing_empty_and_existing_series(tmp_path):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    con = sqlite3.connect(db)
    # Series 187 has episode 201 linked; add a second series 188 linked but no VFS dir.
    con.execute("INSERT INTO AniDB_Anime VALUES (188, 'Missing VFS Show', 2024, '2024-01-01')")
    con.execute("INSERT INTO AnimeSeries VALUES (188, 188, 1)")
    con.execute("INSERT INTO AniDB_Episode VALUES (111, 188, 1, '1')")
    con.execute("INSERT INTO AnimeEpisode VALUES (211, 188, 111, 0)")
    con.execute("INSERT INTO VideoLocal VALUES (1, 'h1', 10, 0)")
    con.execute("INSERT INTO VideoLocal_Place VALUES (1, 1, 'Sakamoto Days (2025)/S01E01.mkv')")
    con.execute("INSERT INTO CrossRef_File_Episode VALUES ('h1', 10, 101)")
    con.execute("INSERT INTO VideoLocal VALUES (2, 'h2', 20, 0)")
    con.execute("INSERT INTO VideoLocal_Place VALUES (2, 2, 'Missing VFS Show/S01E01.mkv')")
    con.execute("INSERT INTO CrossRef_File_Episode VALUES ('h2', 20, 111)")
    con.commit()
    con.close()

    library = tmp_path / "anime"
    vfs = library / "!ShokoRelayVFS"
    (vfs / "187").mkdir(parents=True)
    (vfs / "187" / "S01E01 [1].mkv").symlink_to(library / "real.mkv")

    store = Store(":memory:")
    service = MediaService(store, shoko_db=str(db), library_root=str(library))
    health = service.shoko_vfs_health()
    assert health["shoko_series_with_files"] == 2
    assert health["series_with_links"] == 1
    assert health["missing_count"] == 1
    assert health["missing"][0]["series_id"] == 188
    assert health["missing"][0]["title"] == "Missing VFS Show"
    assert health["empty_count"] == 0
    assert health["total_symlinks"] == 1


def test_trigger_vfs_rebuild_queues_clean_build_and_logs(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "anime"),
    )
    calls = []

    class FakeResponse:
        status_code = 200
        text = '{"Status":"queued"}'

        def json(self):
            return {"Status": "queued"}

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("app.media.httpx.get", fake_get)
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    result = service.trigger_vfs_rebuild(clean=True)
    assert result["ok"] is True
    assert calls[0][0] == "http://shoko:8111/api/plugin/ShokoRelay/vfs"
    assert calls[0][1]["params"] == {"run": "true", "queue": "true", "clean": "true"}
    assert calls[0][1]["headers"]["apikey"] == "tok"
    logs = store.list_media_logs()
    assert logs[0]["action"] == "vfs_rebuild"


def test_poll_qb_completion_imports_matching_episode_and_triggers_shoko_scan(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_desktop_db(db)
    staging = tmp_path / "staging"
    staging.mkdir()
    library = tmp_path / "library"
    library.mkdir()
    ugreen = tmp_path / "ugreen"
    ugreen.mkdir()
    torrent_file = staging / "Sample Show - S01E02.mkv"
    torrent_file.write_text("new episode")

    class FakeQBCompletions(FakeQB):
        def torrents_info(self):
            return [{
                "hash": "abc123",
                "name": "Sample Show - S01E02.mkv",
                "progress": 1.0,
                "state": "uploading",
            }]

        def torrent_files(self, info_hash):
            return [{"name": "Sample Show - S01E02.mkv"}]

    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(library),
        staging_dir=str(staging),
        ugreen_anime_root=str(ugreen),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    monkeypatch.setattr(service, "_qb", lambda: FakeQBCompletions())
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")

    service.poll_qb_completions()

    dest = library / "Sample Show (2025)" / "Season 01" / "Sample Show - S01E02.mkv"
    assert dest.is_file()
    assert torrent_file.is_file()  # original stays in qB staging for seeding
    event = store.get_media_qb_event("nas", "abc123")
    assert event["status"] == "imported"
    assert len(store.list_media_autolinks(status="pending")) == 1
    assert store.list_media_logs()[0]["action"] == "qb_import"

    calls = []

    class FakeResponse:
        status_code = 200
        text = "OK"

    def fake_get(url, **kwargs):
        calls.append((url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("app.media.httpx.get", fake_get)
    service.poll_shoko_scan()
    assert calls and calls[0][0] == "http://shoko:8111/api/v3/Action/ImportNewFiles"
    assert calls[0][1]["headers"]["apikey"] == "tok"
    assert any(log["action"] == "shoko_scan_triggered" for log in store.list_media_logs())
    service.poll_shoko_scan()
    assert len(calls) == 1


def test_poll_qb_completion_leaves_unmatched_torrent_in_staging(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    staging = tmp_path / "staging"
    staging.mkdir()
    library = tmp_path / "library"
    library.mkdir()
    torrent_file = staging / "Unknown Show - S01E01.mkv"
    torrent_file.write_text("unknown")

    class FakeQBUnmatched(FakeQB):
        def torrents_info(self):
            return [{
                "hash": "foo456",
                "name": "Unknown Show - S01E01.mkv",
                "progress": 1.0,
                "state": "stalledUP",
            }]

        def torrent_files(self, info_hash):
            return [{"name": "Unknown Show - S01E01.mkv"}]

    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        library_root=str(library),
        staging_dir=str(staging),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    monkeypatch.setattr(service, "_qb", lambda: FakeQBUnmatched())
    service.poll_qb_completions()
    assert torrent_file.is_file()
    event = store.get_media_qb_event("nas", "foo456")
    assert event["status"] == "unmatched"
    assert store.list_media_autolinks(status="pending") == []
    # No scan is requested for an unmatched torrent.
    assert service._scan_pending is False


def test_swap_release_previews_moves_and_queues_autolinks(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_desktop_db(db)
    library = tmp_path / "library"
    staging = tmp_path / "staging"
    staging.mkdir()
    old_dir = library / "Sample Show (2025)" / "Season 01"
    old_dir.mkdir(parents=True)
    old_file = old_dir / "Sample Show - S01E01.mkv"
    old_file.write_text("old episode one")
    new_pack = library / "New Sample Pack"
    new_pack.mkdir()
    (new_pack / "S01E01.mkv").write_text("new episode one")
    (new_pack / "S01E02.mkv").write_text("new episode two")

    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(library),
        staging_dir=str(staging),
        ugreen_anime_root=str(library),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    calls = []

    class FakeResponse:
        status_code = 200
        text = "OK"

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return FakeResponse()

    monkeypatch.setattr("app.media.httpx.request", fake_request)

    folders = service.release_folders()["folders"]
    assert any(f["folder"] == "New Sample Pack" and f["video_count"] == 2 for f in folders)

    preview = service.swap_release("New Sample Pack", 1, dry_run=True)
    assert preview["new_file_count"] == 2
    assert preview["mapped_count"] == 2
    assert preview["old_file_count"] == 1
    assert preview["unmatched"] == []

    result = service.swap_release("New Sample Pack", 1, dry_run=False)
    assert result["dry_run"] is False
    assert result["deleted_shoko_records"] == 1
    assert result["moved_old"] == 1
    assert len(result["moved_new"]) == 2
    assert calls and calls[0][0] == "DELETE" and "/File/900" in calls[0][1]
    assert (old_dir / "Sample Show - S01E01.mkv").read_text() == "new episode one"
    assert (old_dir / "Sample Show - S01E02.mkv").read_text() == "new episode two"
    holding_files = list((staging / result["holding"].split("/")[-1]).rglob("*"))
    assert any(p.name == "Sample Show - S01E01.mkv" and p.read_text() == "old episode one" for p in holding_files if p.is_file())
    assert not new_pack.exists()
    pending = store.list_media_autolinks(status="pending")
    assert len(pending) == 2
    assert service._scan_pending is True
    assert any(log["action"] == "release_swap" for log in store.list_media_logs())


def test_search_now_forces_qb_completion_processing_and_searches_missing_series(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_desktop_db(db)
    staging = tmp_path / "staging"
    staging.mkdir()
    library = tmp_path / "library"
    library.mkdir()
    ugreen = tmp_path / "ugreen"
    ugreen.mkdir()
    torrent_file = staging / "Sample Show - S01E02.mkv"
    torrent_file.write_text("new episode")

    class FakeQBCompletions(FakeQB):
        def torrents_info(self):
            return [{
                "hash": "abc123",
                "name": "Sample Show - S01E02.mkv",
                "progress": 1.0,
                "state": "uploading",
            }]

        def torrent_files(self, info_hash):
            return [{"name": "Sample Show - S01E02.mkv"}]

    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(library),
        staging_dir=str(staging),
        ugreen_anime_root=str(ugreen),
        desktop_downloads_dir=str(tmp_path / "completed"),
        nyaa_fetcher=lambda query: _rss([
            ("[Group] Sample Show - S01E01 1080p [Dual Audio]", "hash1", "25", "1.2 GiB"),
        ]),
    )
    monkeypatch.setattr(service, "_qb", lambda: FakeQBCompletions())
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    monkeypatch.setattr("time.sleep", lambda _s: None)

    result = service.search_now()
    assert result["ok"] is True
    assert result["completions"]["checked"] == 1
    assert result["completions"]["imported"] == 1
    assert result["search"]["searched"] >= 1
    assert result["search"]["added"] == 1
    assert any(log["action"] == "search_now" for log in store.list_media_logs())


def test_duplicates_summary_respects_threshold_and_bulk_action_backs_up_once(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "library"),
        staging_dir=str(tmp_path / "staging"),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    monkeypatch.setattr(
        service,
        "duplicates",
        lambda: {
            "duplicates": [
                {"file_id": 11, "size_bytes": 1000},
                {"file_id": 12, "size_bytes": 2000},
            ],
            "total": 2,
        },
    )
    summary = service.duplicates_summary()
    assert summary["count"] == 2
    assert summary["total_bytes"] == 3000
    assert summary["alert"] is False  # default threshold is 5

    store.update_media_settings({"duplicate_alert_threshold": 2})
    assert service.duplicates_summary()["alert"] is True

    calls: list[tuple[str, str]] = []
    backups: list[int] = []

    class FakeResponse:
        status_code = 200
        text = "OK"

    def fake_request(method, url, **kwargs):
        calls.append((method, url))
        return FakeResponse()

    monkeypatch.setattr("app.media.httpx.request", fake_request)
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    monkeypatch.setattr(service, "backup_shoko_db", lambda: (backups.append(1), "/tmp/shoko.bak")[1])

    result = service.duplicate_action_bulk([11, 12], "delete")
    assert result["ok"] is True
    assert result["done"] == [11, 12]
    assert len(backups) == 1
    assert calls == [
        ("DELETE", "http://shoko:8111/api/v3/File/11?removeFiles=true&removeFolder=false"),
        ("DELETE", "http://shoko:8111/api/v3/File/12?removeFiles=true&removeFolder=false"),
    ]


def test_anidb_ban_pauses_queue_and_resumes_when_ban_clears(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "library"),
        staging_dir=str(tmp_path / "staging"),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    calls: list[tuple[str, str, object]] = []
    state = {"http_banned": True}
    timers: list[bool] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        if path == "/AniDB/BanStatus":
            return {
                "HTTP": {"IsBanned": state["http_banned"], "BanDuration": "12:00:00"},
                "UDP": {"IsBanned": False},
            }
        if path.startswith("/Queue/Items?"):
            return {"Total": 0, "List": []}
        if path == "/Queue":
            return {"WaitingCount": 0, "BlockedCount": 0, "TotalCount": 0}
        return None

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    def fake_timer(active):
        timers.append(active)
        service._prefetch_timer_paused = not active

    monkeypatch.setattr(service, "_set_prefetch_timer", fake_timer)

    paused = service.poll_anidb_ban(force=True)
    assert paused["banned"] is True
    assert paused["paused"] is True
    assert ("POST", "/Queue/Holds", {
        "Pools": ["AniDB_HTTP", "AniDB_UDP"],
        "JobTypes": ["GetRemoteAniDBAnimeJob"],
    }) in calls
    assert timers == [False]

    state["http_banned"] = False
    resumed = service.poll_anidb_ban(force=True, clear_cooldown=0)
    assert resumed["banned"] is False
    assert resumed["paused"] is False
    assert resumed["prefetch_held"] is True
    assert ("DELETE", "/Queue/Holds", {
        "Pools": ["AniDB_HTTP", "AniDB_UDP"],
        "JobTypes": ["GetRemoteAniDBAnimeJob"],
    }) in calls
    assert any(log["action"] == "anidb_ban_paused" for log in store.list_media_logs())
    assert any(log["action"] == "anidb_ban_resumed" for log in store.list_media_logs())


def test_prefetch_similar_aborts_on_ban_and_runs_manual_script(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "library"),
        staging_dir=str(tmp_path / "staging"),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    monkeypatch.setattr(service, "poll_anidb_ban", lambda force=False: {"banned": True})
    assert service.prefetch_similar()["aborted"] == "anidb_ban"

    monkeypatch.setattr(service, "poll_anidb_ban", lambda force=False: {"banned": False})
    monkeypatch.setattr("app.media.Path.is_file", lambda self: True)
    cmds = []

    class FakeProc:
        returncode = 0
        stdout = "Queued 3/3 AniDB refresh job(s)\n"
        stderr = ""

    def fake_run(cmd, **kwargs):
        cmds.append(cmd)
        return FakeProc()

    monkeypatch.setattr("app.media.subprocess.run", fake_run)
    result = service.prefetch_similar()
    assert result["ok"] is True
    assert result["queued"] == 3
    assert "--apply" in cmds[0]
    assert "--db" in cmds[0] and str(tmp_path / "shoko.db3") in cmds[0]
    assert "--api" in cmds[0]
    assert any(log["action"] == "prefetch_similar" for log in store.list_media_logs())


def test_anidb_ban_requires_cooldown_before_resuming(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "library"),
        staging_dir=str(tmp_path / "staging"),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    calls: list[str] = []
    state = {"banned": True}

    def fake_request(method, path, body=None):
        calls.append(method + " " + path)
        if path == "/AniDB/BanStatus":
            return {
                "HTTP": {"IsBanned": state["banned"], "BanDuration": "12:00:00"},
                "UDP": {"IsBanned": False},
            }
        if path.startswith("/Queue/Items?"):
            return {"Total": 0, "List": []}
        if path == "/Queue":
            return {"WaitingCount": 0, "BlockedCount": 0, "TotalCount": 0}
        return None

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    monkeypatch.setattr(service, "_set_prefetch_timer", lambda active: None)
    assert service.poll_anidb_ban(force=True)["paused"] is True
    calls.clear()
    state["banned"] = False
    first = service.poll_anidb_ban(force=True, clear_cooldown=120)
    second = service.poll_anidb_ban(force=True, clear_cooldown=120)
    assert first["paused"] is True and first["clear_pending"] is True
    assert second["paused"] is True
    assert not any(c.startswith("DELETE") for c in calls)


def test_startup_clears_stale_anidb_holds_when_not_banned(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path / "library"),
        staging_dir=str(tmp_path / "staging"),
    )
    calls: list[tuple[str, str, object]] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        if path == "/AniDB/BanStatus":
            return {"HTTP": {"IsBanned": False}, "UDP": {"IsBanned": False}}
        if path == "/Queue":
            return {"WaitingCount": 0, "BlockedCount": 0, "TotalCount": 0}
        return None

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    result = service.poll_anidb_ban(force=True)
    assert result["banned"] is False
    assert result["paused"] is False
    assert ("DELETE", "/Queue/Holds", {
        "Pools": ["AniDB_HTTP", "AniDB_UDP"],
        "JobTypes": ["GetRemoteAniDBAnimeJob"],
    }) in calls
    assert any(log["action"] == "anidb_holds_cleared" for log in store.list_media_logs())
    calls.clear()
    service.poll_anidb_ban(force=True)
    assert not any(p == "/Queue/Holds" for _m, p, _b in calls)


def _auto_approve_service(tmp_path, store, monkeypatch, qb):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "staging"),
        ugreen_anime_root=str(tmp_path / "ugreen"),
        desktop_downloads_dir=str(tmp_path / "completed"),
    )
    missing = {"series": [{"series_id": 187, "title": "Sakamoto Days (2025)", "missing_regular": [1]}]}
    monkeypatch.setattr(service, "missing", lambda include_specials=False: missing)
    monkeypatch.setattr(service, "_qb", lambda: qb)
    monkeypatch.setattr(service, "_shoko_token", lambda: "tok")
    return service


def _add_candidate(store, *, hash_: str, title: str, episode_numbers: list[int] | None = None,
                   trusted: bool = True, seeders: int = 50, size_bytes: int = 1200 * 1024**2,
                   is_batch: bool = False, created_at: float | None = None):
    if episode_numbers is None:
        episode_numbers = [1]
    rec = store.add_media_review({
        "series_id": 187,
        "series_title": "Sakamoto Days (2025)",
        "episode_key": ",".join(str(e) for e in episode_numbers),
        "episode_numbers": episode_numbers,
        "result_title": title,
        "magnet": f"magnet:?xt=urn:btih:{hash_}",
        "torrent_url": f"https://nyaa.si/download/{hash_}.torrent",
        "info_hash": hash_,
        "size_bytes": size_bytes,
        "seeders": seeders,
        "trusted": trusted,
        "is_batch": is_batch,
        "raw": {"description": title},
    })
    if created_at is not None:
        with store._lock:
            store._conn.execute("UPDATE media_reviews SET created_at = ? WHERE id = ?", (created_at, rec["id"]))
            store._conn.commit()
    return rec


def test_auto_approve_dry_run_logs_without_sending_to_qb(tmp_path, monkeypatch):
    store = Store(":memory:")
    qb = FakeQB()
    service = _auto_approve_service(tmp_path, store, monkeypatch, qb)
    store.update_media_settings({
        "auto_approve": True, "auto_approve_dry_run": True,
        "auto_approve_trusted_only": True, "auto_approve_min_seeders": 5,
        "auto_approve_min_free_gb": 0,
    })
    rec = _add_candidate(store, hash_="aa1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]")
    result = service.poll_auto_approvals(force=True)
    assert result["dry_run"] is True
    assert result["would_approve"] == 1
    assert result["approved"] == 0
    assert qb.added == []
    assert store.get_media_review(rec["id"])["status"] == "pending_review"
    logs = store.list_media_logs()
    assert any(l["action"] == "auto_approve_would" and l["target"] == rec["id"] for l in logs)
    # Second poll does not repeat the dry-run log for the same candidate.
    service.poll_auto_approvals(force=True)
    assert sum(1 for l in store.list_media_logs() if l["action"] == "auto_approve_would") == 1


def test_auto_approve_rejects_low_confidence_candidates(tmp_path, monkeypatch):
    store = Store(":memory:")
    qb = FakeQB()
    service = _auto_approve_service(tmp_path, store, monkeypatch, qb)
    store.update_media_settings({
        "auto_approve": True, "auto_approve_dry_run": False,
        "auto_approve_trusted_only": True, "auto_approve_min_seeders": 5,
        "auto_approve_min_free_gb": 0,
        "auto_approve_min_size_mb": 150, "auto_approve_max_size_mb": 3000,
    })
    # untrusted
    _add_candidate(store, hash_="b1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]", trusted=False)
    # low seeders
    _add_candidate(store, hash_="b2", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]", seeders=2)
    # wrong quality (no dual audio)
    _add_candidate(store, hash_="b3", title="[Group] Sakamoto Days - S01E01 1080p [Subbed]")
    # wrong size
    _add_candidate(store, hash_="b4", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]", size_bytes=10 * 1024**2)
    # batch not allowed by default
    _add_candidate(store, hash_="b5", title="[Group] Sakamoto Days S01 1080p [Dual Audio] Batch", episode_numbers=[1], is_batch=True)
    result = service.poll_auto_approvals(force=True)
    assert result["eligible"] == 0
    assert result["approved"] == 0
    assert qb.added == []


def test_auto_approve_live_picks_best_respects_watermark_and_daily_cap(tmp_path, monkeypatch):
    store = Store(":memory:")
    qb = FakeQB()
    service = _auto_approve_service(tmp_path, store, monkeypatch, qb)
    # Pre-existing pending review before enabling must stay manual (watermark).
    old = _add_candidate(
        store, hash_="old1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]",
        created_at=1.0,
    )
    store.update_media_settings({
        "auto_approve": True, "auto_approve_dry_run": False,
        "auto_approve_trusted_only": True, "auto_approve_min_seeders": 5,
        "auto_approve_min_free_gb": 0,
        "auto_approve_max_per_run": 1, "auto_approve_daily_cap": 1,
    })
    weak = _add_candidate(store, hash_="w1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]", seeders=10)
    best = _add_candidate(
        store, hash_="b1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]",
        seeders=150, size_bytes=1250 * 1024**2,
    )
    result = service.poll_auto_approvals(force=True)
    assert result["approved"] == 1
    assert len(qb.added) == 1
    assert "b1" in qb.added[0][0]
    assert store.get_media_review(best["id"])["status"] == "downloading"
    assert store.get_media_review(weak["id"])["status"] == "pending_review"
    assert store.get_media_review(old["id"])["status"] == "pending_review"
    # Daily cap is now exhausted for the day.
    _add_candidate(store, hash_="n1", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]")
    result2 = service.poll_auto_approvals(force=True)
    assert result2.get("cap_reached") is True
    assert result2["approved"] == 0


def test_auto_approve_pauses_after_three_consecutive_failures(tmp_path, monkeypatch):
    store = Store(":memory:")
    qb = FakeQB()

    class FailingQB(FakeQB):
        def add_torrent(self, url, category, save_path):
            raise RuntimeError("qbit down")

    service = _auto_approve_service(tmp_path, store, monkeypatch, FailingQB())
    store.update_media_settings({
        "auto_approve": True, "auto_approve_dry_run": False,
        "auto_approve_trusted_only": True, "auto_approve_min_seeders": 5,
        "auto_approve_min_free_gb": 0,
        "auto_approve_max_per_run": 5,
    })
    for i in range(4):
        _add_candidate(
            store, hash_=f"f{i}", title="[Group] Sakamoto Days - S01E01 1080p [Dual Audio]",
            episode_numbers=[1],
        )
    result = service.poll_auto_approvals(force=True)
    assert result["approved"] == 0
    assert result["paused"] is True
    assert any(l["action"] == "auto_approve_paused" for l in store.list_media_logs())
    reset = service.reset_auto_approve()
    assert reset["paused"] is False
    assert reset["failures"] == 0


def test_library_changes_trigger_shoko_scan(tmp_path, monkeypatch):
    store = Store(":memory:")
    root = tmp_path / "library"
    (root / "Show (2025)" / "Season 01").mkdir(parents=True)
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(root),
        staging_dir=str(tmp_path / "staging"),
    )
    scanned: list[str] = []
    monkeypatch.setattr(
        service, "_shoko_token", lambda: "token"
    )
    monkeypatch.setattr(
        service,
        "_shoko_json_request",
        lambda method, path, body=None: {"HTTP": {"IsBanned": False}, "UDP": {"IsBanned": False}}
        if path == "/AniDB/BanStatus" else None,
    )

    class FakeResponse:
        def __init__(self, code: int):
            self.status_code = code
            self.text = ""

    monkeypatch.setattr(
        "app.media.httpx.get",
        lambda url, **kwargs: (scanned.append(url), FakeResponse(200))[1],
    )
    service.poll_library_changes()
    service.poll_shoko_scan()
    assert len(scanned) == 1
    assert scanned[0].endswith("/Action/ImportNewFiles")

    (root / "Show (2025)" / "Season 01" / "Show - S01E01.mkv").write_bytes(b"x")
    service.poll_library_changes()
    service.poll_shoko_scan()
    assert len(scanned) == 2
    (root / "One.Piece.EP1167.mkv").write_bytes(b"x")
    service.poll_library_changes()
    service.poll_shoko_scan()
    assert len(scanned) == 3
    assert any(log["action"] == "shoko_scan_triggered" for log in store.list_media_logs())


def test_extract_title_from_loose_filenames():
    assert extract_title_from_filename("One.Piece.EP1156.The.Long-sought.Elbaph.mkv") == "One Piece"
    assert extract_title_from_filename("One.Piece.S01E1163.I.Want.You.to.Praise.Me.mkv") == "One Piece"
    assert extract_title_from_filename("[Group] Sakamoto Days - S01E01 1080p.mkv") == "Sakamoto Days"


def test_unrecognized_auto_fix_links_loose_title_match_and_ignores_extras(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "staging"),
    )
    store.update_media_settings({
        "auto_fix_unrecognized": True, "auto_fix_dry_run": False,
        "auto_fix_keep_english_audio": True, "auto_fix_delete_duplicates": True,
        "auto_fix_ignore_extras": True,
    })
    monkeypatch.setattr(
        service,
        "_fetch_unrecognized_files",
        lambda: [
            {"ID": 900, "Locations": [{"RelativePath": "Sakamoto.Days.S01E02.1080p.mkv", "IsAccessible": True}]},
            {"ID": 901, "Locations": [{"RelativePath": "Sakamoto Days - NCOP.mkv", "IsAccessible": True}]},
        ],
    )
    calls: list[tuple[str, str, object]] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        return {"HTTP": {"IsBanned": False}, "UDP": {"IsBanned": False}} if path == "/AniDB/BanStatus" else {}

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    monkeypatch.setattr(service, "backup_shoko_db", lambda: tmp_path / "shoko.bak")
    monkeypatch.setattr(service, "duplicates", lambda: {"duplicates": [], "total": 0})
    result = service.poll_unrecognized_fixes(force=True)
    assert result["linked"] == 1
    assert result["ignored"] == 1
    assert ("POST", "/File/900/Link", {"EpisodeIDs": [202]}) in calls
    assert ("PUT", "/File/901/Ignore?value=true", None) in calls
    logs = [l["action"] for l in store.list_media_logs()]
    assert "auto_fix_linked" in logs and "auto_fix_extra_ignored" in logs


def test_unrecognized_auto_fix_duplicates_prefers_english_then_quality(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "staging"),
    )
    store.update_media_settings({
        "auto_fix_unrecognized": True, "auto_fix_dry_run": False,
        "auto_fix_keep_english_audio": True, "auto_fix_delete_duplicates": True,
        "auto_fix_ignore_extras": True,
    })
    monkeypatch.setattr(service, "_fetch_unrecognized_files", lambda: [])
    loser_a = tmp_path / "Show Old" / "Season 01" / "ep1.mkv"
    loser_b = tmp_path / "Show Jp" / "Season 01" / "ep1.mkv"
    for p in (loser_a, loser_b):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    monkeypatch.setattr(
        service,
        "duplicates",
        lambda: {
            "duplicates": [{
                "file_id": 33,
                "path": "Show Jp/Season 01/ep1.mkv",
                "series_id": 187,
                "series_title": "Sakamoto Days (2025)",
                "episode_number": 1,
                "existing_files": [
                    {"file_id": 11, "path": "Show Best/Season 01/ep1.mkv", "series_id": 187},
                    {"file_id": 22, "path": "Show Old/Season 01/ep1.mkv", "series_id": 187},
                ],
            }],
            "total": 1,
        },
    )
    details = {
        11: {"ID": 11, "Size": 1_400_000_000, "Resolution": "1080p", "Duration": "00:24:00", "AudioLanguages": ["English", "Japanese"]},
        22: {"ID": 22, "Size": 1_000_000_000, "Resolution": "1080p", "Duration": "00:24:00", "AudioLanguages": ["English", "Japanese"]},
        33: {"ID": 33, "Size": 1_500_000_000, "Resolution": "1080p", "Duration": "00:24:00", "AudioLanguages": ["Japanese"]},
    }
    calls: list[tuple[str, str, object]] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET" and path.startswith("/File/"):
            return details.get(int(path.split("/")[-1]), {})
        return {}

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    monkeypatch.setattr(service, "backup_shoko_db", lambda: tmp_path / "shoko.bak")
    result = service.poll_unrecognized_fixes(force=True)
    assert result["duplicates_removed"] == 2
    assert ("DELETE", "/File/33", None) in calls  # no English audio despite larger size
    assert ("DELETE", "/File/22", None) in calls  # English but lower bitrate than 11
    assert not any(p == "/File/11" and m == "DELETE" for m, p, _b in calls)
    assert not loser_a.exists() and not loser_b.exists()
    logs = [l["action"] for l in store.list_media_logs()]
    assert "auto_fix_duplicate_removed" in logs


def test_unrecognized_auto_fix_links_winner_before_deleting_linked_loser(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO VideoLocal(VideoLocalID, Hash, FileSize, IsIgnored) VALUES (11, 'h11', 100, 0)")
    con.execute("INSERT INTO VideoLocal_Place(ID, VideoID, RelativePath) VALUES (11, 11, 'Old/Season 01/S01E02.mkv')")
    con.execute("INSERT INTO CrossRef_File_Episode(Hash, FileSize, EpisodeID) VALUES ('h11', 100, 102)")
    con.commit()
    con.close()
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "staging"),
    )
    store.update_media_settings({
        "auto_fix_unrecognized": True, "auto_fix_dry_run": False,
        "auto_fix_keep_english_audio": True, "auto_fix_delete_duplicates": True,
        "auto_fix_ignore_extras": True,
    })
    monkeypatch.setattr(service, "_fetch_unrecognized_files", lambda: [])
    old_file = tmp_path / "Old" / "Season 01" / "S01E02.mkv"
    old_file.parent.mkdir(parents=True)
    old_file.write_bytes(b"old")
    monkeypatch.setattr(
        service,
        "duplicates",
        lambda: {
            "duplicates": [{
                "file_id": 33,
                "path": "Winner/Season 01/S01E02.mkv",
                "series_id": 187,
                "series_title": "Sakamoto Days (2025)",
                "episode_number": 2,
                "existing_files": [{"file_id": 11, "path": "Old/Season 01/S01E02.mkv", "series_id": 187}],
            }],
            "total": 1,
        },
    )
    details = {
        11: {"ID": 11, "Size": 1_000_000_000, "Resolution": "1080p", "Duration": "00:24:00", "AudioLanguages": ["English"]},
        33: {"ID": 33, "Size": 1_400_000_000, "Resolution": "1080p", "Duration": "00:24:00", "AudioLanguages": ["English"]},
    }
    calls: list[tuple[str, str, object]] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        if method == "GET" and path.startswith("/File/"):
            return details.get(int(path.split("/")[-1]), {})
        return {}

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    monkeypatch.setattr(service, "backup_shoko_db", lambda: tmp_path / "shoko.bak")
    result = service.poll_unrecognized_fixes(force=True)
    link_idx = calls.index(("POST", "/File/33/Link", {"EpisodeIDs": [202]}))
    delete_idx = calls.index(("DELETE", "/File/11", None))
    assert link_idx < delete_idx
    assert result["linked"] == 1 and result["duplicates_removed"] == 1
    assert not old_file.exists()

    # When linking the winner fails, the linked loser must not be deleted.
    service._last_auto_fix_poll = 0.0
    old_file.parent.mkdir(parents=True, exist_ok=True)
    old_file.write_bytes(b"old")
    con = sqlite3.connect(db)
    con.execute("DELETE FROM CrossRef_File_Episode")
    con.execute("INSERT INTO CrossRef_File_Episode(Hash, FileSize, EpisodeID) VALUES ('h11', 100, 102)")
    con.commit()
    con.close()

    def failing_request(method, path, body=None):
        if method == "GET" and path.startswith("/File/"):
            return details.get(int(path.split("/")[-1]), {})
        if method == "POST" and path == "/File/33/Link":
            raise RuntimeError("link failed")
        return {}

    monkeypatch.setattr(service, "_shoko_json_request", failing_request)
    result2 = service.poll_unrecognized_fixes(force=True)
    assert result2["duplicates_removed"] == 0
    assert old_file.exists()


def test_cleanup_stale_crossrefs_removes_only_orphans(tmp_path):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    con = sqlite3.connect(db)
    con.execute("INSERT INTO VideoLocal(VideoLocalID, Hash, FileSize, IsIgnored) VALUES (1, 'good', 10, 0)")
    con.execute("INSERT INTO CrossRef_File_Episode(Hash, FileSize, EpisodeID) VALUES ('good', 10, 101)")
    con.execute("INSERT INTO CrossRef_File_Episode(Hash, FileSize, EpisodeID) VALUES ('stale', 20, 102)")
    con.commit()
    con.close()
    store = Store(":memory:")
    service = MediaService(
        store, shoko_db=str(db), shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path), staging_dir=str(tmp_path / "staging"),
    )
    assert service._cleanup_stale_crossrefs() == 1
    con = sqlite3.connect(db)
    rows = con.execute("SELECT Hash FROM CrossRef_File_Episode").fetchall()
    con.close()
    assert rows == [("good",)]
    assert any(l["action"] == "stale_crossref_cleaned" for l in store.list_media_logs())


def test_unrecognized_auto_fix_dry_run_changes_nothing(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(db),
        shoko_api_url="http://shoko:8111/api/v3",
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "staging"),
    )
    store.update_media_settings({
        "auto_fix_unrecognized": True, "auto_fix_dry_run": True,
    })
    monkeypatch.setattr(
        service,
        "_fetch_unrecognized_files",
        lambda: [{"ID": 900, "Locations": [{"RelativePath": "Sakamoto.Days.S01E02.1080p.mkv", "IsAccessible": True}]}],
    )
    calls: list[tuple[str, str, object]] = []
    monkeypatch.setattr(service, "_shoko_json_request", lambda m, p, b=None: calls.append((m, p, b)) or {})
    monkeypatch.setattr(service, "duplicates", lambda: {"duplicates": [], "total": 0})
    result = service.poll_unrecognized_fixes(force=True)
    assert result["linked"] == 1
    assert not any(m == "POST" for m, _p, _b in calls)
    logs = [l["action"] for l in store.list_media_logs()]
    assert "auto_fix_would_link" in logs


def test_unrecognized_files_reports_staging_library_and_missing(tmp_path, monkeypatch):
    db = tmp_path / "shoko.db3"
    _create_shoko_db(db)
    library = tmp_path / "anime"
    (library / "_staging" / "batch").mkdir(parents=True)
    (library / "_staging" / "batch" / "a.mkv").write_text("x")
    store = Store(":memory:")
    service = MediaService(store, shoko_db=str(db), library_root=str(library))

    monkeypatch.setattr(
        service,
        "_fetch_unrecognized_files",
        lambda: [
            {"ID": 1, "Size": 10, "IsIgnored": False, "Locations": [{"RelativePath": "/_staging/batch/a.mkv"}]},
            {"ID": 2, "Size": 20, "IsIgnored": False, "Locations": [{"RelativePath": "/gone/g.mkv"}]},
        ],
    )
    result = service.unrecognized_files()
    assert result["total"] == 2
    assert result["total_bytes"] == 30
    first, second = result["items"]
    assert first["is_staging"] is True and first["exists"] is True
    assert second["is_staging"] is False and second["exists"] is False


def test_fix_everything_previews_then_purges_ignores_and_reports(tmp_path, monkeypatch):
    store = Store(":memory:")
    service = MediaService(
        store,
        shoko_db=str(tmp_path / "shoko.db3"),
        library_root=str(tmp_path),
        staging_dir=str(tmp_path / "_staging"),
    )
    items = [
        {"id": 1, "path": "Missing/Season 01/E01.mkv", "folder": "Missing", "is_staging": False, "exists": False, "ignored": False, "size": 10},
        {"id": 2, "path": "_staging/downloads/E01.mkv", "folder": "_staging", "is_staging": True, "exists": True, "ignored": False, "size": 20},
        {"id": 3, "path": "Library/Season 01/E01.mkv", "folder": "Library", "is_staging": False, "exists": True, "ignored": False, "size": 30},
    ]
    monkeypatch.setattr(service, "unrecognized_files", lambda: {"total": 3, "total_bytes": 60, "items": items})
    calls: list[tuple[str, str, object]] = []

    def fake_request(method, path, body=None):
        calls.append((method, path, body))
        return {}

    monkeypatch.setattr(service, "_shoko_json_request", fake_request)
    monkeypatch.setattr(service, "backup_shoko_db", lambda: tmp_path / "shoko.bak")
    poll_calls: list[dict] = []

    def fake_poll(force=False, *, dry_run_override=None, force_enabled=False):
        poll_calls.append({"force": force, "dry_run_override": dry_run_override, "force_enabled": force_enabled})
        return {"linked": 1, "ignored": 0, "duplicates_removed": 2, "duplicates_flagged": 0}

    monkeypatch.setattr(service, "poll_unrecognized_fixes", fake_poll)

    preview = service.fix_everything(dry_run=True)
    assert preview["dry_run"] is True
    assert preview["summary"]["purged_missing"] == 1
    assert preview["summary"]["ignored_staging"] == 1
    assert preview["summary"]["linked"] == 1
    assert preview["summary"]["duplicates_removed"] == 2
    assert calls == []  # preview makes no Shoko API writes
    assert any(n["action"] == "would_ignore_staging" for n in preview["notes"])

    applied = service.fix_everything(dry_run=False)
    assert applied["dry_run"] is False
    assert applied["summary"]["purged_missing"] == 1
    assert applied["summary"]["ignored_staging"] == 1
    assert ("DELETE", "/File/1?removeFiles=false&removeFolder=false", None) in calls
    assert ("PUT", "/File/2/Ignore?value=true", None) in calls
    assert applied["report"]["issue_count"] == 0
    assert store.get_auto_fix_state()["last_report"]["summary"]["purged_missing"] == 1
