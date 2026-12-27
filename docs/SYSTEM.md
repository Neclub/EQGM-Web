# EQGM Web — System Documentation

**Product:** EQ Gear Management (EQGM) Web  
**Version source:** `src/inventory_parser/__init__.py` (`__version__`)  
**Repo:** separate from the Windows desktop app ([Neclub/EQ-Gear-Management](https://github.com/Neclub/EQ-Gear-Management))  
**License:** Apache License 2.0

This document describes how the web service is structured, how a report is produced, and how deployment and caching work. For day-to-day run/deploy steps, see the root [README](../README.md).

---

## 1. Purpose

EQGM Web is a browser-facing service that:

1. Accepts EverQuest `/outputfile` dumps (`.txt`): inventory, MissingSpells, Achievements.
2. Parses and correlates those files into a multi-character “team” view.
3. Optionally enriches gear with catalogs from **EQ Resource** and **Raidloot** (aug recommendations, raid BiS, item inspect, icons).
4. Writes a **self-contained interactive HTML** team report and returns it as a download.

There are **no user accounts**. State is session-scoped, temporary, and rate-limited for a public free-tier host.

---

## 2. High-level architecture

```mermaid
flowchart TB
  browser["Browser UI<br/>web/"]
  api["FastAPI<br/>app/main.py"]
  jobs["JobStore<br/>app/jobs.py"]
  engine["inventory_parser<br/>src/"]
  cache["Repo cache/<br/>EQGM_APPDATA"]
  eqr["EQ Resource / Raidloot<br/>HTTPS only"]
  tmp["Temp dirs<br/>sessions + jobs"]

  browser -->|"REST + X-EQGM-Session"| api
  api --> jobs
  api --> engine
  jobs --> tmp
  engine --> cache
  engine -->|"cache miss"| eqr
  engine -->|"write_team_html"| tmp
  api -->|"FileResponse HTML"| browser
```

| Layer | Location | Role |
|--------|----------|------|
| UI | `web/` | Static HTML/CSS/JS served by FastAPI |
| HTTP API | `app/` | Sessions, uploads, generate jobs, downloads, limits |
| Domain engine | `src/inventory_parser/` | Parse EQ dumps, build reports, fetch/cache catalogs |
| Baked catalogs | `cache/` | Committed JSON + item icons used as live AppData |
| Ops scripts | `scripts/` | Local cache warmer; smoke test |

The web app reuses the same `inventory_parser` engine family as the desktop product. The web surface only exposes **HTML** download (not Excel), with public-safe caps in `app/limits.py`.

---

## 3. Repository layout

```
EQGM_Web/
├── app/                    # FastAPI service
│   ├── main.py             # Routes, generate orchestration
│   ├── jobs.py             # In-memory sessions/jobs + TTL + rate limits
│   ├── limits.py           # Free-tier caps
│   └── cache_seed.py       # Points EQGM_APPDATA at cache/
├── web/                    # Browser UI (static)
│   ├── index.html          # Landing / setup shell
│   ├── setup.html          # Setup markup fragment/page
│   ├── setup.js            # UI logic, API client, generate polling
│   ├── shared.css
│   ├── themes.css
│   └── class_visuals.js
├── src/inventory_parser/   # Core engine (PYTHONPATH includes src)
│   ├── parser.py           # Inventory dump parsing
│   ├── export_bundle.py    # Assembles all report sections
│   ├── html_export.py      # Serializes ExportBundle → HTML
│   ├── data/               # Packaged JSON + team_report.html template
│   ├── raid_bis/           # Raid best-in-slot
│   ├── slot2_augs/         # Type 7 / slot-2 style augs
│   ├── type5_augs/
│   ├── type18_augs/
│   └── http_fetch.py       # Allowlisted HTTPS client
├── cache/                  # Live catalog store (also committed to git)
├── scripts/
│   ├── warm_eqresource_cache.py
│   └── smoke_test.py
├── render.yaml             # Render Blueprint
├── requirements.txt
├── runtime.txt             # Python version for Render
└── pyproject.toml
```

**Import path:** process starts with `PYTHONPATH=.:src` so both `app` and `inventory_parser` import cleanly.

---

## 4. Runtime configuration

| Variable | Purpose | Typical value |
|----------|---------|----------------|
| `PYTHONPATH` | Make `app` and `inventory_parser` importable | `.:src` (Render) / `.;src` (Windows local) |
| `EQGM_APPDATA` | Directory for catalog JSON, icons, settings | `cache` (relative → repo `cache/`) |
| `EQGM_CACHE_SEED` | Fallback root if `EQGM_APPDATA` unset | `cache` |
| `$PORT` | HTTP listen port (Render) | set by host |

`app/cache_seed.configure_cache_dir()` runs at import and on startup. It resolves a relative `EQGM_APPDATA` against the project root and sets the env var to an absolute path. **There is no copy from a seed tree** — `cache/` is the live store.

Temp runtime data (uploads and generated HTML) lives under:

```text
{tempdir}/eqgm-web/sessions/{sessionId}/
{tempdir}/eqgm-web/jobs/{jobId}/
```

(`JobStore` root = `tempfile.gettempdir() / "eqgm-web"`.)

---

## 5. Frontend (`web/`)

### 5.1 Pages and assets

- `index.html` — primary UI shell (roster, Gear up to, Gear options, generate).
- `setup.js` — all client behavior: session header, upload, roster, prefs, generate + poll, download.
- Styles: `shared.css`, `themes.css`; class icons: `class_visuals.js`.

Static files are mounted **last** at `/` via Starlette `StaticFiles(..., html=True)`. API routes under `/api/*` are registered first and take precedence.

### 5.2 Session header

Almost all mutating API calls send:

```http
X-EQGM-Session: <uuid hex>
```

Created via `POST /api/session` or implicitly on first `POST /api/upload`.

### 5.3 Client generate flow

1. User uploads `.txt` files → `POST /api/upload`.
2. UI builds roster via `POST /api/roster` (and related helpers).
3. User clicks Generate → `POST /api/generate` with selected paths + options.
4. Response returns `jobId`; client polls `GET /api/jobs/{jobId}`.
5. On `status: done`, client downloads `GET /api/jobs/{jobId}/download/html`.
6. Server deletes the job output after the download completes (`BackgroundTask`).

---

## 6. HTTP API (`app/main.py`)

### 6.1 Health and metadata

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/health` | `{ ok, version }` |
| POST | `/api/session` | New session id |
| GET | `/api/version` | Version, logo data URI, product links |
| GET | `/api/prefs` | Expansion dropdown, default target, themes |
| GET | `/api/class-weights` | Default aug weight map for a class/profile |

### 6.2 Uploads and roster

| Method | Path | Notes |
|--------|------|--------|
| POST | `/api/upload` | Multipart `.txt` only; creates session if needed |
| POST | `/api/split-paths` | Classify inventory / spells / achievements |
| POST | `/api/roster` | Character choices discovered from upload dir |
| POST | `/api/roster/order` | Persist column order preference |
| POST | `/api/roster/paths-for-removal` | Paths to drop when removing a character |
| POST | `/api/spell-bindings` | Persona / MissingSpells binding info |
| POST | `/api/achievement-info` | Achievement file summary |

### 6.3 Theme / tier colors

| Method | Path | Notes |
|--------|------|--------|
| GET | `/api/tier-legend` | Legend entries for gear T-levels (`target_expansion`, `gear_mode`) |
| POST | `/api/tier-color` | Save a tier color override |
| POST | `/api/tier-colors/reset` | Clear custom tier colors |

### 6.4 Generate and download

| Method | Path | Notes |
|--------|------|--------|
| POST | `/api/generate` | Starts background job; returns `jobId` |
| GET | `/api/jobs/{job_id}` | Status, progress, result/error |
| GET | `/api/jobs/{job_id}/download/html` | Attachment; job dir deleted after send |
| POST | `/api/clear-cache` | **No-op on public instance** (`skipped: true`) |

### 6.5 Generate request body (conceptual)

`GenerateBody` includes:

- `paths` — absolute paths under the session upload dir (server validates containment).
- Feature flags: `includeSpells`, `includeAchievements`, `includeSlot2`, `includeType5`, `includeType18`, `includeRaidBis`, `includeAnniversary`.
- `slotFilter`: `all` | `visible` | `non_visible`.
- `targetExpansion`, `gearMode` (`raid` | `group` | `f2p`), optional `advancedWeights` / `sessionWeights`.
- Optional `characterColumnOrder`, `tierColors`.

At least one `*-Inventory.txt` is required. Character count is capped (`MAX_CHARACTERS`).

---

## 7. Sessions, jobs, and limits

### 7.1 JobStore (`app/jobs.py`)

In-memory store (single process; **must use `--workers 1`**):

- **Session:** upload directory + path list; TTL refreshed on use.
- **Job:** status `queued` → `running` → `done` | `error`; progress dict; optional HTML name; output dir.

Cleanup:

- Sessions idle longer than `SESSION_TTL_SECONDS` → upload dir removed.
- Jobs older than `JOB_TTL_SECONDS` → output dir removed.
- New generate for a session **drops prior jobs** for that session (one active report set).
- Failed jobs drop their temp dir immediately; successful downloads drop after response.

### 7.2 Caps (`app/limits.py`)

| Cap | Value |
|-----|--------|
| Max upload files | 80 |
| Max bytes per file | 2 MB |
| Max total upload bytes | 40 MB |
| Allowed suffixes | `.txt` only |
| Max characters per generate | 20 |
| Session TTL | 30 minutes |
| Job TTL | 15 minutes |
| Generate timeout constant | 10 minutes in `limits.py`; not enforced (job TTL is the real cutoff) |
| Global concurrent generates | 1 (non-blocking lock) |
| Per-IP cooldown | 30 seconds |
| Per-IP generates / hour | 20 |

Rate-limit failures return HTTP **429**.

### 7.3 Concurrency model

Generate work runs in a **daemon thread**. A process-wide lock ensures only one generate runs at a time (fits Render free-tier RAM). After work finishes, `release_export_memory()` runs `gc.collect()`.

---

## 8. Report pipeline (engine)

### 8.1 Orchestration

`POST /api/generate` → `_generate_impl` → `build_export_bundle(...)` → `write_team_html(...)`.

`ExportBundle` (`export_bundle.py`) holds:

| Field | Content |
|-------|---------|
| `team` | Parsed gear / inventory team report |
| `spell_report` / `missing_useful_report` | Spells / useful spells |
| `achievement_report` | Quests, raids, hunters, slayer, tradeskills, etc. |
| `unmade_entries` | Unmade gear checklist (includes Recommended Container when mapped) |
| `rune_inventory_report` | Spell runes in bags |
| `slot2` / `type5` / `type18` | Aug recommendation exports |
| `raid_bis` | Raid / Group / F2P BiS comparison |
| `item_inspect` | Item card / inspect payload (web enables this) |
| `target_expansion` | Caps and coloring context |
| `gear_mode` | BiS catalog: Raid, Group, or F2P |
| `warnings` | Non-fatal messages for the UI |

Expansion capping (`expansion_cap.py`) trims reports so older “gear up to” targets do not show post-target content.

### 8.2 Typical build order (simplified)

```mermaid
sequenceDiagram
  participant API as app.main
  participant Bundle as export_bundle
  participant Parse as parser/team_report
  participant Net as http_fetch/cache
  participant HTML as html_export

  API->>Bundle: build_export_bundle(paths, flags)
  Bundle->>Parse: build_team_report(inventories)
  Bundle->>Net: resolve classes / gear tiers
  Bundle->>Bundle: spells, achievements, unmade, runes
  Bundle->>Net: slot2 / type5 / type18 / raid_bis / inspect
  Bundle-->>API: ExportBundle
  API->>HTML: write_team_html(bundle, path)
  HTML-->>API: HTML Path
```

Progress callbacks (`report_progress`) update `job.progress` for the polling UI.

### 8.3 HTML output

`html_export.write_team_html` embeds serialized JSON into the packaged template `src/inventory_parser/data/team_report.html` (plus themes/assets). The result is a **standalone** HTML file the user opens offline.

Desktop-oriented Excel writers exist in the engine (`excel_export.py`, etc.) but the web API only exposes HTML.

### 8.4 Engine package map

| Package / module | Responsibility |
|------------------|----------------|
| `parser.py`, `items.py`, `slots.py` | Inventory dump model, slots, equipped items |
| `team_report.py` | Multi-character gear matrix |
| `missing_spells.py`, `spell_*`, `useful_spells.py` | Spell dump parsing and reports |
| `achievement_*` | Achievement dump parsing and tabs |
| `unmade_gear.py`, `unmade_containers.py`, `gear_sets.py`, `gear_tiers.py` | Unmade gear / recommended containers / set / T-level logic |
| `gear_mode.py` | Raid / Group / F2P BiS catalog selection |
| `slot2_augs/` | Type-7 style aug compare, weights, EQ Resource search, Raidloot |
| `type5_augs/` | Type 5 (e.g. Vanquisher) augs |
| `type18_augs/` | Type 18/19 style augs |
| `raid_bis/` | Raid/Group/F2P BiS catalogs, compare, icons, vendor |
| `item_inspect.py` | Item detail cards for HTML |
| `target_expansion.py` | Gear-up-to dropdown and raid BiS host map |
| `http_fetch.py` | Allowlisted HTTPS to EQ Resource / Raidloot |
| `character_column_order.py` | Persisted column order / tier colors under AppData |
| `data/` | Static JSON catalogs + HTML template shipped in package |

---

## 9. Cache subsystem

### 9.1 Why `cache/` exists

Render free disk is **ephemeral**. Catalogs and icons that should survive redeploy are **committed** under `cache/` and pointed at by `EQGM_APPDATA`.

On a cache **hit**, generate uses local JSON/PNG. On a **miss**, the engine may fetch from EQ Resource / Raidloot and write back into `cache/` (useful locally; on Render, new files disappear when the instance sleeps unless you warm locally and push).

### 9.2 Important cache files (non-exhaustive)

| Pattern | Role |
|---------|------|
| `eqresource_aug_cache.json` | Aug item pages |
| `eqresource_search_cache.json` | Search results |
| `eqresource_gear_tier_cache.json` | Gear T-level pages |
| `eqresource_expansion_cache.json` | Expansion metadata |
| `eqresource_type18_*` | Type 18 catalogs / meta |
| `item_class_cache.json` | Item → class resolution |
| `item_sockets_cache.json` | Socket layout |
| `raidloot_cache.json` | Raidloot data |
| `raid_bis_catalog*.json` | Per-expansion / default raid BiS lists |
| `group_bis_catalog*.json` | Per-expansion / default group BiS lists (Group and F2P modes) |
| `raid_bis_item_cache.json` | BiS item detail blob |
| `fof_type5_catalog.json`, `fof_type7_catalog.json` | FoF-specific catalogs |
| `item_icons/{id//1000}/{id}.png` | Sharded icons (GitHub ~1000 files/dir) |
| `item_icons/expac-*.jpg` | Expansion art |

Gitignored under `cache/`: `settings.json`, `last_report.log` (runtime noise). Warm console dumps at repo root match `cache_*_warm_log.txt` and are gitignored.

### 9.3 Warming

`scripts/warm_eqresource_cache.py` is intended to run **on a developer PC**, not on Render. It force-refreshes shared catalogs and hydrates item/socket/class/tier/icon data into `cache/`. Optional inventory paths expand the set of known item IDs. After a warm: commit `cache/` and push so production ships the richer bake.

### 9.4 Network safety

`http_fetch.py`:

- HTTPS only; no userinfo; port 443 only.
- Host allowlist: `*.eqresource.com` and `raidloot.com`.
- Size caps on HTML and icon bodies.
- Redirects re-checked against the allowlist.

---

## 10. Input file conventions

Users produce files in EverQuest via `/outputfile` (inventory, MissingSpells, Achievements). The service:

- Accepts **`.txt` only**.
- Discovers characters by filename/content via `discover_folder_character_choices`.
- Splits paths into inventory vs spell vs achievement (`split_input_paths`).
- Requires at least one inventory file to generate.

Uploaded names are sanitized (`_safe_filename`); duplicates get a numeric suffix.

---

## 11. Deployment

### 11.1 Render (production path)

[`render.yaml`](../render.yaml) defines a free Python web service:

- **Build:** `pip install -r requirements.txt`
- **Start:** `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
- **Env:** `PYTHONPATH=.:src`, `EQGM_APPDATA=cache`, `EQGM_CACHE_SEED=cache`
- **Python:** `runtime.txt` (pinned patch version)

Publish workflow: commit → push `main` on GitHub → Render redeploys.

### 11.2 Free-tier operational constraints

- Sleep after ~15 minutes idle; cold start can be slow.
- ~512 MB RAM → one generate at a time; modest rosters.
- Ephemeral disk → rely on committed `cache/` for durability.
- Uploads and HTML outputs are temporary (session/job TTL).

### 11.3 Local development

See [README](../README.md). Same uvicorn entrypoint; use a venv and set `PYTHONPATH`.

### 11.4 Dependencies

Runtime (`requirements.txt` / `pyproject.toml`):

- FastAPI, Uvicorn, python-multipart (uploads)
- openpyxl (engine Excel paths; HTML path still shares some theme/sheet naming helpers)

No database. No Redis. No auth provider.

---

## 12. Security and privacy model

| Topic | Behavior |
|-------|----------|
| Auth | None; public generate with IP rate limits |
| Uploads | `.txt` only; size and count caps; path traversal blocked on generate |
| Sessions | Opaque UUID; server-side temp dirs only |
| Clear-cache | Disabled on public API (protects shared warmed cache) |
| Outbound HTTP | Allowlisted EQ Resource / Raidloot only |
| CORS | `allow_origins=["*"]` (static UI same-origin in normal deploy) |
| Errors | Truncated public messages (`_public_error`); traceback kept short on job error payload |
| Data retention | Sessions ~30 min idle; jobs ~15 min or deleted after download |

Users should not upload files they are not allowed to share. No accounts means anyone with the URL can use the service within rate limits.

---

## 13. Relationship to the desktop app

| | Desktop EQGM | EQGM Web |
|--|--------------|----------|
| Repo | EQ-Gear-Management | EQGM-Web (this project) |
| UI | Native / local GUI assets under `data/gui` | `web/` + FastAPI |
| Output | Excel + HTML | HTML only via API |
| AppData | User AppData | Repo `cache/` via `EQGM_APPDATA` |
| Hosting | Local | Render free tier |
| Limits | Local machine | `app/limits.py` public caps |

Engine code under `src/inventory_parser/` is the shared logic core. Product marketing / manual URLs in the API point at the desktop project’s GitHub Pages site.

---

## 14. Operational checklist

**After changing report logic**

1. Bump `__version__` in `src/inventory_parser/__init__.py` when shipping.
2. Run locally with a small inventory set; confirm generate + HTML download.
3. Optionally run `scripts/smoke_test.py`.
4. Push `main` for Render.

**After EQ Resource / catalog changes**

1. Run `scripts/warm_eqresource_cache.py` locally (optionally with example inventories).
2. Review `cache/` diff size; commit warmed JSON/icons.
3. Push so Render picks up durable catalogs.

**Do not**

- Run multiple uvicorn workers (in-memory `JobStore` would fork incorrectly).
- Expect Render disk writes to survive sleep without a git push of `cache/`.
- Commit `cache/settings.json`, warm logs, or `.venv`.

---

## 15. Key entry points (quick index)

| Concern | Start here |
|---------|------------|
| HTTP routes | `app/main.py` |
| Sessions / rate limits | `app/jobs.py`, `app/limits.py` |
| Cache path wiring | `app/cache_seed.py` |
| UI + API client | `web/setup.js` |
| Full report assembly | `src/inventory_parser/export_bundle.py` |
| HTML writer | `src/inventory_parser/html_export.py` |
| HTML template | `src/inventory_parser/data/team_report.html` |
| Outbound fetch policy | `src/inventory_parser/http_fetch.py` |
| Deploy Blueprint | `render.yaml` |
| Cache warmer | `scripts/warm_eqresource_cache.py` |
