import io
import json
import zipfile

import mido
from conftest import handoff, ok, open_project, sample_reply

from music_agent.fretting import arrange, candidates, find_issues
from music_agent.models import Note, TabSettings


def note(start, midi, end=None, **kw):
    return Note(start_ms=start, end_ms=end or start + 300, midi=midi, **kw)


def ops(client, pid, *items):
    return client.post(f"/api/projects/{pid}/notes", json={"ops": list(items)})


def test_candidates_follow_formula():
    s = TabSettings()
    assert (1, 0) in candidates(64, s) and (2, 5) in candidates(64, s)
    s = TabSettings(capo=2)
    for string, fret in candidates(64, s):
        assert s.tuning[6 - string] + 2 + fret == 64 and fret + 2 <= s.max_fret
    assert candidates(39, TabSettings()) == []


def test_chord_is_playable_and_uses_distinct_strings():
    s = TabSettings()
    notes = [note(0, m) for m in (40, 47, 52, 56, 59, 64)]  # E 大三和弦
    r = arrange(notes, s)
    got = sorted(r.assigned[n.id] for n in notes)
    assert got == [(1, 0), (2, 0), (3, 1), (4, 2), (5, 2), (6, 0)]


def test_unplayable_notes_are_flagged_not_deleted():
    notes = [note(0, 41), note(5, 42)]  # 都只能在第 6 弦
    r = arrange(notes, TabSettings())
    assert len(r.assigned) == 1 and len(r.unsolved) == 1
    low = note(0, 30)
    assert "彈不出" in arrange([low], TabSettings()).unsolved[low.id]


def test_open_string_then_capo_conflict_keeps_locked_value(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    ok(client.post(f"/api/projects/{pid}/requests/{rid}/apply",
                   json={"text": json.dumps(sample_reply(rid)), "accept": [0]}))
    p = ok(ops(client, pid, {"op": "update", "id": "n01", "changes": {"string": 1, "fret": 0}}))
    assert (p["notes"][0]["string"], p["notes"][0]["fret"], p["notes"][0]["midi"]) == (1, 0, 64)
    ok(ops(client, pid, {"op": "lock", "id": "n01", "locked": True}))
    p = ok(client.patch(f"/api/projects/{pid}", json={"settings": {"capo": 2}}))
    assert (p["notes"][0]["string"], p["notes"][0]["fret"], p["notes"][0]["midi"]) == (1, 0, 64)
    assert [i["kind"] for i in p["issues"]] == ["conflict"] and "原值保留" in p["issues"][0]["message"]


def test_analyze_cache_and_capo_do_not_rerun_inference(client, wav20, stub):
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    assert stub.calls == 1 and p["metrics"]["transcribe_runs"] == 1 and len(p["notes"]) > 30
    p = ok(client.patch(f"/api/projects/{pid}", json={"settings": {"capo": 3}}))
    s = TabSettings(**p["settings"])
    assert all(s.open_midi(n["string"]) + n["fret"] == n["midi"] for n in p["notes"] if n["string"])
    ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    assert stub.calls == 1


def test_local_rerun_keeps_other_parts_locked_and_edited(client, wav20):
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    inside = [n for n in p["notes"] if 5000 <= n["start_ms"] < 8000]
    locked, edited = inside[0]["id"], inside[2]["id"]
    ok(ops(client, pid, {"op": "lock", "id": locked, "locked": True},
           {"op": "update", "id": edited, "changes": {"end_ms": inside[2]["start_ms"] + 111}}))
    p = ok(client.patch(f"/api/projects/{pid}", json={"selection": {"start_ms": 5000, "end_ms": 8000}}))
    outside = [n for n in p["notes"] if not 5000 <= n["start_ms"] < 8000]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    assert [n for n in p["notes"] if not 5000 <= n["start_ms"] < 8000] == outside
    ids = {n["id"] for n in p["notes"]}
    assert locked in ids and edited in ids
    assert len(p["notes"]) == len({(n["start_ms"], n["midi"]) for n in p["notes"]})
    p = ok(client.post(f"/api/projects/{pid}/steps/fingering/run"))
    assert [n for n in p["notes"] if not 5000 <= n["start_ms"] < 8000] == outside


def test_locked_range_and_undo(client, wav20):
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    notes = p["notes"]
    ok(client.post(f"/api/projects/{pid}/locks", json={"start_ms": 0, "end_ms": 3000, "locked": True}))
    assert ops(client, pid, {"op": "delete", "id": notes[0]["id"]}).status_code == 409
    later = next(n for n in notes if n["start_ms"] > 4000)
    p = ok(ops(client, pid, {"op": "delete", "id": later["id"]}))
    assert len(p["notes"]) == len(notes) - 1
    p = ok(client.post(f"/api/projects/{pid}/undo"))
    assert p["notes"] == notes and p["undone"] == "刪除音符"
    assert all(s["status"] != "running" for s in p["steps"].values())


def test_batch_edit_is_atomic(client, wav20):
    pid = open_project(client, wav20)["id"]
    good = {"op": "add", "note": {"start_ms": 0, "end_ms": 100, "midi": 64}}
    bad = {"op": "add", "note": {"start_ms": 0, "end_ms": 100, "midi": 64, "string": 1, "fret": 3}}
    assert ops(client, pid, good, bad).status_code == 409
    assert client.store.load(pid).notes == []


def test_no_transcriber_offers_alternatives(client, wav20, stub):
    stub.ok = False
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/advance"))
    st = p["steps"]["analyze"]
    assert st["status"] == "waiting_input" and "external" in st["options"] and p["notes"] == []
    ok(ops(client, pid, {"op": "add", "note": {"start_ms": 100, "end_ms": 500, "midi": 64}}))
    p = ok(client.post(f"/api/projects/{pid}/advance"))
    assert p["steps"]["fingering"]["status"] == "done" and p["notes"][0]["string"]


def test_advance_pauses_without_stop_on_doubt(client, wav20):
    pid = open_project(client, wav20)["id"]
    ok(client.patch(f"/api/projects/{pid}", json={"stop_on_doubt": False}))
    p = ok(client.post(f"/api/projects/{pid}/advance"))
    assert p["steps"]["analyze"]["status"] == "needs_review"
    p = ok(client.post(f"/api/projects/{pid}/advance"))
    assert p["steps"]["analyze"]["status"] == "done" and p["steps"]["fingering"]["status"] == "needs_review"


def test_exports(client, wav20):
    p = open_project(client, wav20)
    pid = p["id"]
    ok(client.patch(f"/api/projects/{pid}", json={"name": "</script><b>測試", "selection": {"start_ms": 2000, "end_ms": 6000}}))
    ok(ops(client, pid, {"op": "add", "note": {"start_ms": 2500, "end_ms": 3000, "midi": 64, "string": 1, "fret": 0}},
           {"op": "add", "note": {"start_ms": 3500, "end_ms": 4000, "midi": 60, "review": True}}))

    def get(**body):
        r = ok(client.post(f"/api/projects/{pid}/export", json=body))
        return r["export"]["filename"], client.get(f"/api/projects/{pid}/exports/{r['export']['filename']}").content

    name1, raw = get(format="midi")
    mid = mido.MidiFile(file=io.BytesIO(raw))
    t, on = 0.0, []
    for m in mid:
        t += m.time
        if m.type == "note_on":
            on.append((round(t * 1000), m.note))
    assert on == [(2500, 64), (3500, 60)]
    name2, raw = get(format="midi", include_unconfirmed=False, from_selection_start=True)
    assert name1 != name2 and sum(m.type == "note_on" for m in mido.MidiFile(file=io.BytesIO(raw))) == 1

    _, raw = get(format="html")
    z = zipfile.ZipFile(io.BytesIO(raw))
    page = next(z.read(n).decode() for n in z.namelist() if n.endswith("index.html"))
    assert "<b>測試" not in page and "http://" not in page.replace("http://www.w3.org", "") and "https://" not in page
    assert any(n.endswith("media/clip.wav") for n in z.namelist())

    _, raw = get(format="json")
    assert str(wav20.parent) not in raw.decode()
    q = ok(client.post("/api/projects/import-json", files={"file": ("p.json", raw)}))
    assert q["id"] != pid and q["source"]["missing"] and len(q["notes"]) == 2
    q = ok(client.post(f"/api/projects/{q['id']}/relink", json={"path": str(wav20)}))
    assert not q["source"]["missing"]


def test_issue_for_same_string_twice():
    s = TabSettings()
    a, b = note(0, 64, string=1, fret=0), note(10, 65, string=1, fret=1)
    assert any("同時有兩個音" in i["message"] for i in find_issues([a, b], s))


def test_narrowing_selection_does_not_bring_back_deleted_notes(client, wav20, stub):
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    gone = next(n for n in p["notes"] if n["start_ms"] >= 12000)
    ok(ops(client, pid, {"op": "delete", "id": gone["id"]}))
    p = ok(client.patch(f"/api/projects/{pid}", json={"selection": {"start_ms": 12000, "end_ms": 14000}}))
    assert p["steps"]["analyze"]["status"] == "done"
    p = ok(client.post(f"/api/projects/{pid}/advance"))
    assert not any(n["start_ms"] == gone["start_ms"] for n in p["notes"])


def test_open_chords_stay_in_low_position():
    chords = [[48, 55, 60, 64], [43, 50, 59, 62, 67], [45, 52, 60, 64], [41, 53, 57, 60, 65]]
    notes = [note(i * 600, m, i * 600 + 550) for i, c in enumerate(chords) for m in c]
    r = arrange(notes, TabSettings())
    assert not r.unsolved and max(f for _, f in r.assigned.values()) <= 5


def test_doubtful_overtone_does_not_move_the_hand(client, wav20, stub):
    from music_agent.transcribe import RawNote

    stub.notes = [RawNote(0, 900, 48, 0.8), RawNote(0, 900, 60, 0.9), RawNote(0, 900, 64, 0.8), RawNote(5, 400, 76, 0.4)]
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/steps/analyze/run"))
    got = {n["midi"]: (n["string"], n["fret"], n["review"]) for n in p["notes"]}
    assert (got[48], got[60], got[64]) == ((5, 3, False), (2, 1, False), (1, 0, False))
    assert got[76][2]


def test_audio_only_handoff_still_attaches_something(client, wav20):
    pid = open_project(client, wav20)["id"]
    assert ok(client.post(f"/api/projects/{pid}/requests/preview", json={"step": "fingering"}))["media"] == ["clip"]
