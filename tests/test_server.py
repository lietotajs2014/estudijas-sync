"""Servera testi bez interneta: python -m pytest tests/test_server.py"""
import base64
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = Path(tempfile.mkdtemp())
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp / 'test.db'}",
    "DATA_DIR": str(_tmp / "data"),
    "ESTUDIJAS_SYNC_HOME": str(_tmp / "home"),
    "SECRET_KEY": "x" * 40,
    "ENCRYPTION_KEY": "ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg=",
    "GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "csecret",
    "ALLOWED_EMAILS": "students@example.com", "BASE_URL": "http://testserver",
})

from fastapi.testclient import TestClient  # noqa: E402

from server import app as appmod, google_oauth  # noqa: E402
from server.crypto import decrypt, encrypt  # noqa: E402
from server.db import SessionLocal, User  # noqa: E402
from server.moodle_link import LinkError, detect_identity, parse_token_input  # noqa: E402

SITE = "https://estudijas.rtu.lv"


def test_detect_identity():
    r = detect_identity(["RMCE0 3. grupa", "RMCE0-3", "Visi studenti", "RDBM0 1.grupa", "RMCE0"])
    assert r["program"] == "RMCE0" and r["group"] == "3"
    r = detect_identity(["3. grupa", "Lekcijas"])
    assert r["program"] == "" and r["group"] == "3"
    assert detect_identity([])["program"] == ""


def test_parse_token():
    assert parse_token_input("a" * 32, SITE) == ("a" * 32, None)
    b64 = base64.b64encode(b"sig:::abcdefabcdefabcdefabcdefabcdef12:::priv").decode()
    assert parse_token_input(f"moodlemobile://token={b64}", SITE) == ("abcdefabcdefabcdefabcdefabcdef12", "priv")
    with pytest.raises(LinkError):
        parse_token_input("parole123", SITE)
    with pytest.raises(LinkError):
        parse_token_input("", SITE)


def test_crypto_roundtrip():
    blob = encrypt("slepens")
    assert blob != "slepens" and decrypt(blob) == "slepens"
    assert decrypt("bojāts") is None and encrypt(None) is None


def _csrf(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture()
def client(monkeypatch):
    with TestClient(appmod.app) as c:
        yield c


def _login(client, monkeypatch, email="students@example.com", sub="g-1"):
    monkeypatch.setattr(google_oauth, "finish",
                        lambda s, st, code: ("login", {"sub": sub, "email": email, "name": "Students"}, {}))
    return client.get("/auth/google/callback?state=x&code=y", follow_redirects=False)


def test_full_flow(client, monkeypatch):
    assert client.get("/").status_code == 200
    r = client.get("/connect", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"

    r = _login(client, monkeypatch)
    assert r.status_code == 303
    page = client.get("/connect")
    assert page.status_code == 200 and "Pieslēdz e-studijas" in page.text
    csrf = _csrf(page.text)

    # bez CSRF žetona — atteikts
    assert client.post("/connect", data={"token": "a" * 32}).status_code == 400

    monkeypatch.setattr(appmod, "inspect_account", lambda site, tok: {
        "userid": 77, "fullname": "Jānis Bērziņš", "courses": [{"name": "Fizika", "groups": ["RMCE0 3. grupa"]}],
        "program": "RMCE0", "group": "3", "program_candidates": ["RMCE0"], "group_candidates": ["3"]})
    r = client.post("/connect", data={"token": "a" * 32, "csrf": csrf}, follow_redirects=False)
    assert r.headers["location"] == "/confirm"
    page = client.get("/confirm")
    assert 'value="RMCE0"' in page.text and "Jānis" in page.text

    r = client.post("/confirm", data={"program": "rmce0", "group": "3. grupa", "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    dash = client.get("/")
    assert "Sinhronizēt tagad" in dash.text and "E-studiju dati" in dash.text

    with SessionLocal() as db:
        u = db.query(User).filter_by(google_sub="g-1").one()
        assert u.program == "RMCE0" and u.group == "3" and u.sync_requested
        assert u.moodle.token_enc != "a" * 32 and decrypt(u.moodle.token_enc) == "a" * 32
        secret = u.ics_secret

    assert client.get(f"/cal/{secret}.ics").text.startswith("BEGIN:VCALENDAR")
    assert client.get("/cal/" + "x" * 30 + ".ics").status_code == 404
    assert "Content-Security-Policy" in dash.headers


def test_not_allowed(client, monkeypatch):
    _login(client, monkeypatch, email="sveshs@example.com", sub="g-2")
    r = client.get("/")
    assert "nav piekļuves" in r.text
    assert client.get("/settings", follow_redirects=False).status_code == 303


def test_build_config(monkeypatch):
    from server.runner import build_config
    u = User(id=5, google_sub="s", email="e", program="RMCE0", group="3", extra_groups=["2"], exclude_courses=[])
    cfg = build_config(u)
    assert cfg.output_dir == Path(os.environ["DATA_DIR"]) / "users" / "5"
    assert cfg.program == "RMCE0" and cfg.my_groups == ["2"]
    assert not cfg.login_popup and not cfg.google and cfg.ics
    assert cfg.data_dir == cfg.output_dir / ".estudijas-sync"


def test_normalize_cookies():
    from server.moodle_link import normalize_cookies
    raw = [{"name": "MoodleSession", "value": "abc", "domain": "estudijas.rtu.lv"},
           {"name": "ESTSAUTHPERSISTENT", "value": "x", "domain": "login.microsoftonline.com"},
           {"name": "evil", "value": "y", "domain": "example.com"},
           {"name": "bad name", "value": "z", "domain": "rtu.lv"}]
    out = normalize_cookies(raw, SITE)
    assert [c["name"] for c in out] == ["MoodleSession", "ESTSAUTHPERSISTENT"]
    with pytest.raises(LinkError):
        normalize_cookies([{"name": "x", "value": "1", "domain": "rtu.lv"}], SITE)
    with pytest.raises(LinkError):
        normalize_cookies("nav saraksts", SITE)




def test_web_mode_runner(monkeypatch):
    import json as _json

    from server import runner
    from server.crypto import encrypt as enc
    from server.db import MoodleLink

    seen = {}

    def fake_run_sync(cfg, **kw):
        f = cfg.data_dir / "cookies.json"
        seen["cookies"] = _json.loads(f.read_text())
        seen["auth"] = kw.get("auth")
        f.write_text(_json.dumps(seen["cookies"] + [{"name": "new", "value": "1", "domain": "rtu.lv"}]))
        return {"courses": 1, "deadlines": 2, "warning_list": []}

    monkeypatch.setattr("estudijas_sync.sync.run_sync", fake_run_sync)
    with SessionLocal() as db:
        u = User(google_sub="g-run", email="students@example.com", program="RMCE0", group="3")
        db.add(u)
        db.flush()
        db.add(MoodleLink(user_id=u.id, mode="web", token_enc="",
                          cookies_enc=enc(_json.dumps([{"name": "MoodleSession", "value": "s", "domain": "estudijas.rtu.lv"}]))))
        db.commit()
        res = runner.sync_user(db, u)
        assert res["deadlines"] == 2 and seen["auth"] == {"mode": "web"}
        assert seen["cookies"][0]["value"] == "s"
        cfg = runner.build_config(u)
        assert not (cfg.data_dir / "cookies.json").exists()          # sīkdatnes uz diska neatstājam
        assert "new" in decrypt(u.moodle.cookies_enc)                 # atjaunotās saglabātas DB




def _panel(client, monkeypatch, sub):
    _login(client, monkeypatch, sub=sub)
    page = client.get("/")
    tok = re.search(r'const TOKEN = "([^"]+)"', page.text).group(1)
    return page, {"X-Token": tok}


def test_panel_web_mode(client, monkeypatch):
    page, h = _panel(client, monkeypatch, "g-panel")
    assert "__TOKEN__" not in page.text and "pc-only" not in page.text
    assert "unsafe-inline" in page.headers["Content-Security-Policy"]
    assert client.get("/api/status").status_code == 401                 # bez X-Token
    st = client.get("/api/status", headers=h).json()
    assert st["mode"] == "web" and st["auth"]["mode"] is None and st["job"] is None
    assert st["ics_url"].startswith("http://testserver/cal/")
    # bez e-studijām — sinhronizēt/ielādēt nevar
    assert client.post("/api/job/sync", headers=h).status_code == 400
    assert client.post("/api/download", json={"keys": ["a"]}, headers=h).status_code == 400

    cfg = client.post("/api/config", headers=h, json={
        "email": "janis@edu.rtu.lv", "program": "rmce0", "group": "3. grupa", "other_groups": "folder",
        "exclude_courses": ["Sports"], "lookahead_days": 3, "download_max_mb": 50, "reminders_minutes": "1440, 60",
        "drive_enabled": True}).json()["values"]
    assert cfg["program"] == "RMCE0" and cfg["group"] == "3" and cfg["other_groups"] == "folder"
    assert cfg["lookahead_days"] == 7 and cfg["reminders_minutes"] == [1440, 60]
    assert cfg["drive_enabled"] is False                                  # Drive nav pieslēgts
    assert client.post("/api/config", headers=h, json={"other_groups": "x"}).status_code == 400
    assert client.post("/api/config", headers=h, json={"year": "1. kurss"}).json()["values"]["year"] == "1"
    assert client.post("/api/config", headers=h, json={"year": "9"}).status_code == 400
    ex = client.post("/api/config", headers=h, json={"extra_courses": "https://estudijas.rtu.lv/course/view.php?id=4321#section-2\n4321\n77"}).json()
    assert ex["values"]["extra_courses"] == ["https://estudijas.rtu.lv/course/view.php?id=4321", "https://estudijas.rtu.lv/course/view.php?id=77"]
    assert client.post("/api/config", headers=h, json={"extra_courses": ["https://google.com"]}).status_code == 400
    assert client.get("/api/status", headers=h).json()["rtu_email"] == "janis@edu.rtu.lv"

    # e-studijas pieslēgtas → "Sinhronizēt" un "Ielādēt atzīmētos" iet rindā worker
    from server.db import MoodleLink
    with SessionLocal() as db:
        u = db.query(User).filter_by(google_sub="g-panel").one()
        db.add(MoodleLink(user_id=u.id, mode="web", token_enc="", cookies_enc="x", fullname="Jānis"))
        u.sync_requested = False
        db.commit()
        uid = u.id
    r = client.post("/api/download", json={"keys": ["k1", "k2", "k1"]}, headers=h)
    assert r.json()["ok"]
    st = client.get("/api/status", headers=h).json()
    assert st["auth"]["fullname"] == "Jānis" and st["job"] == {"name": "Lejupielāde", "queued": True}
    with SessionLocal() as db:
        assert db.get(User, uid).download_requested == ["k1", "k2"]

    # faili: tikai lietotāja mapē, bez .estudijas-sync un ../
    from server.runner import user_dir
    d = user_dir(uid)
    (d / "Fizika").mkdir(parents=True, exist_ok=True)
    (d / "Fizika" / "MD1.pdf").write_bytes(b"%PDF-1.4 test")
    (d / ".estudijas-sync").mkdir(exist_ok=True)
    (d / ".estudijas-sync" / "state.json").write_text("{}")
    assert client.get("/api/file", params={"path": "Fizika/MD1.pdf"}).content == b"%PDF-1.4 test"
    assert client.get("/api/file", params={"path": ".estudijas-sync/state.json"}).status_code == 404
    assert client.get("/api/file", params={"path": "../../test.db"}).status_code == 404
    assert client.post("/api/zip", json={"keys": ["k1"]}, headers=h).status_code == 400   # nav ielādēts

    # ar roku atzīmēts "izdarīts": pagājušais termiņš vairs neskaitās nokavēts
    import json as _json
    from server.runner import view_path
    view_path(uid).parent.mkdir(parents=True, exist_ok=True)
    view_path(uid).write_text(_json.dumps({"deadlines": [
        {"uid": "cm-1", "status": "Nav iesniegts", "done": False},
        {"uid": "cm-2", "status": "Iesniegts", "done": True}]}), encoding="utf-8")
    assert client.post("/api/done", json={"uid": "cm-1", "done": True}, headers=h).json()["ok"]
    assert client.post("/api/done", json={"uid": "cm-2", "done": True}, headers=h).json()["ok"]
    dls = client.get("/api/view", headers=h).json()["deadlines"]
    assert dls[0]["done"] and dls[0]["manual_done"] and dls[0]["status"] == "Izpildīts (atzīmēts ar roku)"
    assert dls[1]["status"] == "Iesniegts" and "manual_done" not in dls[1]      # estudijas jau rāda — neaiztiek
    client.post("/api/done", json={"uid": "cm-1", "done": False}, headers=h)
    assert client.get("/api/view", headers=h).json()["deadlines"][0]["done"] is False
    assert client.post("/api/done", json={"uid": ""}, headers=h).status_code == 400

    # "Aizmirst piekļuvi" izdzēš sesiju
    assert client.post("/api/logout", headers=h).json()["ok"]
    assert client.get("/api/status", headers=h).json()["auth"]["mode"] is None


def test_panel_ms_login_api(client, monkeypatch):
    from server import ms_login

    _page, h = _panel(client, monkeypatch, "g-ms")
    started = {}

    class FakeSession:
        id, active = "sid", True

        def snapshot(self, with_shot=False):
            return {"step": "password", "id": "sid", "email": started["email"]}

        def send(self, cmd):
            started.setdefault("cmds", []).append(cmd)

    def fake_start(uid, email, site, cb, manual=False, channel="", headed=False):
        started.update(uid=uid, email=email, cb=cb)
        return FakeSession()

    monkeypatch.setattr(ms_login.registry, "start", fake_start)
    monkeypatch.setattr(ms_login.registry, "get", lambda uid: FakeSession() if started else None)
    assert client.get("/api/ms/state", headers=h).json() == {"step": "none"}
    r = client.post("/api/ms/start", json={"email": "anna@edu.rtu.lv"}, headers=h).json()
    assert r["ok"] and r["step"] == "password" and started["email"] == "anna@edu.rtu.lv"
    assert client.post("/api/ms/input", json={"a": "password", "v": "slepena"}, headers=h).json()["ok"]
    assert client.post("/api/ms/input", json={"a": "rm -rf"}, headers=h).status_code == 400
    assert started["cmds"] == [{"a": "password", "v": "slepena"}]

    # veiksmīga pieteikšanās saglabā šifrētu sesiju un atpazīto programmu/grupu
    name = started["cb"](started["uid"], [{"name": "MoodleSession", "value": "zzz", "domain": "estudijas.rtu.lv",
                                            "path": "/", "expires": -1, "httpOnly": True, "secure": True, "sameSite": "Lax"}],
                         {"userid": 9, "fullname": "Anna", "courses": [], "program": "RMCE0", "group": "3",
                          "program_candidates": [], "group_candidates": []})
    assert name == "Anna"
    with SessionLocal() as db:
        u = db.get(User, started["uid"])
        assert u.program == "RMCE0" and u.group == "3" and u.moodle.source == "lapa" and u.sync_requested
        assert "zzz" not in u.moodle.cookies_enc and "zzz" in decrypt(u.moodle.cookies_enc)
        assert (u.prefs or {}).get("rtu_email") == "anna@edu.rtu.lv"


def test_google_connect_and_calendar_sync(client, monkeypatch):
    from server import gdrive, google_oauth as go, runner

    _page, h = _panel(client, monkeypatch, "g-goo")
    with SessionLocal() as db:
        from server.db import MoodleLink
        u = db.query(User).filter_by(google_sub="g-goo").one()
        db.add(MoodleLink(user_id=u.id, mode="web", token_enc="", cookies_enc=encrypt("[]")))
        u.sync_requested = False
        db.commit()
        uid = u.id
    # Google ar Drive + kalendāru (tas pats konts)
    monkeypatch.setattr(go, "finish", lambda s, st, code: ("google", {"sub": "g-goo", "email": "students@example.com"},
                        {"refresh_token": "rt", "scope": f"openid {go.DRIVE_SCOPE} {go.CALENDAR_SCOPE}"}))
    r = client.get("/auth/google/callback?state=x&code=y", follow_redirects=False)
    assert r.headers["location"] == "/"
    st = client.get("/api/status", headers=h).json()
    assert st["gcal"] == {"connected": True, "enabled": True} and st["drive"]["enabled"]
    assert "Google Calendar" in st["flash"]["msg"] and st["ics_download"].endswith("?download=1")
    with SessionLocal() as db:
        u = db.get(User, uid)
        assert u.sync_requested and decrypt(u.google.refresh_token_enc) == "rt"
        # sinhronizācija → kalendārs un Drive tiek atjaunināti
        calls = []
        monkeypatch.setattr(gdrive, "calendar_sync", lambda user, cfg, view: calls.append(("cal", cfg.reminders_minutes)) or 3)
        monkeypatch.setattr(gdrive, "mirror", lambda user, cfg: calls.append(("drive",)) or 0)
        monkeypatch.setattr("estudijas_sync.sync.run_sync", lambda cfg, **kw: {"courses": 1, "warning_list": []})
        res = runner.sync_user(db, u)
        assert res["gcal_changes"] == 3 and ("drive",) in calls and calls[-1][0] == "cal"
    # poga "Pārsinhronizēt kalendāru": tikai kalendārs no esošajiem termiņiem, e-studijas nepārlasa
    monkeypatch.setattr("server.panel.load_view", lambda uid: {"deadlines": []})
    with SessionLocal() as db:
        u = db.get(User, uid); u.sync_requested = True; db.commit()
    assert client.post("/api/gcal/resync", headers=h).status_code == 409  # kamēr notiek sinhronizācija
    with SessionLocal() as db:
        u = db.get(User, uid); u.sync_requested = False; db.commit()
    monkeypatch.setattr(gdrive, "calendar_sync", lambda user, cfg, view: 0)
    assert client.post("/api/gcal/resync", headers=h).json() == {"ok": True, "changes": 0}
    monkeypatch.setattr(gdrive, "calendar_sync", lambda user, cfg, view: 2)
    assert client.post("/api/gcal/resync", headers=h).json()["changes"] == 2
    # atgādinājumi: cik grib, līdz 28 d.
    cfg = client.post("/api/config", headers=h, json={"reminders_minutes": [10, 1440, 2 * 1440 + 90, 99999, 10],
                                                       "gcal_enabled": False}).json()["values"]
    assert cfg["reminders_minutes"] == [2970, 1440, 10] and cfg["gcal_enabled"] is False
    secret = client.get("/api/status", headers=h).json()["ics_url"].rsplit("/", 1)[1]
    assert "attachment" in client.get(f"/cal/{secret}?download=1").headers.get("content-disposition", "")


def test_gcal_body_max_5_reminders():
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from estudijas_sync import gcal
    from estudijas_sync.model import Deadline
    from server.runner import build_config

    u = User(id=99, google_sub="x", email="e", prefs={"reminders_minutes": [5, 10, 60, 120, 1440, 2880, 50000]})
    cfg = build_config(u)
    now = datetime.now(ZoneInfo("Europe/Riga"))
    d = Deadline(uid="a", course_id=1, kind="MD", title="MD1", due=now + timedelta(days=3), url="https://x")
    mins = [o["minutes"] for o in gcal._body(d, {}, cfg, now)["reminders"]["overrides"]]
    assert mins == [5, 10, 60, 120, 1440] and cfg.google_calendar_name == "RTU estudijas"


def test_test_mode(client, monkeypatch):
    """/test: admins pārslēdzas uz pagaidu kontu "kā jauns lietotājs", beigās tas tiek izdzēsts."""
    from server.settings import settings as st
    monkeypatch.setattr(st, "admin_emails", ["admins@example.com"])

    _login(client, monkeypatch, sub="g-plain")                         # parasts lietotājs — nav atļauts
    assert client.get("/test", follow_redirects=False).headers["location"] == "/"

    _login(client, monkeypatch, email="admins@example.com", sub="g-admin")
    page = client.get("/test")
    assert page.status_code == 200 and "Sākt testu" in page.text
    assert client.post("/test", data={}).status_code == 400            # bez CSRF
    r = client.post("/test", data={"csrf": _csrf(page.text)}, follow_redirects=False)
    assert r.status_code == 303

    home = client.get("/")
    tok = re.search(r'const TOKEN = "([^"]+)"', home.text).group(1)
    s = client.get("/api/status", headers={"X-Token": tok}).json()
    assert s["test_mode"] is True and s["auth"]["mode"] is None and s["account"]["email"].endswith("@test.invalid")
    assert not s.get("debug_login")                                    # testa konts nav admins
    with SessionLocal() as db:
        assert db.query(User).filter(User.google_sub.like("test:%")).count() == 1

    # otrs tests izdzēš iepriekšējo testa kontu
    page = client.get("/test")
    assert "Beigt testu" in page.text
    client.post("/test", data={"csrf": _csrf(page.text)}, follow_redirects=False)
    with SessionLocal() as db:
        assert db.query(User).filter(User.google_sub.like("test:%")).count() == 1

    page = client.get("/test")
    r = client.post("/test/end", data={"csrf": _csrf(page.text)}, follow_redirects=False)
    assert r.status_code == 303
    with SessionLocal() as db:
        assert db.query(User).filter(User.google_sub.like("test:%")).count() == 0
    home = client.get("/")
    tok = re.search(r'const TOKEN = "([^"]+)"', home.text).group(1)
    s = client.get("/api/status", headers={"X-Token": tok}).json()
    assert s["test_mode"] is False and s["account"]["email"] == "admins@example.com"


def test_drive_text_files(tmp_path):
    from server.gdrive import text_files

    (tmp_path / "UZDEVUMI.md").write_text("x", encoding="utf-8")
    (tmp_path / "termini.ics").write_text("x", encoding="utf-8")
    info = tmp_path / "Fizika" / "_info"
    (info / "Lapas").mkdir(parents=True)
    (info / "Paziņojumi.md").write_text("x", encoding="utf-8")
    (info / "Lapas" / "A.md").write_text("x", encoding="utf-8")
    (tmp_path / "Fizika" / "Lekcijas").mkdir()
    (tmp_path / "Fizika" / "Lekcijas" / "L1.pdf").write_text("x", encoding="utf-8")
    (tmp_path / ".estudijas-sync" / "_info").mkdir(parents=True)
    (tmp_path / ".estudijas-sync" / "_info" / "secret.md").write_text("x", encoding="utf-8")
    assert text_files(tmp_path) == ["UZDEVUMI.md", "termini.ics", "Fizika/_info/Lapas/A.md", "Fizika/_info/Paziņojumi.md"]


def test_claude_connector(client, monkeypatch):
    import zipfile as zf
    from server.runner import build_config, user_dir

    _, h = _panel(client, monkeypatch, "g-claude")
    st = client.get("/api/status", headers=h).json()
    assert st["download_all"] is True
    url = st["claude_url"]
    assert url.startswith("http://testserver/mcp/") and client.get("/api/status", headers=h).json()["claude_url"] == url
    path = url.replace("http://testserver", "")
    with SessionLocal() as db:
        u = db.query(User).filter_by(google_sub="g-claude").one()
        uid = u.id
        assert build_config(u).auto_download is True
        u.prefs = {"rtu_email": "x@edu.rtu.lv"}      # prefs pārrakstīšana (citas ierīces saglabāšana) kodu nemaina
        db.commit()
    assert client.get("/api/status", headers=h).json()["claude_url"] == url

    base = user_dir(uid)
    (base / "Fizika" / "Lekcijas").mkdir(parents=True)
    (base / "UZDEVUMI.md").write_text("# Kas jādara\n- MD1 līdz 05.12.", encoding="utf-8")
    with zf.ZipFile(base / "Fizika" / "Lekcijas" / "L1.docx", "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="x"><w:body><w:p><w:r><w:t>Ņūtona likumi</w:t></w:r></w:p>'
                                        '<w:p><w:r><w:t>Otrā rinda</w:t></w:r></w:p></w:body></w:document>')
    (base / ".estudijas-sync" / "secret.txt").write_text("x", encoding="utf-8")

    def rpc(method, params=None, i=1):
        return client.post(path, json={"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})

    assert client.post("/mcp/" + "x" * 40, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 404
    r = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}}).json()
    assert r["result"]["protocolVersion"] == "2025-06-18" and "tools" in r["result"]["capabilities"]
    assert client.post(path, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    names = {t["name"] for t in rpc("tools/list").json()["result"]["tools"]}
    assert names == {"get_overview", "list_files", "read_file", "send_to_drive"}

    call = lambda n, a: rpc("tools/call", {"name": n, "arguments": a}).json()["result"]  # noqa: E731
    assert "MD1" in call("get_overview", {})["content"][0]["text"]
    listing = call("list_files", {"course": "fiz"})["content"][0]["text"]
    assert "Fizika/Lekcijas/L1.docx" in listing and "UZDEVUMI" not in listing and "secret" not in listing
    t = call("read_file", {"path": "Fizika/Lekcijas/L1.docx"})
    assert not t["isError"] and "Ņūtona likumi\nOtrā rinda" in t["content"][0]["text"]
    assert call("read_file", {"path": ".estudijas-sync/secret.txt"})["isError"]
    assert call("read_file", {"path": "../../etc/passwd"})["isError"]
    assert call("send_to_drive", {"paths": ["Fizika/Lekcijas/L1.docx"]})["isError"]   # Google nav pieslēgts
    assert client.get(path).status_code == 405

    old = path
    client.post("/settings/claude/reset", data={"csrf": h["X-Token"]}, follow_redirects=False)
    new = client.get("/api/status", headers=h).json()["claude_url"].replace("http://testserver", "")
    assert new != old and client.post(old, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 404
    assert client.post(new, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).json()["result"] == {}


def test_drive_only_selected(tmp_path, monkeypatch):
    from server import gdrive

    class Files:
        def __init__(self): self.created = []
        def get(self, **k): return type("R", (), {"execute": lambda s: {"id": "x", "trashed": False}})()
        def list(self, **k): return type("R", (), {"execute": lambda s: {"files": [{"id": "f"}]}})()
        def create(self, body, media_body=None, fields=None):
            if media_body is not None:
                self.created.append(body["name"])
            return type("R", (), {"execute": lambda s: {"id": "n"}})()

    files = Files()
    monkeypatch.setattr(gdrive, "_service", lambda user, api="drive": type("S", (), {"files": lambda s: files})())
    import json as _j
    out = tmp_path / "out"
    data = out / ".estudijas-sync"
    (out / "Fizika" / "Lekcijas").mkdir(parents=True)
    (out / "Fizika" / "Mājas darbi").mkdir(parents=True)
    data.mkdir()
    (out / "Fizika" / "Lekcijas" / "L1.pdf").write_text("a")
    (out / "Fizika" / "Lekcijas" / "L2.pdf").write_text("b")
    (out / "Fizika" / "Mājas darbi" / "MD1.pdf").write_text("c")
    (out / "UZDEVUMI.md").write_text("d")
    (data / "state.json").write_text(_j.dumps({"files": {
        "1": {"path": "Fizika/Lekcijas/L1.pdf"}, "2": {"path": "Fizika/Lekcijas/L2.pdf", "manual": True},
        "3": {"path": "Fizika/Mājas darbi/MD1.pdf"}}}))
    cfg = type("C", (), {"data_dir": data, "output_dir": out})()
    user = type("U", (), {"drive_categories": ["Mājas darbi"]})()   # vairs neietekmē
    gdrive.mirror(user, cfg)
    assert sorted(files.created) == ["L2.pdf", "UZDEVUMI.md"]


def test_claude_secret_same_on_two_devices(client, monkeypatch):
    """Divas ierīces ar novecojušu stāvokli vienlaikus: abas saņem vienu kodu; vecais prefs kods tiek pārnests."""
    from server.claude_mcp import _user_for, get_secret

    _login(client, monkeypatch, sub="g-two")
    with SessionLocal() as a, SessionLocal() as b:
        ua = a.query(User).filter_by(google_sub="g-two").one()
        ub = b.query(User).filter_by(google_sub="g-two").one()
        assert ua.mcp_secret is None and ub.mcp_secret is None
        assert get_secret(ua, a) == get_secret(ub, b) != ""
    with SessionLocal() as db:
        u = db.query(User).filter_by(google_sub="g-two").one()
        u.mcp_secret, u.prefs = None, {"mcp_secret": "vecais-" + "k" * 30}
        db.commit()
        assert _user_for("vecais-" + "k" * 30, db).id == u.id
        assert get_secret(u, db) == "vecais-" + "k" * 30


def test_calendar_sync_uses_manual_done(monkeypatch, tmp_path):
    """Ar roku atzīmētais "izdarīts" nonāk Google kalendārā (sinhronizācijā / "Pārsinhronizēt kalendāru")."""
    from datetime import timedelta
    from types import SimpleNamespace

    from estudijas_sync import gcal
    from server import gdrive

    past = (datetime.now().astimezone() - timedelta(days=3)).isoformat()
    view = {"deadlines": [{"uid": "cm-5", "course_id": 1, "kind": "MD", "title": "MD1", "due": past,
                           "status": "Nav iesniegts", "done": False}]}
    seen = []
    monkeypatch.setattr(gdrive, "_service", lambda user, name: None)
    monkeypatch.setattr(gcal, "sync", lambda cfg, state, dls, courses, now, svc=None: seen.extend(dls) or 1)
    user = SimpleNamespace(prefs={"manual_done": ["cm-5"]})
    cfg = SimpleNamespace(data_dir=tmp_path, include_text_dates=True, timezone="Europe/Riga")
    gdrive.calendar_sync(user, cfg, view)
    assert seen[0].done and seen[0].status.startswith("Izpildīts")
    assert view["deadlines"][0]["done"] is False          # view.json dati netiek mainīti


def test_worker_clears_stale_jobs():
    import json
    from server import worker
    from server.runner import job_path, _write_json
    _write_json(job_path(987), {"job": {"name": "Sinhronizācija", "started": "2026-01-01T00:00:00+00:00"}, "last_job": None})
    worker.clear_stale_jobs()
    data = json.loads(job_path(987).read_text(encoding="utf-8"))
    assert data["job"] is None and data["last_job"]["ok"] is False
