"""Incident ids restart at INC-1 every run, so the archive holds one INC-4 per
run, each under a dated key. Recording an outcome for "INC-4" matched all of
them (id LIKE 'INC-4@%'), so today's "worked" was written over yesterday's
unrelated INC-4 - and "did the fix hold?" compared against the wrong one."""

from atandra.l3_storage.store import ProjectStore


def store_with_two_runs(tmp_path):
    store = ProjectStore("svc", root=tmp_path)
    store.archive_incident({"id": "INC-4@2026-12-29T10:00", "opened_at": "2026-12-29T10:00",
                            "archived_at": "2026-12-29 10:05", "outcome": "did_not_work",
                            "outcome_note": "yesterday"})
    store.archive_incident({"id": "INC-4@2026-12-30T09:00", "opened_at": "2026-12-30T09:00",
                            "archived_at": "2026-12-30 09:05"})
    return store


def outcomes(store):
    return {row["id"]: (row["outcome"], row["outcome_note"]) for row in store.archived_incidents()}


def test_a_bare_id_records_the_outcome_on_the_latest_incident_only(tmp_path):
    store = store_with_two_runs(tmp_path)
    store.set_incident_outcome("INC-4", "worked", "today")
    assert outcomes(store) == {
        "INC-4@2026-12-30T09:00": ("worked", "today"),
        "INC-4@2026-12-29T10:00": ("did_not_work", "yesterday"),
    }


def test_a_dated_key_records_the_outcome_on_exactly_that_incident(tmp_path):
    store = store_with_two_runs(tmp_path)
    store.set_incident_outcome("INC-4@2026-12-29T10:00", "worked", "late confirmation")
    assert outcomes(store)["INC-4@2026-12-29T10:00"] == ("worked", "late confirmation")
    assert outcomes(store)["INC-4@2026-12-30T09:00"] == ("", "")


def test_the_fix_snapshot_belongs_to_one_incident(tmp_path):
    store = store_with_two_runs(tmp_path)
    store.set_fix_snapshot("INC-4", '{"p50": 120}')
    assert store.fix_snapshot("INC-4") == '{"p50": 120}'
    assert store.fix_snapshot("INC-4@2026-12-29T10:00") == ""


def test_similar_ids_and_pattern_characters_do_not_match(tmp_path):
    store = ProjectStore("svc", root=tmp_path)
    for key in ("INC-40@2026-12-30T09:00", "INC_4@2026-12-30T09:00"):
        store.archive_incident({"id": key, "archived_at": "2026-12-30 09:05"})
    store.set_incident_outcome("INC-4", "worked", "")
    store.set_incident_outcome("INC%", "worked", "")
    assert all(outcome == ("", "") for outcome in outcomes(store).values())
