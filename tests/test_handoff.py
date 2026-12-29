import io
import json
import zipfile

import soundfile as sf
from conftest import handoff, ok, open_project, sample_reply


def apply(client, pid, rid, reply, accept=(0,), **kw):
    text = reply if isinstance(reply, str) else json.dumps(reply)
    return client.post(f"/api/projects/{pid}/requests/{rid}/apply", json={"text": text, "accept": list(accept), **kw})


def test_offset_added_once_and_survives_reopen(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    p = ok(apply(client, pid, rid, sample_reply(rid)))
    assert [(n["start_ms"], n["end_ms"]) for n in p["notes"]] == [(12100, 12600)]
    again = client.store.load(pid)  # 從磁碟重開
    assert (again.notes[0].start_ms, again.notes[0].end_ms) == (12100, 12600)
    # 重開後再貼一次同一份回覆，不新增也不再位移
    p = ok(apply(client, pid, rid, sample_reply(rid), confirm_stale=True))
    assert [(n["start_ms"], n["end_ms"]) for n in p["notes"]] == [(12100, 12600)]
    assert p["metrics"]["api_calls"] == 0


def test_draft_survives_restart(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    ok(client.post(f"/api/projects/{pid}/requests/{rid}/evaluate", json={"text": "{ 寫到一半"}))
    req = client.store.load(pid).requests[0]
    assert (req.status, req.draft_text) == ("draft", "{ 寫到一半")


def test_bad_replies_change_nothing(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    before = client.store.load(pid).notes
    wrong_id = sample_reply("req_0000000000")
    cases = [
        ('{"schema_version": 1,', "JSON 格式錯誤"),
        ("我覺得這裡是第 5 格", "純文字"),
        (wrong_id, "未通過驗證"),
        (sample_reply(rid, end_ms=100), "錯誤或衝突"),
        (sample_reply(rid, midi=200), "錯誤或衝突"),
        (sample_reply(rid, fret=4), "錯誤或衝突"),
        (sample_reply(rid, end_ms=2001), "錯誤或衝突"),
        (json.dumps(sample_reply(rid)).replace("0.72", "NaN"), "未通過驗證"),
    ]
    for reply, _ in cases:
        r = apply(client, pid, rid, reply)
        assert r.status_code == 409, reply
        assert client.store.load(pid).notes == before
    dup = sample_reply(rid)
    dup["notes"] *= 2
    assert apply(client, pid, rid, dup).status_code == 409


def test_fenced_json_and_field_errors(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    url = f"/api/projects/{pid}/requests/{rid}/evaluate"
    ev = ok(client.post(url, json={"text": f"```json\n{json.dumps(sample_reply(rid))}\n```"}))
    assert ev["items"][0]["status"] == "ok"
    ev = ok(client.post(url, json={"text": json.dumps(sample_reply(rid, string=9))}))
    assert ev["items"][0]["problems"][0]["path"] == "notes.0.string"
    assert ok(client.post(url, json={"text": "左手大約第五格"}))["kind"] == "text"


def test_stale_project_needs_confirmation(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    ok(client.patch(f"/api/projects/{pid}", json={"settings": {"max_fret": 19}}))
    r = apply(client, pid, rid, sample_reply(rid))
    assert r.status_code == 409 and "重新比對" in r.json()["error"]
    assert client.store.load(pid).notes == []
    ok(apply(client, pid, rid, sample_reply(rid), confirm_stale=True))


def test_missing_pitch_goes_to_pending_and_omission_is_not_delete(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    ok(apply(client, pid, rid, sample_reply(rid)))
    rid2 = handoff(client, pid)
    reply = sample_reply(rid2, id="n02", midi=None, string=None, fret=None)
    p = ok(apply(client, pid, rid2, reply))
    assert {n["id"] for n in p["notes"]} == {"n01", "n02"}
    assert any(i["note_id"] == "n02" and i["kind"] == "missing_pitch" for i in p["issues"])


def test_same_external_id_in_other_clip_does_not_overwrite(client, wav20):
    pid = open_project(client, wav20)["id"]
    r1 = handoff(client, pid, start=2000, end=4000)
    ok(apply(client, pid, r1, sample_reply(r1)))
    r2 = handoff(client, pid, start=12000, end=14000)
    p = ok(apply(client, pid, r2, sample_reply(r2)))
    assert sorted(n["start_ms"] for n in p["notes"]) == [2100, 12100]


def test_sustain_crossing_clip_edge_keeps_times(client, wav20):
    pid = open_project(client, wav20)["id"]
    p = ok(client.post(f"/api/projects/{pid}/notes", json={"ops": [
        {"op": "add", "note": {"start_ms": 11500, "end_ms": 12800, "midi": 64, "string": 1, "fret": 0}}]}))
    nid = p["notes"][0]["id"]
    rid = handoff(client, pid)
    p = ok(apply(client, pid, rid, sample_reply(rid, id=nid, start_ms=0, end_ms=800)))
    n = p["notes"][0]
    assert (n["start_ms"], n["end_ms"], n["string"], n["fret"], n["review"]) == (11500, 12800, 2, 5, True)


def test_locked_note_blocks_external_change(client, wav20):
    pid = open_project(client, wav20)["id"]
    rid = handoff(client, pid)
    ok(apply(client, pid, rid, sample_reply(rid)))
    ok(client.post(f"/api/projects/{pid}/notes", json={"ops": [{"op": "lock", "id": "n01", "locked": True}]}))
    rid2 = handoff(client, pid)
    assert apply(client, pid, rid2, sample_reply(rid2, string=1, fret=0)).status_code == 409


def test_prompt_expansion_and_export_scope(client, wav20):
    pid = open_project(client, wav20)["id"]
    tpl = "{{context}} {{ schema }} {{secret}} {{request_id}}"
    ok(client.patch(f"/api/projects/{pid}", json={"request_text": "注意 {{schema}}",
                                                  "selection": {"start_ms": 12000, "end_ms": 14000}}))
    ok(client.put(f"/api/projects/{pid}/config", json={
        "scope": "project", "step": "fingering", "values": {"profile": "我的模型", "prompt_template": tpl}}))
    pv = ok(client.post(f"/api/projects/{pid}/requests/preview", json={"step": "fingering"}))
    assert pv["profile"] == "我的模型" and pv["unknown_variables"] == ["secret"]
    assert "注意 {{schema}}" in pv["prompt"]  # 使用者文字不會被二次展開
    assert str(wav20.parent) not in pv["prompt"] and wav20.name not in pv["prompt"]
    ok(client.post(f"/api/projects/{pid}/requests", json=pv))
    r = client.get(f"/api/projects/{pid}/requests/{pv['request_id']}/files/clip")
    x, sr = sf.read(io.BytesIO(r.content))
    assert len(x) == 2 * sr
    # 另一步驟的設定不受影響
    assert ok(client.get(f"/api/projects/{pid}"))["resolved_config"]["analyze"]["profile"] == "Gemini Neon"


def test_config_priority_and_no_secret(client, wav20):
    pid = open_project(client, wav20)["id"]
    put = lambda scope, values: client.put(  # noqa: E731
        f"/api/projects/{pid}/config", json={"scope": scope, "step": "analyze", "values": values})
    resolved = lambda: ok(client.get(f"/api/projects/{pid}"))["resolved_config"]["analyze"]["profile"]  # noqa: E731
    ok(put("global", {"profile": "全域"})), ok(put("project", {"profile": "專案"})), ok(put("selection", {"profile": "選段"}))
    assert resolved() == "選段"
    ok(put("selection", None))
    assert resolved() == "專案"
    ok(put("project", None))
    assert resolved() == "全域"
    assert put("project", {"api_key_env": "AIzaSyA-real-key"}).status_code == 422
    assert put("project", {"auto_retry": True}).status_code == 422


def test_video_files(client, video):
    p = open_project(client, video)
    assert p["source"]["has_video"] and p["source"]["fps"] == 25
    pid = p["id"]
    rid = handoff(client, pid, step="analyze", start=1000, end=3000)
    base = f"/api/projects/{pid}/requests/{rid}/files"
    names = zipfile.ZipFile(io.BytesIO(client.get(f"{base}/frames").content)).namelist()
    assert len(names) == 8 and names[0] == "frame_000125ms.jpg"
    assert client.get(f"{base}/video").content[4:8] == b"ftyp"
    assert client.get(f"/api/projects/{pid}/frame?ms=1500").headers["content-type"] == "image/jpeg"
