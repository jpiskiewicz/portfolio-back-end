# portfolio-back-end

Flask API, MySQL, nginx, and the SvelteKit frontend (submodule `data/app`) for [www.piskiewicz.org](https://www.piskiewicz.org/). The admin panel is at [admin.piskiewicz.org](https://admin.piskiewicz.org/).

Frontend source: [jpiskiewicz/portfolio-svelte](https://github.com/jpiskiewicz/portfolio-svelte).

MySQL only applies `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_ROOT_PASSWORD` the **first** time `data/base` is created. Changing `DB_PASS` later, or keeping a volume initialized as `root`-only, produces `Access denied for user ... @172.*`. With an empty blog this is safe to reset:

```bash
docker compose down
# wipe the bind-mounted datadir (needs a container because files are owned by mysql)
docker run --rm -v "$PWD/data/base:/var/lib/mysql" alpine:3.20 rm -rf /var/lib/mysql/lost+found /var/lib/mysql/\#* /var/lib/mysql/*
docker compose up --build
```

The API logs in as the `api` user, not `root`.

## Local development

1. Copy `.env.example` to `.env` and set `DB_PASS`, `SESSION_SECRET`, and `ADMIN_PASSWORD_HASH`.

   Generate a password hash (escape every `$` as `$$` in `.env` so Compose does not eat the Argon2 parameters):

   ```bash
   python -c "from pwdlib import PasswordHash; print(PasswordHash.recommended().hash('your-password'))"
   ```

2. Add to `/etc/hosts`:

   ```
   127.0.0.1 admin.localhost
   ```

3. Start the API (and MySQL):

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build database api
   ```

   The API is published on `http://127.0.0.1:8080`.

4. Run the frontend:

   ```bash
   git submodule update --init
   cd data/app
   npm install
   npm run dev
   ```

   Public site: `http://localhost:5173`  
   Admin: `http://admin.localhost:5173` (username `admin`).

There is no Makefile. Production Compose does **not** bind-mount the frontend source; the Node image is multi-stage and contains `build/` only.

## Permettere runs dashboard

The public site exposes `/permettere-runs` (Current / Past tabs and a streaming log view). The Flask API proxies Permettere’s bearer-token API so the browser never sees `PERMETTERE_API_TOKEN`.

Set in `.env`:

```bash
PERMETTERE_BASE_URL=http://127.0.0.1:8091
PERMETTERE_API_TOKEN=dev-token
```

Without a live Permettere instance, run the mock:

```bash
PERMETTERE_API_TOKEN=dev-token python scripts/mock_permettere.py
```

Then start the API as usual (`docker compose … api` or a local Flask process with the same env). Frontend calls go to `/api/permettere/runs…` and are rewritten to the Flask routes.

Upstream contract (Permettere `cursor/runs-read-api-c4c4`): bearer token via `Authorization: Bearer …`; `GET /api/runs?state=current|past` returns `{"runs":[…]}`; `GET /api/runs/{id}`; `GET /api/runs/{id}/log` is SSE (`log` → `{"line"}`, final `done` → `{"status"}`). Run fields: `id`, `sha`, `title`, `actor`, `status`, timestamps (+ optional `owner` / `repo` / `pr_number` / `check_run_id`). The proxy also accepts `commit_title` if an older Permettere build still emits it.

## Pulsar map check

On a desktop viewport (≥ 577 px), open `/#contact`.

1. Circles are visible; names appear on hover; click copies the J-name and flashes teal.
2. Circles pulse; the console has no `Infinity` / `NaN`.
3. Stop the API: the fake sky still draws.
4. `curl http://127.0.0.1:8080/pulsars/range?north=53` returns 200 without a prior `/pulsars/53`.

## TLS

Issue a Let's Encrypt certificate whose SAN list includes `admin.piskiewicz.org`, `www.piskiewicz.org`, and `piskiewicz.org`. Mount it as `/etc/ssl/cert.pem` and `/etc/ssl/key.pem`.

GitHub OAuth callback is **not** used. Login is username + password; the session token is an `HttpOnly` cookie.

## Uploads

nginx `client_max_body_size` is 10 MB. Oversize requests that die in nginx are an HTML 413. Requests that reach Flask return JSON `{ "error": "too large" }`.
