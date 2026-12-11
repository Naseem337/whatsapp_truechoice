# Stage 12.8 — Release Candidate Manifest

## 1. Source Control & Fingerprints
- **Git Branch:** `main`
- **Base HEAD Commit:** `60b9d85e696424ff9bc4c654d83c73a481c5edf6` (with uncommitted local CRM + Stage 12 hardening changes preserved)
- **requirements.txt SHA-256:** `ED2E834AAE2FBFC57932AB52E712156FE5867B0FD08F192CEEDBDAF3C7833056`
- **pyproject.toml SHA-256:** `BC92AB358CC320C1DD6DF5929C7B790E1FB8BB0657E72FC987E92F1215696927`
- **web/package-lock.json SHA-256:** `B726824DA072F4F38E5329FA212E761CAC92DD4F0EBEDAC71B1C4B23FB4BFE5D`

## 2. Runtime & Dependency Versions
- **Python:** `3.14.6` (`pip check`: `No broken requirements found.`)
- **Node.js / npm:** `v26.13.0` / `11.20.0`
- **Next.js:** `16.5.1` (`Turbopack`, `30` routes, `npm audit`: `0` vulnerabilities)
- **cryptography:** `51.0.1` (`AES-256-GCM-CHUNKED-V2` / `TCBG` v2)
- **PostgreSQL Target Image:** `postgres:17.12-alpine@sha256:69bacad2d537e24ac7f3e54cf875c3f0c2e8a985a40db3f63d27ab777748cd67` (`PostgreSQL 17.12`)
- **FFmpeg (isolated test binary):** `9.1-essentials_build` (container `Dockerfile` installs OS `ffmpeg`)
- **Schema Versions:** SQLite `V13` (`migrations_v2`..`migrations_v13`), PostgreSQL `V2` (`56` tables, `155` indexes, `745` constraints)

## 3. Preserved Source Databases (Unmodified)
- `data/app.sqlite3`: `F6F55B4EE1FBAB9525C974FC16088463B381D54C91D93BFF90D9560FB63716EB`
- `data/backups/app-2026-12-10.sqlite3`: `0E44167651F34F27BDA3C43C0E6470061544FDE641B63F375F8AD87DD8A097C2`
