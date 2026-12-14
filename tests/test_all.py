"""Testi bez interneta: python -m pytest tests  (vai python tests/test_all.py)"""
import base64
import json
import hashlib
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["ESTUDIJAS_SYNC_HOME"] = tempfile.mkdtemp()

from estudijas_sync.auth import decode_launch_token  # noqa: E402
from estudijas_sync.classify import classify_file, compile_categories  # noqa: E402
from estudijas_sync.config import load_config  # noqa: E402
from estudijas_sync.model import FileItem, TextBlock  # noqa: E402
from estudijas_sync.moodle_api import flatten  # noqa: E402
from estudijas_sync.relevance import MINE, OTHER, Matcher  # noqa: E402
from estudijas_sync.textdates import extract_dates, find_text_deadlines  # noqa: E402
from estudijas_sync.util import html_to_text, sanitize  # noqa: E402

TZ = ZoneInfo("Europe/Riga")
NOW = datetime(2026, 11, 2, 11, 0)


def d(line):
    return [(x[0].strftime("%Y-%m-%d %H:%M"), x[1]) for x in extract_dates(line, NOW)]


def test_dates():
    assert d("MD3 jāiesniedz līdz 12.11. plkst. 23:59") == [("2026-11-12 23:59", True)]
    assert d("KD2 notiks 20. novembrī") == [("2026-11-20 00:00", False)]
    assert d("Tests 2026-11-25 10:00") == [("2026-11-25 10:00", True)]
    assert d("pirmdiena, 2026. gada 3. novembris, 00:00") == [("2026-11-03 00:00", True)]
    assert d("Monday, 3 November 2026, 11:59 PM") == [("2026-11-03 23:59", True)]
    assert d("Eksāmens 15.01. 9:00") == [("2027-01-15 09:00", True)]       # nākamais gads
    assert d("2.1. Uzdevums: aprēķināt") == []                              # numerācija, ne datums
    assert d("termiņš 12.11.2026., KD 20.11.") == [("2026-11-12 00:00", False), ("2026-11-20 00:00", False)]
    assert d("Versija 3.5 un 31.02. nav datums") == []


def test_relevance_course_group_formats():
    m = Matcher.build("RMCE0", "3", [], ["RMCE0 3. grupa"])
    assert m.evaluate("Praktiskais darbs Nr.1 Grupām: RICLO 1-1,2; RICOO 1-1, RCKGO 1-1") == OTHER   # O nevis 0
    assert m.evaluate("2.Kontroldarbs grupām:RICL0 - kurss: 1; grupa: 1, 2; RICO0 - kurss: 1; grupa: 1") == OTHER
    assert m.evaluate("RMCE0 - kurss: 1; grupa: 3; RMCN0 - kurss: 1; grupa: 1: termiņš 09.12.") == MINE
    assert m.evaluate("RMCE0 - kurss: 1; grupa: 1, 2: termiņš 14.12.") == OTHER
    assert m.evaluate("RMCEO 1-3 laboratorijas darbs") == MINE
    assert m.evaluate("RADIOTEHNIKA ievads") is None


def test_relevance():
    m = Matcher.build("rmce0", "3", [], [])
    cases = {"KD1 RMCE0 20.11.": MINE, "RMMB0 MD1": OTHER, "RMCE0 1. grupa": OTHER, "RMCE0-3 lab": MINE,
             "1. un 2. grupa": OTHER, "1.–3. grupa": MINE, "grupa 3": MINE, "MD1_RMMB0.pdf": OTHER,
             "RMCE0, RMMB0 KD": MINE, "TEMA1 lekcija": None, "KD visiem": None}
    for t, want in cases.items():
        assert m.evaluate(t) == want, (t, m.evaluate(t))
    auto = Matcher.build("RMCE0", "", [], ["RMCE0 3. grupa"])
    assert auto.groups == {3}


def test_text_deadlines_and_groups():
    texts = [TextBlock(5, "Paziņojums", "Sveiki!\nMD3 jāiesniedz līdz 12.11. plkst. 23:59, bet KD2 notiks 20. novembrī.\n"
                                        "Laboratorijas darbs: 1. grupa 18.11. 10:00, 3. grupa 19.11. 10:00\n"
                                        "RMMB0 kontroldarbs 24.11.", "u", "paziņojums")]
    out = find_text_deadlines(texts, {5: Matcher.build("RMCE0", "3", [], [])}, [], NOW.replace(tzinfo=TZ), TZ, 150)
    got = [(x.kind, x.due.strftime("%d.%m %H:%M"), x.relevance) for x in out]
    assert got == [("MD", "12.11 23:59", None), ("LD", "18.11 10:00", OTHER), ("LD", "19.11 10:00", MINE),
                   ("KD", "20.11 23:59", None), ("KD", "24.11 23:59", OTHER)], got


def test_classify():
    cfg = load_config("t")
    cats = compile_categories(cfg.categories)

    def c(fn, mod="", sec="", mt="resource"):
        return classify_file(FileItem(1, sec, 1, mod, mt, fn, "u", "v"), cats)
    assert c("MD3_uzdevums.pdf") == "Mājas darbi"
    assert c("x.pdf", mod="2. kontroldarbs") == "Kontroldarbi"
    assert c("Lekcija 4.pdf") == "Lekcijas"
    assert c("tema4.pptx") == "Lekcijas"
    assert c("tema4.pdf", sec="Lekciju materiāli") == "Lekcijas"
    assert c("ld2.docx", mod="LD2 apraksts") == "Laboratorijas darbi"
    assert c("noteikumi.pdf") == "Citi"
    assert c("forma.docx", mod="Projekts", mt="assign") == "Uzdevumi"


def test_misc():
    assert list(flatten({"courseids": [1, 2], "options": {"a": True, "b": 3}})) == \
        [("courseids[0]", 1), ("courseids[1]", 2), ("options[a]", 1), ("options[b]", 3)]
    site, passport = "https://estudijas.rtu.lv", "123456789"
    sig = hashlib.md5((site + passport).encode()).hexdigest()
    b64 = base64.b64encode(f"{sig}:::TOKEN123:::PRIV".encode()).decode()
    assert decode_launch_token(f"moodlemobile://token={b64}", site, passport) == ("TOKEN123", "PRIV")
    assert html_to_text("<p>MD1 <b>līdz</b> 12.11.</p><ul><li>a</li><li>b</li></ul>") == "MD1 līdz 12.11.\n\n- a\n- b"
    assert sanitize('Kurss: "Elektro"/1?') == "Kurss_ _Elektro__1_"
    assert sanitize("CON.txt") == "_CON.txt"


# ---------- pilns cikls ar viltotu Moodle API ----------
def fake_api_responses():
    now = int(time.time())
    day = 86400
    kd = (datetime.now() + timedelta(days=10)).strftime("%d.%m.")   # teksta termiņi vienmēr nākotnē
    md2 = (datetime.now() + timedelta(days=20)).strftime("%d.%m.")
    fu = "https://estudijas.rtu.lv/webservice/pluginfile.php/1/mod_resource/content/1/"
    return {
        "core_webservice_get_site_info": {"userid": 7, "fullname": "Jānis Bērziņš"},
        "core_course_get_enrolled_courses_by_timeline_classification": {"courses": [
            {"id": 10, "shortname": "EEB201", "fullname": "Elektrotehnikas pamati",
             "viewurl": "https://estudijas.rtu.lv/course/view.php?id=10"}]},
        "core_course_get_contents": [
            {"section": 0, "name": "Vispārīgi", "summary": f"<p>KD1 notiks {kd} plkst. 10:00 aud. 101</p>",
             "modules": [{"id": 100, "modname": "forum", "name": "Paziņojumi"}]},
            {"section": 1, "name": "1. tēma", "summary": "", "modules": [
                {"id": 101, "modname": "resource", "name": "Lekcija 1", "url": "u", "contents": [
                    {"type": "file", "filename": "L1 Omu likums.pptx", "fileurl": fu + "L1.pptx",
                     "timemodified": 111, "filesize": 1000}]},
                {"id": 102, "modname": "folder", "name": "MD materiāli", "contents": [
                    {"type": "file", "filename": "MD1.pdf", "filepath": "/sagataves/", "fileurl": fu + "MD1.pdf",
                     "timemodified": 5, "filesize": 10}]},
                {"id": 103, "modname": "label", "description": "<p>Laboratorijas darbs 2. grupai 25.11.</p>"},
                {"id": 108, "modname": "label", "description": "<h4>Konsultācijas</h4><p>Otrdienās 14:30–16:00, Ķīpsalas iela 6A, 315. telpa</p><p>doc. Andris Ozols, andris.ozols@rtu.lv</p>"},
                {"id": 104, "modname": "url", "name": "Simulators", "contents": [
                    {"type": "url", "fileurl": "https://falstad.com"}]},
                {"id": 105, "modname": "resource", "name": "Video", "uservisible": True, "contents": [
                    {"type": "file", "filename": "video.mp4", "fileurl": fu + "v.mp4", "timemodified": 1}]},
            ]},
            {"section": 2, "name": "RMMB0 laboratorijas darbi", "summary": "", "modules": [
                {"id": 106, "modname": "resource", "name": "LD1 apraksts", "contents": [
                    {"type": "file", "filename": "LD1.pdf", "fileurl": fu + "LD1.pdf", "timemodified": 1}]},
                {"id": 205, "modname": "assign", "name": "LD1 atskaite"}]},
            {"section": 3, "name": "RMCE0 3. grupa", "summary": "", "modules": [
                {"id": 107, "modname": "resource", "name": "LD1 apraksts", "contents": [
                    {"type": "file", "filename": "LD1.pdf", "fileurl": fu + "LD1b.pdf", "timemodified": 1}]}]},
        ],
        "core_group_get_course_user_groups": {"groups": [{"name": "RMCE0 3. grupa"}]},
        "core_course_get_courses_by_field": {"courses": [{"id": 10, "contacts": [{"id": 55, "fullname": "Andris Ozols"}]}]},
        "core_user_get_users_by_field": [{"id": 55, "fullname": "Andris Ozols", "email": ""}],
        "mod_assign_get_assignments": {"courses": [{"id": 10, "assignments": [
            {"id": 1, "cmid": 201, "name": "MD1 — Kirhofa likumi", "duedate": now + 3 * day,
             "allowsubmissionsfromdate": now - 5 * day, "cutoffdate": 0, "intro": "<p>Atrisināt 5 uzdevumus.</p>",
             "introattachments": [{"filename": "MD1_uzdevumi.pdf", "fileurl": fu + "a.pdf", "timemodified": 9}]},
            {"id": 2, "cmid": 202, "name": "Referāts", "duedate": now + 40 * day, "intro": ""},
            {"id": 5, "cmid": 205, "name": "LD1 atskaite", "duedate": now + 4 * day, "intro": ""},
            {"id": 6, "cmid": 206, "name": "MD1 (1. grupai)", "duedate": now + 2 * day, "intro": ""}]}]},
        "mod_assign_get_submission_status": {"lastattempt": {"submission": {"status": "new"}}},
        "mod_quiz_get_quizzes_by_courses": {"quizzes": [
            {"id": 3, "coursemodule": 301, "course": 10, "name": "Tests 1", "timeopen": now + 6 * day,
             "timeclose": now + 6 * day + 3600, "timelimit": 1800, "attempts": 1, "intro": ""}]},
        "mod_quiz_get_user_attempts": {"attempts": []},
        "core_calendar_get_calendar_events": {"events": [
            {"id": 9, "name": "Eksāmens", "courseid": 10, "eventtype": "course", "timestart": now + 60 * day,
             "timeduration": 7200, "description": ""},
            {"id": 12, "name": "Konsultācija pirms KD", "courseid": 10, "eventtype": "course", "timestart": now + 4 * day,
             "timeduration": 5400, "description": "", "location": "Āzenes 12, 208. aud."}]},
        "mod_forum_get_forums_by_courses": [{"id": 50, "course": 10, "type": "news", "name": "Paziņojumi"}],
        "mod_forum_get_forum_discussions": {"discussions": [
            {"name": "Izmaiņas", "message": f"<p>MD2 termiņš pagarināts līdz {md2} plkst. 23:59</p>",
             "created": now - day, "discussion": 77}]},
    }


def test_full_sync(tmp_path=None):
    tmp = Path(tmp_path or tempfile.mkdtemp())
    cfg = load_config("full")
    cfg.output_dir = tmp / "RTU"
    cfg.notify = False
    cfg.program, cfg.group = "RMCE0", "3"
    from estudijas_sync import sync as syncmod
    from estudijas_sync.api_source import ApiSource
    from estudijas_sync.config import save_auth

    save_auth(cfg, {"mode": "api", "token": "T", "userid": 7})
    responses = fake_api_responses()
    downloads = []

    def fake_call(self, fn, **kw):
        return responses[fn]

    def fake_download(self, item, dest, on_bytes=None):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"x")
        if on_bytes:
            on_bytes(item.size or 1)
        downloads.append(item.filename)
        return 1

    from estudijas_sync import moodle_api
    moodle_api.MoodleAPI.call = fake_call
    ApiSource.download = fake_download
    import io
    from estudijas_sync.progress import Progress
    buf = io.StringIO()
    r = syncmod.run_sync(cfg, prog=Progress(enabled=True, stream=buf))
    shown = buf.getvalue()
    assert "Nolasa estudijas" in shown and "Lejupielādē" in shown and "100%" in shown, shown
    assert r["courses"] == 1 and r["new"] == 4, r
    out = cfg.output_dir
    c = out / "Elektrotehnikas pamati"
    assert (c / "Lekcijas" / "01_L1 Omu likums.pptx").exists()
    assert (c / "Mājas darbi" / "MD materiāli" / "sagataves" / "MD1.pdf").exists()
    att = list(c.glob("Mājas darbi/MD1 — Kirhofa likumi (līdz *)/MD1_uzdevumi.pdf"))
    assert len(att) == 1, list(c.rglob("*"))
    assert (att[0].parent / "Atvērt uzdevumu estudijās.url").exists()
    old_folder = att[0].parent.name
    assert not any("video" in x for x in downloads)
    assert (c / "Laboratorijas darbi" / "LD1.pdf").exists() and downloads.count("LD1.pdf") == 1   # tikai RMCE0 3. gr.
    dg = (out / "UZDEVUMI.md").read_text(encoding="utf-8")
    top, hidden = dg.split("<details><summary>Citām grupām")[0], dg.split("<details><summary>Citām grupām")[1]
    assert "LD1 atskaite" not in top and "MD1 (1. grupai)" not in top and "LD1 atskaite" in hidden
    assert "atlase: **RMCE0, 3. grupa**" in dg
    assert "LD1 atskaite" not in (out / "termini.ics").read_text(encoding="utf-8")
    digest = (out / "UZDEVUMI.md").read_text(encoding="utf-8")
    assert "MD1 — Kirhofa likumi" in digest and "Tests 1" in digest
    md2 = (datetime.now() + timedelta(days=20)).strftime("%d.%m.")
    assert "KD" in digest and md2 in digest          # no teksta
    ics = (out / "termini.ics").read_text(encoding="utf-8")
    assert ics.count("BEGIN:VEVENT") >= 5
    assert (c / "_info" / "Paziņojumi.md").exists() and (c / "_info" / "Saites.md").exists()
    assert r["changes_text"].startswith("Pirmā sinhronizācija"), r["changes_text"]
    # otrreiz — nekas jauns
    r2 = syncmod.run_sync(cfg)
    assert r2["new"] == 0 and r2["updated"] == 0, r2
    assert r2["changes_text"] == "Nekā jauna.", r2["changes_text"]
    # izmaiņas: fails atjaunināts, jauns MD, pārcelts tests, vērtējums, jauns paziņojums
    now = int(time.time())
    responses["core_course_get_contents"][1]["modules"][0]["contents"][0]["timemodified"] = 222
    responses["mod_assign_get_assignments"]["courses"][0]["assignments"].append(
        {"id": 4, "cmid": 204, "name": "MD2 — Tevenina teorēma", "duedate": now + 9 * 86400, "intro": ""})
    q = responses["mod_quiz_get_quizzes_by_courses"]["quizzes"][0]
    q["timeclose"] += 2 * 86400
    responses["mod_forum_get_forum_discussions"]["discussions"].insert(0, {
        "name": "Lekcija pārcelta", "message": "<p>Ceturtdienas lekcija būs aud. 210.</p>",
        "created": now, "discussion": 78})
    orig_call = moodle_api.MoodleAPI.call

    def call_graded(self, fn, **kw):
        if fn == "mod_assign_get_submission_status" and kw.get("assignid") == 1:
            return {"lastattempt": {"submission": {"status": "submitted"}},
                    "feedback": {"gradefordisplay": "9 / 10"}}
        return orig_call(self, fn, **kw)
    responses["mod_assign_get_assignments"]["courses"][0]["assignments"][0]["duedate"] += 7 * 86400
    moodle_api.MoodleAPI.call = call_graded
    r3 = syncmod.run_sync(cfg)
    moved = list(c.glob("Mājas darbi/MD1 — Kirhofa likumi (līdz *)/MD1_uzdevumi.pdf"))
    assert len(moved) == 1 and moved[0].parent.name != old_folder, moved
    assert not (c / "Mājas darbi" / old_folder).exists()
    assert "MD1_uzdevumi.pdf" in (c / "_info" / "Uzdevumi un testi.md").read_text(encoding="utf-8")
    assert r3["updated"] == 1, r3
    t = r3["changes_text"]
    print(t)
    assert "MD2 — Tevenina" in t and "Tests 1" in t and "9 / 10" in t and "Lekcija pārcelta" in t, t
    log = (out / "JAUNUMI.md").read_text(encoding="utf-8")
    assert log.count("<!-- palaišana -->") == 2      # 1. palaišana + 3. (otrā bez izmaiņām netiek rakstīta)
    assert "Kopš iepriekšējās reizes" in (out / "UZDEVUMI.md").read_text(encoding="utf-8")
    moodle_api.MoodleAPI.call = fake_call
    # telefona režīms: tikai mājas darbi
    cfg2 = load_config("phone")
    cfg2.output_dir = tmp / "PHONE"
    cfg2.only_categories = ["Mājas darbi"]
    cfg2.notify = False
    save_auth(cfg2, {"mode": "api", "token": "T", "userid": 7})
    downloads.clear()
    syncmod.run_sync(cfg2)
    assert sorted(downloads) == ["MD1.pdf", "MD1_uzdevumi.pdf"], downloads   # bez program: nekas netiek atlasīts
    assert (cfg2.output_dir / "UZDEVUMI.md").exists()
    view = json.loads((cfg.data_dir / "view.json").read_text(encoding="utf-8"))
    cons = view["consult"][0]
    assert cons["teachers"][0]["name"] == "Andris Ozols" and cons["teachers"][0]["email"] == "andris.ozols@rtu.lv", cons
    assert any("14:30" in i["when"] and "Ķīpsalas iela 6A" in i["place"] for i in cons["items"]), cons["items"]
    assert cons["events"][0]["title"] == "Konsultācija pirms KD" and "Āzenes 12" in cons["events"][0]["place"]
    assert not any("Konsultācija" in d["title"] for d in view["deadlines"])
    assert (c / "_info" / "Konsultācijas un pasniedzēji.md").exists()
    print((out / "UZDEVUMI.md").read_text(encoding="utf-8")[:1500])


def test_web_login_popup_flow():
    """Pārlūka režīmā: ja neredzamā sesija beigusies, atver redzamu logu un turpina."""
    from estudijas_sync import web_source as ws
    from estudijas_sync.model import LoginRequired
    calls = []

    class Ctx:
        pages = []
        def new_page(self): return object()
        def close(self): calls.append("close")
        def cookies(self): return []
    ws.launch_context = lambda pw, cfg, headless: (calls.append("headless" if headless else "visible"), Ctx())[1]
    ws.login_window = lambda pw, cfg, t, prog: (calls.append("login_window"), (Ctx(), None, "sk"))[1]
    state = {"n": 0}

    def ensure(self):
        state["n"] += 1
        if state["n"] == 1:
            raise LoginRequired("beigusies")
        self.sesskey = "sk"
    ws.WebSource._ensure_session = ensure

    class PW:
        def stop(self): calls.append("stop")
    import playwright.sync_api as pa
    orig = pa.sync_playwright
    pa.sync_playwright = lambda: type("S", (), {"start": lambda self: PW()})()
    try:
        cfg = load_config("popup")
        with ws.WebSource(cfg, interactive=True) as src:
            assert src.sesskey == "sk"
        assert calls[:3] == ["headless", "close", "login_window"] and calls.count("headless") == 2, calls
        state["n"] = 0
        calls.clear()
        try:
            with ws.WebSource(cfg, interactive=False):
                pass
            raise AssertionError("vajadzēja LoginRequired")
        except LoginRequired:
            pass
        assert "login_window" not in calls
    finally:
        pa.sync_playwright = orig




def test_calendar_colors():
    from datetime import timedelta as td
    from estudijas_sync.gcal import COLOR_DONE, COLOR_OVERDUE, COLOR_PAST, color_for
    from estudijas_sync.model import Deadline
    now = NOW.replace(tzinfo=TZ)
    mk = lambda **k: Deadline(uid="x", course_id=1, kind=k.pop("kind", "MD"), title="t", **k)  # noqa: E731
    assert color_for(mk(due=now - td(days=3), status="iesniegts"), now) == COLOR_DONE
    assert color_for(mk(due=now + td(days=3), status="novērtēts: 9 / 10"), now) == COLOR_DONE
    assert color_for(mk(due=now - td(days=3), status="nav iesniegts"), now) == COLOR_OVERDUE
    assert color_for(mk(due=now - td(days=3), status=None, kind="Eksāmens"), now) == COLOR_PAST
    assert color_for(mk(due=now + td(days=3), status="nav iesniegts", kind="KD"), now) == "3"


def test_lock_and_migration():
    from estudijas_sync.config import migrate_data_dir, set_toml_values
    from estudijas_sync.lock import AlreadyRunning, file_lock, is_locked
    tmp = Path(tempfile.mkdtemp())
    p = tmp / "sync.lock"
    p.write_text("12345")            # vecs, pamests bloķēšanas fails — netraucē
    with file_lock(p):
        assert is_locked(p)
        try:
            with file_lock(p):
                raise AssertionError("divas slēdzenes vienlaikus")
        except AlreadyRunning:
            pass
    assert not is_locked(p)
    cfg = load_config("migr")
    set_toml_values(cfg.config_path, {(None, "output_dir"): str(tmp / "RTU")})
    cfg = load_config("migr")
    (cfg.data_dir / "auth.json").write_text("{}")
    cfg2 = migrate_data_dir(cfg)
    assert cfg2.data_dir == tmp / "RTU" / ".estudijas-sync"
    assert (cfg2.data_dir / "auth.json").exists() and (cfg2.data_dir / "config.toml").exists()
    assert load_config("migr").data_dir == cfg2.data_dir




if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("✔", name)


def test_gcal_ensure_calendar_reuses_existing(tmp_path):
    import pytest
    from googleapiclient.errors import HttpError
    from estudijas_sync import gcal
    from estudijas_sync.config import State

    class Resp(dict):
        def __init__(self, status):
            super().__init__(); self.status = status; self.reason = ""

    class Req:
        def __init__(self, fn): self.fn = fn
        def execute(self): return self.fn()

    class Svc:
        def __init__(self, get_status):
            self.get_status, self.inserted = get_status, 0
        def calendars(self): return self
        def calendarList(self): return self
        def get(self, calendarId):
            def f():
                if self.get_status:
                    raise HttpError(Resp(self.get_status), b"err")
                return {"id": calendarId}
            return Req(f)
        def list(self, pageToken=None): return Req(lambda: {"items": []})
        def insert(self, body):
            self.inserted += 1
            return Req(lambda: {"id": "new"})
        def delete(self, calendarId): return Req(lambda: None)

    class Cfg:
        google_calendar_name, timezone = "RTU estudijas", "Europe/Riga"

    st = State(tmp_path / "state.json"); st.data["gcal_calendar_id"] = "old"
    assert gcal.ensure_calendar(Svc(None), Cfg, st) == "old"
    svc = Svc(500)  # pārejoša kļūda — nedrīkst veidot jaunu kalendāru
    with pytest.raises(HttpError):
        gcal.ensure_calendar(svc, Cfg, st)
    assert svc.inserted == 0 and st.data["gcal_calendar_id"] == "old"
    svc = Svc(404)  # kalendārs izdzēsts — veido jaunu
    assert gcal.ensure_calendar(svc, Cfg, st) == "new" and svc.inserted == 1


def test_extra_courses():
    from estudijas_sync.model import Course
    from estudijas_sync.sync import add_extra_courses
    from estudijas_sync.util import course_id
    assert course_id("https://estudijas.rtu.lv/course/view.php?id=123") == 123
    assert course_id("https://estudijas.rtu.lv/course/view.php?lang=lv&id=55#s") == 55
    assert course_id(" 9 ") == 9 and course_id("https://estudijas.rtu.lv/mod/resource/view.php?id=5") is None

    class Src:
        def course_by_id(self, cid):
            if cid == 2:
                raise RuntimeError("nav pieejams")
            return Course(cid, "LAB", "Fizikas laboratorijas darbi", f"u/{cid}")

    cfg = load_config("t", Path(tempfile.mkdtemp()) / "c.toml")
    cfg.extra_courses = ["https://estudijas.rtu.lv/course/view.php?id=1", "1", "2", "slikta saite", "5"]
    warn = []
    out = add_extra_courses(Src(), [Course(5, "M", "Mehānika", "u/5")], cfg, warn)
    assert [c.id for c in out] == [5, 1, 2]
    assert out[1].fullname == "Fizikas laboratorijas darbi" and out[2].fullname == "Kurss 2"
    assert len(warn) == 1 and "slikta saite" in warn[0]


def test_gcal_one_calendar_and_only_changed_events(tmp_path):
    """Viens kalendārs (dublikāti dzēsti); nemainīti notikumi netiek aiztikti; mainīts laiks — vecais dzēsts."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from googleapiclient.errors import HttpError
    from estudijas_sync import gcal
    from estudijas_sync.config import State
    from estudijas_sync.model import Deadline

    class Resp(dict):
        def __init__(self, status):
            super().__init__(); self.status = status; self.reason = ""

    class Req:
        def __init__(self, fn): self.fn = fn
        def execute(self): return self.fn()

    class Svc:
        def __init__(self):
            self.cals = {"a": "RTU estudijas", "b": "RTU estudijas", "c": "Cits"}
            self.events_by_cal: dict = {}
            self.calls: list = []
        def calendars(self): return self
        def calendarList(self): return self
        def events(self): return Ev(self)
        def get(self, calendarId):
            def f():
                if calendarId not in self.cals:
                    raise HttpError(Resp(404), b"x")
                return {"id": calendarId}
            return Req(f)
        def list(self, pageToken=None):
            return Req(lambda: {"items": [{"id": k, "summary": v} for k, v in self.cals.items()]})
        def insert(self, body):
            def f():
                self.cals["n%d" % len(self.cals)] = body["summary"]; return {"id": "n%d" % (len(self.cals) - 1)}
            return Req(f)
        def delete(self, calendarId):
            return Req(lambda: self.cals.pop(calendarId))

    class Ev:
        def __init__(self, svc): self.svc = svc
        def _ev(self, cid): return self.svc.events_by_cal.setdefault(cid, {})
        def list(self, calendarId, pageToken=None, **kw):
            return Req(lambda: {"items": [dict(v) for v in self._ev(calendarId).values()]})
        def insert(self, calendarId, body):
            def f():
                self.svc.calls.append(("insert", body["id"])); self._ev(calendarId)[body["id"]] = body
            return Req(f)
        def update(self, calendarId, eventId, body):
            def f():
                self.svc.calls.append(("update", eventId)); self._ev(calendarId)[eventId] = {**body, "id": eventId}
            return Req(f)
        def delete(self, calendarId, eventId):
            def f():
                self.svc.calls.append(("delete", eventId)); self._ev(calendarId).pop(eventId)
            return Req(f)

    class Cfg:
        google_calendar_name, timezone, reminders_minutes = "RTU estudijas", "Europe/Riga", [60]

    tz = ZoneInfo("Europe/Riga")
    now = datetime.now(tz).replace(microsecond=0)
    a = Deadline(uid="a", course_id=1, kind="MD", title="MD1", due=now + timedelta(days=3))
    b = Deadline(uid="b", course_id=1, kind="MD", title="MD2", due=now + timedelta(days=5))
    svc = Svc()
    st = State(tmp_path / "state.json")
    assert gcal.sync(Cfg, st, [a, b], {}, now, svc=svc) == 2
    assert set(svc.cals) == {"a", "c"}  # dublikāts "b" izdzēsts, svešs kalendārs neaiztikts
    # state.json pazaudēts (piem., pārrakstīts) — joprojām tas pats kalendārs un nekas netiek mainīts
    st = State(tmp_path / "nav.json"); svc.calls.clear()
    assert gcal.sync(Cfg, st, [a, b], {}, now, svc=svc) == 0 and svc.calls == [] and set(svc.cals) == {"a", "c"}
    # MD2 laiks mainās (jauns uid, kā teksta termiņiem) — vecais dzēsts, jaunais ielikts, MD1 neaiztikts
    b2 = Deadline(uid="b2", course_id=1, kind="MD", title="MD2", due=now + timedelta(days=6))
    assert gcal.sync(Cfg, st, [a, b2], {}, now, svc=svc) == 2
    assert sorted(c[0] for c in svc.calls) == ["delete", "insert"]
    assert len(svc.events_by_cal["a"]) == 2


def test_quiz_attempt_status_from_page():
    from bs4 import BeautifulSoup
    from estudijas_sync.model import Deadline
    from estudijas_sync.web_source import quiz_attempts_status as qs
    # Moodle 4.4+: katrs mēģinājums sava tabula
    new = """<div id="region-main"><table class="generaltable quizreviewsummary">
      <tr><th>Statuss</th><td>Pabeigts</td></tr><tr><th>Sākts</th><td>3. dec. 10:00</td></tr>
      <tr><th>Pabeigts</th><td>3. dec. 10:14</td></tr><tr><th>Aizņemtais laiks</th><td>14 min. 2 sek.</td></tr>
      <tr><th>Atzīme</th><td>8,00 no 10,00 (80%)</td></tr></table></div>"""
    s = qs(BeautifulSoup(new, "html.parser"))
    assert s == "izpildīts (1 mēģ.), laiks: 14 min. 2 sek., atzīme: 8,00 no 10,00 (80%)", s
    assert Deadline("q", 1, "Tests", "T", datetime.now(), status=s).done
    # vecais Moodle: viena tabula ar kolonnām
    old = """<div id="region-main"><table class="quizattemptsummary"><thead><tr><th>Mēģinājums</th>
      <th>Statuss</th><th>Atzīme / 10,00</th></tr></thead><tbody><tr><td>1</td><td>Pabeigts Iesniegts</td>
      <td>7,00</td></tr></tbody></table></div>"""
    assert qs(BeautifulSoup(old, "html.parser")) == "izpildīts (1 mēģ.), atzīme: 7,00"
    assert qs(BeautifulSoup('<div id="region-main"><table><tr><th>Statuss</th><td>Notiek</td></tr></table></div>',
                            "html.parser")) == "sākts, nav iesniegts"
    assert qs(BeautifulSoup('<div id="region-main"><p>Nav mēģinājumu</p></div>', "html.parser")) is None


def test_quiz_done_from_gradebook_and_fallbacks():
    from bs4 import BeautifulSoup
    from estudijas_sync.web_source import parse_user_grades, quiz_attempts_status as qs, _norm
    # vērtējumu atskaite: viens tests ar saiti, viens paslēpts (bez saites), viens bez atzīmes
    html = """<table class="generaltable user-grade"><tbody>
      <tr><th class="column-itemname"><a class="gradeitemheader" href="https://x/mod/quiz/view.php?id=6745366">Tests 6.1</a></th>
          <td class="column-grade">9,00</td></tr>
      <tr><th class="column-itemname"><span class="gradeitemheader"><img class="icon" alt="Tests">Mehāniskās īpašības I</span></th>
          <td class="column-grade">7,50</td></tr>
      <tr><th class="column-itemname"><a href="https://x/mod/quiz/view.php?id=1">Tests 7.1</a></th>
          <td class="column-grade">-</td></tr></tbody></table>"""
    by_cmid, by_name = parse_user_grades(BeautifulSoup(html, "html.parser"))
    assert by_cmid == {"6745366": "9,00"}, by_cmid
    assert by_name.get(_norm("Mehāniskās īpašības I")) == "7,50" and _norm("Tests 7.1") not in by_name
    # testa lapa bez tabulas: dt/dd, teksts vai pārskata saites
    assert qs(BeautifulSoup('<div id="region-main"><dl><dt>Statuss</dt><dd>Pabeigts</dd></dl></div>',
                            "html.parser")).startswith("izpildīts")
    assert qs(BeautifulSoup('<div id="region-main"><a href="/mod/quiz/review.php?attempt=5&cmid=1">Pārskats</a></div>',
                            "html.parser")) == "izpildīts (1 mēģ.)"
    assert qs(BeautifulSoup('<div id="region-main">Jūsu galīgā atzīme šim testam ir 8,00/10,00.</div>',
                            "html.parser")) == "izpildīts"


def test_gcal_one_calendar_without_calendar_list(tmp_path):
    """Serverī (scope calendar.app.created) kalendāru saraksts nav pieejams — dublikātus atrod pēc zināmajiem ID."""
    from googleapiclient.errors import HttpError
    from estudijas_sync import gcal
    from estudijas_sync.config import State

    class Resp(dict):
        def __init__(self, status):
            super().__init__(); self.status = status; self.reason = ""

    class Req:
        def __init__(self, fn): self.fn = fn
        def execute(self): return self.fn()

    class Svc:
        def __init__(self): self.cals, self.inserted = {"a", "b"}, 0
        def calendars(self): return self
        def calendarList(self): return self
        def get(self, calendarId):
            def f():
                if calendarId not in self.cals:
                    raise HttpError(Resp(404), b"x")
                return {"id": calendarId}
            return Req(f)
        def list(self, pageToken=None):
            def f(): raise HttpError(Resp(403), b"insufficientPermissions")
            return Req(f)
        def insert(self, body):
            def f():
                self.inserted += 1; self.cals.add("n"); return {"id": "n"}
            return Req(f)
        def delete(self, calendarId): return Req(lambda: self.cals.discard(calendarId))

    class Cfg:
        google_calendar_name, timezone = "RTU estudijas", "Europe/Riga"

    svc, st = Svc(), State(tmp_path / "s.json")
    st.data["gcal_calendar_ids"] = ["gone", "a", "b"]          # saglabātais ID pazaudēts, bet zināmie paliek
    assert gcal.ensure_calendar(svc, Cfg, st) == "a" and svc.cals == {"a"} and svc.inserted == 0
    assert st.data["gcal_calendar_ids"] == ["a"]
    assert gcal.ensure_calendar(svc, Cfg, st) == "a" and svc.inserted == 0   # atkārtoti — tas pats
    svc.cals.clear()                                            # lietotājs izdzēsa — tieši viens jauns
    assert gcal.ensure_calendar(svc, Cfg, st) == "n" and svc.inserted == 1 and st.data["gcal_calendar_ids"] == ["n"]


def test_identity_year_and_filter():
    from estudijas_sync.relevance import OTHER, MINE, Matcher, detect_identity
    r = detect_identity(["RMCE0 - kurss: 1; grupa: 3", "Visi studenti"])
    assert (r["program"], r["year"], r["group"]) == ("RMCE0", "1", "3"), r
    r = detect_identity(["RMCE0 1-3"])
    assert (r["program"], r["year"], r["group"]) == ("RMCE0", "1", "3"), r
    m = Matcher.build("RMCE0", "3", [], [], year="1")
    assert m.evaluate("2.Kontroldarbs grupām:RICL0 - kurss: 1; grupa: 1, 2; RICO0 - kurss: 1; grupa: 1") == OTHER
    assert m.evaluate("KD RMCE0 - kurss: 1; grupa: 3") == MINE
    assert m.evaluate("KD RMCE0 - kurss: 2; grupa: 3") == OTHER       # cits kurss
    assert m.evaluate("KD RMCE0 - kurss: 1; grupa: 1, 2") == OTHER    # cita grupa
    assert m.evaluate("RMCE0 2-3") == OTHER and m.evaluate("RMCE0 1-3") == MINE
    assert Matcher.build("RMCE0", "3", [], []).evaluate("KD RMCE0 - kurss: 2; grupa: 3") == MINE  # kurss nav zināms


def test_web_linked_sections_and_subsections():
    """Sadaļas, kas kursa lapā ir tikai saites (Lekcija 1 → apakšsadaļa ar failiem), arī tiek nolasītas."""
    from bs4 import BeautifulSoup
    from estudijas_sync import web_source as ws
    from estudijas_sync.model import CollectResult, Course
    S = "https://e.test"

    def act(cmid, mt, name, href=None):
        return (f'<li class="activity modtype_{mt}" data-id="{cmid}"><a class="aalink" '
                f'href="{href or f"{S}/mod/{mt}/view.php?id={cmid}"}"><span class="instancename">{name}</span></a></li>')
    pages = {
        f"{S}/course/view.php?id=5": '<ul><li class="section" data-number="0" data-id="100"><h3>Vispārīgi</h3><ul>'
            + act(1, "resource", "Instrumenti") + '</ul></li>'
            + f'<li class="section" data-number="1" data-id="101"><h3><a href="{S}/course/section.php?id=101">Lekcija 1</a></h3></li>'
            + f'<li class="section" data-number="0" data-id="100"><a href="{S}/course/section.php?id=100">atkārtota</a></li></ul>',
        f"{S}/course/section.php?id=101": '<ul><li class="section" data-number="1" data-id="101"><h3>Lekcija 1</h3><ul>'
            + act(2, "resource", "Projekcijas") + act(9, "subsection", "Uzdevumi", f"{S}/mod/subsection/view.php?id=9")
            + '</ul></li></ul>',
        f"{S}/mod/subsection/view.php?id=9": '<ul><li class="section" data-number="7" data-id="107"><h3>Uzdevumi</h3><ul>'
            + act(3, "folder", "Lapas") + '</ul></li></ul>',
    }
    opened = []
    src = ws.WebSource.__new__(ws.WebSource)
    src.site = S
    src.soup = lambda u: (opened.append(u), BeautifulSoup(pages[u], "html.parser"))[1]
    src._groups = lambda *a: None
    src.grades = ({}, {})
    res = CollectResult()
    done = []
    src._activity = lambda c, sec, a, r, f: done.append((sec["name"], a["name"]))
    src._course(Course(5, "", "TG", f"{S}/course/view.php?id=5"), res)
    assert ("Vispārīgi", "Instrumenti") in done and ("Lekcija 1", "Projekcijas") in done
    assert ("Uzdevumi", "Lapas") in done, done
    assert f"{S}/course/section.php?id=100" not in opened   # jau nolasīta sadaļa netiek atvērta vēlreiz
