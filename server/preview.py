"""Office failu (docx, pptx, xlsx, …) priekšskatījums lapas skatītājā: serveris tos pārvērš PDF ar LibreOffice.

Rezultāts glabājas <lietotāja mape>/.estudijas-sync/preview/, tāpēc katru failu pārvērš tikai vienreiz
(no jauna — ja fails mainījies). Vienlaikus notiek ne vairāk kā viena pārvēršana, ar laika limitu.
Ja LibreOffice nav uzstādīts (piem., lokāli), skatītājs piedāvā failu saglabāt vai atvērt Drive.
"""
from __future__ import annotations

import hashlib
import logging
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

log = logging.getLogger(__name__)

OFFICE_EXT = {".doc", ".docx", ".odt", ".rtf", ".ppt", ".pptx", ".pps", ".ppsx", ".odp", ".xls", ".xlsx", ".ods"}
MAX_BYTES = 80 * 2**20
TIMEOUT_S = 150
_lock = threading.Semaphore(1)


class PreviewError(Exception):
    pass


def soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def can_preview(src: Path) -> bool:
    return src.suffix.lower() in OFFICE_EXT


def to_pdf(src: Path, cache_dir: Path) -> Path:
    """Atgriež PDF ceļu (no kešatmiņas vai tikko pārvērstu)."""
    if not can_preview(src):
        raise PreviewError("Šim faila tipam priekšskatījums nav vajadzīgs.")
    st = src.stat()
    if st.st_size > MAX_BYTES:
        raise PreviewError("Fails ir pārāk liels priekšskatījumam. Saglabā to ierīcē.")
    exe = soffice()
    if not exe:
        raise PreviewError("Serverī nav LibreOffice, tāpēc šo failu nevar parādīt lapā. Saglabā to vai liec Google Drive.")
    key = hashlib.sha256(f"{src.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:32]
    out = cache_dir / f"{key}.pdf"
    if out.is_file():
        return out
    cache_dir.mkdir(parents=True, exist_ok=True)
    if not _lock.acquire(timeout=TIMEOUT_S):
        raise PreviewError("Serveris šobrīd sagatavo citu priekšskatījumu. Mēģini pēc brīža.")
    try:
        if out.is_file():           # kamēr gaidījām, to jau izveidoja cits pieprasījums
            return out
        with tempfile.TemporaryDirectory(prefix="prev-") as tmp:
            tmpd = Path(tmp)
            inp = tmpd / ("in" + src.suffix.lower())     # vienkāršs nosaukums: bez atstarpēm un garumzīmēm
            shutil.copyfile(src, inp)
            cmd = [exe, "--headless", "--norestore", "--nolockcheck", "--nodefault",
                   f"-env:UserInstallation=file://{tmpd / 'profile'}",
                   "--convert-to", "pdf", "--outdir", str(tmpd / "out"), str(inp)]
            try:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=TIMEOUT_S, check=False,
                               env={"HOME": tmp, "PATH": "/usr/bin:/bin:/usr/local/bin"})
            except subprocess.TimeoutExpired as e:
                raise PreviewError("Faila sagatavošana priekšskatījumam aizņēma pārāk ilgu laiku.") from e
            res = tmpd / "out" / "in.pdf"
            if not res.is_file() or res.stat().st_size == 0:
                raise PreviewError("Šo failu neizdevās sagatavot priekšskatījumam. Saglabā to ierīcē.")
            shutil.move(str(res), out)
        _trim(cache_dir)        # kešatmiņa neaug bezgalīgi
        return out
    finally:
        _lock.release()


def _trim(cache_dir: Path, keep_bytes: int = 1500 * 2**20) -> None:
    files = sorted(cache_dir.glob("*.pdf"), key=lambda p: p.stat().st_atime, reverse=True)
    total = 0
    for p in files:
        total += p.stat().st_size
        if total > keep_bytes:
            p.unlink(missing_ok=True)
