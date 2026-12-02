"""Claude savienotājs (MCP, "remote connector"): Claude var izlasīt termiņus, sarakstu un failus no servera.

Adrese: <base_url>/mcp/<slepenais kods>. Kods glabājas user.mcp_secret un ir redzams tikai
iestatījumos; kas to zina, redz lietotāja failus (tāpat kā kalendāra saite — termiņus).
claude.ai → Settings → Connectors → Add custom connector → ielīmē adresi.

Protokols: MCP "Streamable HTTP" bez stāvokļa — katrs POST ir JSON-RPC pieprasījums, atbilde ir JSON.
"""
from __future__ import annotations

import base64
import logging
import re
import secrets
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from fastapi import APIRouter, Body, Depends
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .db import User, get_db
from .runner import build_config, load_view, user_dir
from .settings import settings

log = logging.getLogger(__name__)
router = APIRouter()

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 60_000          # rakstzīmes vienā read_file atbildē
MAX_INLINE = 4 * 2**20     # attēli / PDF kā pielikums
MAX_LIST = 400

TEXT_EXT = {".md", ".txt", ".csv", ".ics", ".json", ".html", ".htm", ".xml", ".py", ".m", ".c", ".cpp", ".java", ".tex"}
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}

INSTRUCTIONS = (
    "RTU e-studiju (estudijas.rtu.lv) dati šim studentam: termiņi, jaunumi, kursu paziņojumi un visi kursu faili, "
    "ko serveris lejupielādē, kad lietotājs web lapā nospiež sinhronizēt (automātiskas sinhronizācijas nav — "
    "ja dati var būt novecojuši, skaties 'Pēdējā sinhronizācija' get_overview un pasaki to lietotājam). Sāc ar get_overview (kas jādara un kas jauns), tad list_files un read_file. "
    "Failus Google Drive liek tikai tad, ja lietotājs to lūdz (send_to_drive)."
)

TOOLS = [
    {
        "name": "get_overview",
        "description": "Kopsavilkums: gaidāmie termiņi (MD, KD, testi, eksāmeni) ar statusu, kas jauns kopš pēdējās "
                       "sinhronizācijas, pēdējās sinhronizācijas laiks. Markdown (latviski).",
        "inputSchema": {"type": "object", "properties": {
            "history": {"type": "boolean", "description": "Arī visa izmaiņu vēsture (JAUNUMI.md)."}}},
    },
    {
        "name": "list_files",
        "description": "Serverī esošie faili (relatīvais ceļš, izmērs). Ceļš ir <kurss>/<kategorija>/<fails>; "
                       "<kurss>/_info/*.md ir uzdevumu apraksti, paziņojumi, kursa saturs, saites. "
                       "Filtrē ar course/query (daļa no ceļa, bez reģistra).",
        "inputSchema": {"type": "object", "properties": {
            "course": {"type": "string", "description": "Kursa nosaukuma daļa, piem. 'Fizika'."},
            "query": {"type": "string", "description": "Jebkura ceļa/faila nosaukuma daļa, piem. 'Lekcijas' vai 'MD2'."}}},
    },
    {
        "name": "read_file",
        "description": "Nolasa failu no list_files. PDF, DOCX, PPTX, XLSX un teksta failiem atgriež tekstu (garus failus "
                       "pa daļām: offset). Attēliem un PDF ar raw=true atgriež pašu failu.",
        "inputSchema": {"type": "object", "required": ["path"], "properties": {
            "path": {"type": "string"},
            "offset": {"type": "integer", "description": "No kuras rakstzīmes turpināt (ja iepriekš teksts bija nogriezts)."},
            "raw": {"type": "boolean", "description": "Atgriezt oriģinālo failu (attēli, PDF līdz 4 MB), nevis tekstu."}}},
    },
    {
        "name": "send_to_drive",
        "description": "Ieliek norādītos failus lietotāja Google Drive mapē 'RTU estudijas' (un turpmāk atjaunina). "
                       "Lieto tikai tad, ja lietotājs to lūdz.",
        "inputSchema": {"type": "object", "required": ["paths"], "properties": {
            "paths": {"type": "array", "items": {"type": "string"}}}},
    },
]


# ---------------------------------------------------------------- slepenais kods

def get_secret(user: User, db: Session | None = None, create: bool = True) -> str:
    """Viens kods kontam: ja vēl nav, ieraksta atomiski (UPDATE ... WHERE mcp_secret IS NULL), tāpēc divas
    ierīces vienlaikus saņem to pašu kodu. Vecais kods no prefs tiek pārnests, lai esošās saites strādā."""
    if user.mcp_secret or not create or db is None:
        return user.mcp_secret or ""
    cand = (user.prefs or {}).get("mcp_secret") or secrets.token_urlsafe(32)
    db.execute(update(User).where(User.id == user.id, User.mcp_secret.is_(None)).values(mcp_secret=cand))
    db.commit()
    db.refresh(user)
    return user.mcp_secret or ""


def reset_secret(user: User) -> None:
    user.mcp_secret = secrets.token_urlsafe(32)


def connector_url(user: User, db: Session | None = None) -> str:
    return f"{settings.base_url}/mcp/{get_secret(user, db)}"


def _user_for(secret: str, db: Session) -> User | None:
    if len(secret) < 20:
        return None
    user = db.scalar(select(User).where(User.mcp_secret == secret))
    if user is None:   # vecā vieta (prefs), kamēr kods vēl nav pārnests kolonnā
        user = next((u for u in db.scalars(select(User).where(User.mcp_secret.is_(None)))
                     if secrets.compare_digest((u.prefs or {}).get("mcp_secret") or "", secret)), None)
    return user if user and user.allowed else None


# ---------------------------------------------------------------- faili

def _safe(base: Path, rel: str) -> Path:
    base = base.resolve()
    target = (base / rel.strip().lstrip("/")).resolve()
    if base not in target.parents or any(part.startswith(".") for part in target.relative_to(base).parts):
        raise ValueError("Nederīgs ceļš.")
    if not target.is_file():
        raise ValueError(f"Fails nav atrasts serverī: {rel}. Izmanto list_files.")
    return target


def _walk(base: Path) -> list[Path]:
    if not base.exists():
        return []
    out = []
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base)
        if p.is_file() and not any(part.startswith(".") for part in rel.parts) and p.suffix != ".url":
            out.append(p)
    return out


def _size(n: int) -> str:
    return f"{n / 2**20:.1f} MB" if n >= 2**20 else f"{max(1, n // 1024)} KB"


def _xml_text(data: bytes, para_tags: tuple[str, ...]) -> str:
    root = ElementTree.fromstring(data)
    lines, cur = [], []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "t" and el.text:
            cur.append(el.text)
        elif tag in ("tab",):
            cur.append("\t")
        if tag in para_tags and cur:
            lines.append("".join(cur))
            cur = []
    if cur:
        lines.append("".join(cur))
    return "\n".join(lines)


def _office_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if path.suffix.lower() == ".docx":
            return _xml_text(z.read("word/document.xml"), ("p",))
        if path.suffix.lower() == ".pptx":
            slides = sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                            key=lambda n: int(re.findall(r"\d+", n)[-1]))
            return "\n\n".join(f"--- Slaids {i} ---\n{_xml_text(z.read(n), ('p',))}" for i, n in enumerate(slides, 1))
        if path.suffix.lower() == ".xlsx":
            shared = []
            if "xl/sharedStrings.xml" in names:
                shared = [_xml_text(ElementTree.tostring(si), ()) for si in
                          ElementTree.fromstring(z.read("xl/sharedStrings.xml"))]
            out = []
            for n in sorted(n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n)):
                out.append(f"--- {n.rsplit('/', 1)[-1]} ---")
                for row in ElementTree.fromstring(z.read(n)).iter():
                    if row.tag.endswith("}row"):
                        cells = []
                        for c in row:
                            v = next((x.text for x in c if x.tag.endswith("}v")), None) or ""
                            if c.get("t") == "s" and v.isdigit() and int(v) < len(shared):
                                v = shared[int(v)]
                            cells.append(v)
                        out.append("\t".join(cells))
            return "\n".join(out)
    return ""


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_EXT:
        return path.read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        return "\n\n".join(f"--- Lapa {i} ---\n{(pg.extract_text() or '').strip()}" for i, pg in enumerate(reader.pages, 1))
    if ext in (".docx", ".pptx", ".xlsx"):
        return _office_text(path)
    raise ValueError(f"Faila tipu {ext or '(bez paplašinājuma)'} nevar pārvērst tekstā.")


# ---------------------------------------------------------------- rīki

def _text(s: str) -> dict:
    return {"type": "text", "text": s}


def tool_get_overview(user: User, args: dict) -> list[dict]:
    base = user_dir(user.id)
    parts = []
    last = user.last_sync.isoformat(timespec="minutes") if user.last_sync else "vēl nav bijusi"
    parts.append(f"Pēdējā sinhronizācija: {last}" + (f"\nKļūda: {user.last_error}" if user.last_error else ""))
    for name in ("UZDEVUMI.md",) + (("JAUNUMI.md",) if args.get("history") else ()):
        p = base / name
        parts.append(p.read_text(encoding="utf-8", errors="replace") if p.exists() else f"({name} vēl nav — sinhronizē.)")
    return [_text("\n\n".join(parts)[:MAX_TEXT * 2])]


def tool_list_files(user: User, args: dict) -> list[dict]:
    base = user_dir(user.id)
    course = (args.get("course") or "").casefold()
    query = (args.get("query") or "").casefold()
    rows = []
    for p in _walk(base):
        rel = p.relative_to(base).as_posix()
        top = rel.split("/", 1)[0].casefold()
        if (course and course not in top) or (query and query not in rel.casefold()):
            continue
        rows.append(f"{rel}\t{_size(p.stat().st_size)}")
    if not rows:
        missing = ""
        view = load_view(user.id) or {}
        if view.get("files"):
            missing = " Estudijās faili ir, bet serverī vēl nav lejupielādēti — palaid sinhronizāciju."
        return [_text("Nekas netika atrasts." + missing)]
    more = f"\n… un vēl {len(rows) - MAX_LIST}. Sašaurini ar course/query." if len(rows) > MAX_LIST else ""
    return [_text(f"{len(rows)} faili (ceļš\tizmērs):\n" + "\n".join(rows[:MAX_LIST]) + more)]


def tool_read_file(user: User, args: dict) -> list[dict]:
    path = _safe(user_dir(user.id), str(args.get("path") or ""))
    ext = path.suffix.lower()
    size = path.stat().st_size
    if ext in IMAGE_MIME or (args.get("raw") and ext == ".pdf"):
        if size > MAX_INLINE:
            raise ValueError(f"Fails ir par lielu ({_size(size)}), lai to atgrieztu tieši. Lieto bez raw, lai iegūtu tekstu.")
        data = base64.b64encode(path.read_bytes()).decode()
        if ext in IMAGE_MIME:
            return [{"type": "image", "data": data, "mimeType": IMAGE_MIME[ext]}]
        return [{"type": "resource", "resource": {"uri": f"estudijas:///{path.name}", "mimeType": "application/pdf",
                                                  "blob": data}}]
    text = extract_text(path)
    offset = max(0, int(args.get("offset") or 0))
    chunk = text[offset:offset + MAX_TEXT]
    head = f"{path.name} ({_size(size)}), rakstzīmes {offset}–{offset + len(chunk)} no {len(text)}\n\n"
    tail = ""
    if offset + len(chunk) < len(text):
        tail = f"\n\n[… turpinājums: read_file ar offset={offset + len(chunk)}]"
    if ext == ".pdf" and len(text.replace("--- Lapa", "").strip()) < 50 * max(1, text.count("--- Lapa")) and size <= MAX_INLINE:
        tail += "\n\n[PDF gandrīz bez teksta (skenēts?). Mēģini read_file ar raw=true.]"
    return [_text(head + chunk + tail)]


def tool_send_to_drive(user: User, args: dict, db: Session) -> list[dict]:
    from estudijas_sync.config import State

    from .gdrive import mirror
    from .google_oauth import DRIVE_SCOPE
    from .gdrive import has_scope

    if not (user.google and has_scope(user, DRIVE_SCOPE)):
        raise ValueError("Google Drive nav pieslēgts. Lietotājam jāpieslēdz Google lapas iestatījumos.")
    paths = [str(p).strip().lstrip("/") for p in (args.get("paths") or []) if str(p).strip()][:50]
    if not paths:
        raise ValueError("Norādi vismaz vienu ceļu no list_files.")
    cfg = build_config(user)
    state = State(cfg.data_dir / "state.json")
    by_path = {e.get("path"): e for e in state.files.values() if e.get("path")}
    marked, missing = [], []
    for rel in paths:
        _safe(cfg.output_dir, rel)
        e = by_path.get(rel)
        if e is None:
            missing.append(rel)
            continue
        e["manual"] = True
        marked.append(rel)
    state.save()
    if not user.drive_enabled:
        user.drive_enabled = True
        db.commit()
    n = mirror(user, cfg) if marked else 0
    msg = f"Drive mapē 'RTU estudijas': {len(marked)} faili atzīmēti, augšupielādēti/atjaunināti {n}."
    if missing:
        msg += " Nav e-studiju failu saraksta (piem., _info kopsavilkumi tiek likti Drive automātiski): " + ", ".join(missing)
    return [_text(msg)]


def call_tool(name: str, args: dict, user: User, db: Session) -> dict:
    try:
        if name == "get_overview":
            content = tool_get_overview(user, args)
        elif name == "list_files":
            content = tool_list_files(user, args)
        elif name == "read_file":
            content = tool_read_file(user, args)
        elif name == "send_to_drive":
            content = tool_send_to_drive(user, args, db)
        else:
            return {"content": [_text(f"Nezināms rīks: {name}")], "isError": True}
        return {"content": content, "isError": False}
    except ValueError as e:
        return {"content": [_text(str(e))], "isError": True}
    except Exception as e:  # noqa: BLE001
        log.exception("MCP %s (user %s)", name, user.id)
        return {"content": [_text(f"Kļūda: {e}")], "isError": True}


# ---------------------------------------------------------------- JSON-RPC

def _handle(msg: dict, user: User, db: Session) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:          # paziņojums (piem., notifications/initialized) — atbilde nav vajadzīga
        return None
    if method == "initialize":
        want = params.get("protocolVersion")
        result = {"protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                  "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": "estudijas-sync", "version": "1.0"},
                  "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        result = call_tool(str(params.get("name") or ""), params.get("arguments") or {}, user, db)
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


@router.post("/mcp/{secret}")
def mcp_post(secret: str, body: Any = Body(None), db: Session = Depends(get_db)):
    user = _user_for(secret, db)
    if not user:
        return JSONResponse({"error": "not found"}, 404)
    if not isinstance(body, (dict, list)):
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
    msgs = body if isinstance(body, list) else [body]
    out = [r for m in msgs if isinstance(m, dict) for r in [_handle(m, user, db)] if r is not None]
    if not out:
        return Response(status_code=202)
    return JSONResponse(out if isinstance(body, list) else out[0])


@router.get("/mcp/{secret}")
@router.delete("/mcp/{secret}")
def mcp_other(secret: str):
    # SSE straume un sesijas nav vajadzīgas (bez stāvokļa)
    return Response(status_code=405, headers={"Allow": "POST"})
