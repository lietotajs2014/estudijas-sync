"""Fona sinhronizācija: python -m server.worker

Automātiskās (ikdienas) sinhronizācijas nav — sinhronizē tikai pēc lietotāja pieprasījuma:
- ik pa 3 s pārbauda, vai kāds nav nospiedis "Sinhronizēt tagad" vai atzīmējis failus lejupielādei.
Viens process, lietotāji pa vienam — lai nepārslogotu e-studijas un drauga datoru.
"""
from __future__ import annotations

import logging
import signal
import time

from sqlalchemy import select

from .db import MoodleLink, SessionLocal, User, init_db
from .runner import FileProgress, download_for_user, sync_user

log = logging.getLogger("worker")
_stop = False


def _handle_stop(*_):
    global _stop
    _stop = True


def run_one(user_id: int) -> None:
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user:
            return
        user.sync_requested = False
        db.commit()
        fp = FileProgress(user_id, "Sinhronizācija")
        try:
            res = sync_user(db, user, prog=fp.prog)
            log.info("user %s: %s kursi, %s termiņi", user.id, res.get("courses"), res.get("deadlines"))
            fp.done(True, res.get("changes_text") or "Gatavs.")
        except Exception as e:
            log.exception("user %s sinhronizācija neizdevās", user_id)
            db.rollback()
            user = db.get(User, user_id)
            if user and not user.last_error:
                user.last_error = str(e)[:2000]
                db.commit()
            fp.done(False, (user.last_error if user else None) or str(e))


def download_one(user_id: int) -> None:
    with SessionLocal() as db:
        user = db.get(User, user_id)
        if not user:
            return
        keys = [str(k) for k in (user.download_requested or [])][:2000]
        user.download_requested = None
        db.commit()
        if not keys:
            return
        fp = FileProgress(user_id, "Lejupielāde")
        try:
            r = download_for_user(db, user, keys, prog=fp.prog)
            msg = f"Lejupielādēti {len(r['done'])} faili."
            if r.get("drive_uploaded"):
                msg += f" Uz Google Drive: {r['drive_uploaded']}."
            if r["errors"]:
                msg += f" Neizdevās {len(r['errors'])}: " + "; ".join(r["errors"][:5])
            for w in r.get("warnings") or []:
                msg += f"\n{w}"
            fp.done(not r["errors"] or bool(r["done"]), msg)
        except Exception as e:
            log.exception("user %s lejupielāde neizdevās", user_id)
            db.rollback()
            fp.done(False, str(e)[:2000])


def linked_user_ids(only_requested: bool = False) -> list[int]:
    with SessionLocal() as db:
        q = select(User.id).join(MoodleLink).where(MoodleLink.valid.is_(True))
        if only_requested:
            q = q.where(User.sync_requested.is_(True))
        return list(db.scalars(q.order_by(User.id)))


def download_user_ids() -> list[int]:
    with SessionLocal() as db:
        q = select(User.id, User.download_requested).join(MoodleLink).where(MoodleLink.valid.is_(True))
        return [uid for uid, req in db.execute(q.order_by(User.id)) if req]


def clear_stale_jobs() -> None:
    """Worker ir viens, tāpēc startā neviens darbs nevar notikt — pārtrauktie (restarts darba vidū) citādi
    bloķētu pogu "Sinhronizēt" līdz 2 h."""
    import json
    from datetime import datetime, timezone
    from .runner import _write_json
    from .settings import settings
    for f in (settings.data_dir / "users").glob("*/.estudijas-sync/job.json"):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            if not data.get("job"):
                continue
            data["last_job"] = {**data["job"], "ok": False, "message": "Pārtraukts (serveris restartēts) — sinhronizē vēlreiz.",
                                "finished": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            data["job"] = None
            _write_json(f, data)
            log.info("Notīrīts pārtraukts darbs: %s", f)
        except (OSError, ValueError) as e:
            log.warning("%s: %s", f, e)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    init_db()
    clear_stale_jobs()
    log.info("Worker palaists (sinhronizē tikai pēc pieprasījuma)")
    while not _stop:
        for uid in download_user_ids():   # atzīmētie faili — ātri, tāpēc pirms sinhronizācijām
            if _stop:
                break
            download_one(uid)
        for uid in linked_user_ids(only_requested=True):
            if _stop:
                break
            run_one(uid)
        for _ in range(3):
            if _stop:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
