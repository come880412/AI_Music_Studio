import json

from conftest import ok, open_project

from music_agent.models import StepState


def test_foreign_origin_and_host_rejected(client, wav20):
    body = {"path": str(wav20), "kind": "tab"}
    assert client.post("/api/projects/from-path", json=body, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/projects", headers={"host": "evil.example"}).status_code == 403
    assert client.get("/api/projects").json() == []


def test_relink_detects_different_content(client, wav20, tmp_path):
    pid = open_project(client, wav20)["id"]
    moved = tmp_path / "moved.wav"
    moved.write_bytes(wav20.read_bytes())
    wav20.unlink()
    assert ok(client.get(f"/api/projects/{pid}"))["source"]["missing"]
    assert client.get(f"/api/projects/{pid}/audio").status_code == 409
    ok(client.post(f"/api/projects/{pid}/relink", json={"path": str(moved)}))
    other = tmp_path / "other.wav"
    data = bytearray(moved.read_bytes())
    data[-2] ^= 1
    other.write_bytes(data)
    r = client.post(f"/api/projects/{pid}/relink", json={"path": str(other)})
    assert r.status_code == 409 and r.json()["details"]["code"] == "hash_mismatch"
    ok(client.post(f"/api/projects/{pid}/relink", json={"path": str(other), "force": True}))


def test_upload_copy_and_unsupported(client, wav20):
    p = ok(client.post("/api/projects/upload", data={"kind": "tab"}, files={"file": ("我的歌.wav", wav20.read_bytes())}))
    assert p["name"] == "我的歌" and p["source"]["copied"]
    assert client.post("/api/projects/upload", data={"kind": "tab"}, files={"file": ("a.exe", b"x")}).status_code == 409
    assert client.post("/api/projects/upload", data={"kind": "tab"}, files={"file": ("a.wav", b"x")}).status_code == 409
    assert list((client.store.root / "incoming").iterdir()) == []


def test_versions_and_undo_of_restore(client, wav20):
    pid = open_project(client, wav20)["id"]
    v = ok(client.post(f"/api/projects/{pid}/versions", json={"name": "初稿"}))
    ok(client.patch(f"/api/projects/{pid}", json={"settings": {"capo": 4}}))
    assert ok(client.post(f"/api/projects/{pid}/versions/{v['id']}/restore"))["settings"]["capo"] == 0
    assert ok(client.post(f"/api/projects/{pid}/undo"))["settings"]["capo"] == 4


def test_interrupted_run_and_broken_project(client, wav20):
    pid = open_project(client, wav20)["id"]

    def fn(p):
        p.steps["analyze"] = StepState(status="running")

    client.store.mutate(pid, "", fn, undoable=False)
    client.store.recover_interrupted()
    assert client.store.load(pid).steps["analyze"].status == "failed"
    bad = client.store.projects / "p_0000000000"
    bad.mkdir()
    (bad / "project.json").write_text("{", "utf-8")
    assert any(r.get("broken") for r in ok(client.get("/api/projects")))
    assert client.get("/api/projects/..%2f..").status_code == 404


def test_settings_export_has_no_path(client, wav20):
    pid = open_project(client, wav20)["id"]
    assert str(wav20.parent) not in json.dumps(ok(client.get(f"/api/projects/{pid}/config/export")))


def test_native_picker_is_optional(client, wav20):
    assert not ok(client.get("/api/meta"))["native_picker"]
    assert client.post("/api/pick-file", json={"kind": "tab"}).status_code == 409
    client.app.state.pick_file = lambda kind: str(wav20) if kind == "tab" else None
    assert ok(client.get("/api/meta"))["native_picker"]
    assert ok(client.post("/api/pick-file", json={"kind": "tab"}))["path"] == str(wav20)
    assert ok(client.post("/api/pick-file", json={"kind": "mix"}))["path"] is None
