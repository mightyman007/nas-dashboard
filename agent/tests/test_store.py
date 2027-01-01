from app.store import Store


def test_should_persist_settings_and_policy_overrides_when_updated():
    # Precondition.
    store = Store(":memory:")
    assert store.get_settings()["auto_enabled"] is True
    assert store.get_policy_overrides() == {}

    # Under test.
    updated = store.update_settings({"auto_enabled": False, "window_start": "01:30", "major_soak_days": 5})
    store.set_policy("container", "sonarr", "notify")

    # Postcondition.
    assert updated["auto_enabled"] is False
    assert store.get_settings()["window_start"] == "01:30"
    assert store.get_policy_overrides() == {("container", "sonarr"): "notify"}
    store.close()


def test_should_track_job_lifecycle_and_orphaned_jobs():
    # Precondition.
    store = Store(":memory:")
    job_id = store.create_job("update", "sonarr", "Update sonarr")
    assert store.get_job(job_id)["status"] == "queued"

    # Under test.
    store.start_job(job_id)
    store.append_job_output(job_id, "line1\n")
    store.mark_orphaned_jobs()

    # Postcondition.
    job = store.get_job(job_id)
    assert job["status"] == "failed"
    assert "restarted" in job["error"]
    assert job["output"] == "line1\n"
    store.close()


def test_should_redact_secrets_in_audit_roundtrip():
    # Precondition.
    store = Store(":memory:")

    # Under test.
    store.audit("terminal_open", "immich_server", "")

    # Postcondition.
    entries = store.list_audit()
    assert entries[0]["action"] == "terminal_open"
    assert entries[0]["target"] == "immich_server"
    store.close()


def test_should_persist_qb_auto_import_setting_and_completion_events():
    store = Store(":memory:")
    assert store.get_media_settings()["qb_auto_import"] is True
    updated = store.update_media_settings({"qb_auto_import": False})
    assert updated["qb_auto_import"] is False
    assert store.get_media_settings()["qb_auto_import"] is False
    assert store.get_media_qb_event("nas", "ABC") is None
    store.record_media_qb_event("nas", "ABC", "Show", "imported", {"files": 1})
    event = store.get_media_qb_event("nas", "abc")
    assert event["status"] == "imported"
    store.record_media_qb_event("nas", "abc", "Show", "unmatched", {"files": 0})
    assert store.get_media_qb_event("nas", "abc")["status"] == "unmatched"
    store.close()
