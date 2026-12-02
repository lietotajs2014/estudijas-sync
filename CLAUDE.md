# estudijas-sync — instrukcijas Claude

Web serviss, kas spoguļo RTU e-studijas (estudijas.rtu.lv, Moodle) termiņus, paziņojumus un failus
lietotāja panelī, Google Calendar un Google Drive. **Tikai web versija** — Android lietotne un datora
programma ir izņemtas (dec. 2026).

## Zari un vietnes — SVARĪGI

| Zars | Vietne | Image | Servera mape |
|------|--------|-------|--------------|
| `dev`  | https://dev.lodelo.de        | `ghcr.io/lietotajs2014/estudijas-sync:dev`    | `~/estudijas-dev` |
| `main` | https://estudijas.lodelo.de  | `ghcr.io/lietotajs2014/estudijas-sync:latest` | `~/estudijas` |

- `dev` ir galvenā versija (dev.lodelo.de). Ikdienas izmaiņas iet uz `dev`.
- `main` (estudijas.lodelo.de) kopš dec. 2026 ir pārrakstītā/pārdizainētā versija (ponytail + unslop):
  tās pašas funkcijas, vienkāršāks kods, jauns dizains. Uz `main` raksta tikai tad, kad lietotājs to prasa.
- "Palaid uz dev" = palaist lokāli uz `localhost` (lietotāja datorā), nevis uzlikt serverī.
- Commit ziņas latviski.

## Pirms push

```bash
pip install -r requirements-server.txt pytest
python -m pytest -q          # visiem testiem jāiet cauri, citādi CI neuzbūvē image
```

Testos neizmanto fiksētus datumus (piem. "30.11.") — tie novecojas; rēķini no `datetime.now()`.

## CI / izvietošana

- `.github/workflows/server-image.yml`: katrā push palaiž testus un uzbūvē image (`dev` → `:dev` ar
  `DEBUG_TOOLS=1`, `main` → `:latest`), plus nemainīgu `:sha-<7>` tagu atgriešanai (`IMAGE=` `.env`).
- Serveris: Ubuntu Server, Docker Compose, Cloudflare Tunnel (`--profile tunnel`). Kods nāk no image,
  serverī nekas netiek būvēts.

Atjaunināšana serverī (pēc tam, kad Actions ir zaļš):
```bash
cd ~/estudijas-dev && git pull && docker compose pull && docker compose --profile tunnel up -d   # dev
cd ~/estudijas     && git pull && docker compose pull && docker compose --profile tunnel up -d   # main
```
- `.env` izmaiņām vajag `docker compose up -d` (nevis `restart`).
- Oficiālajā `~/estudijas/.env` nedrīkst būt `IMAGE=...:dev` vai `LOGIN_DEBUG=1`.
- Žurnāli: `docker compose logs --tail 50 web worker`. DB: `docker compose exec db psql -U estudijas -d estudijas`.

Sīkāk: `DEPLOY.md`.

## Struktūra

- `estudijas_sync/` — sinhronizācijas kodols (Moodle, termiņi, ICS, Google Calendar) + panelis `web/index.html`.
- `server/` — FastAPI: `app.py` (maršruti), `panel.py` (panelis/API), `worker.py` (sinhronizē tikai pēc
  pieprasījuma — automātiskās ikdienas sinhronizācijas nav), `ms_login.py` (RTU/Microsoft pieteikšanās caur
  Playwright), `gdrive.py` (Drive — tikai atzīmētie faili + kopsavilkumi), `claude_mcp.py` (Claude savienotājs),
  `testmode.py` (`/test`), `settings.py` (env mainīgie).
- Dev-only debug: `LOGIN_DEBUG`, `LOGIN_LIVE` (Xvfb + noVNC, `deploy/start-web.sh`) — tikai `ADMIN_EMAILS`.

## Drošība

Neglabāt RTU paroles. Žetoni/sesijas šifrēti ar `ENCRYPTION_KEY` (Fernet). Google scope: `drive.file`,
`calendar.app.created`. Lietotāju piekļuve: `ALLOWED_EMAILS` + Google OAuth test users.
