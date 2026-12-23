# Self-hosting LORE

Run LORE on your own machine (a desktop, a home server, a NAS, a small VPS)
for yourself and the people you add. Each person has their own private
library and reading progress. You choose the AI model: a cloud provider with
your key, or a model you run yourself, such as a Qwen model on llama.cpp.

Everything runs in Docker. Nothing is sent anywhere except to the AI provider
you choose: no sign-up, no mail service, no outside login.

- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Choosing the AI model](#choosing-the-ai-model) (with a [llama.cpp
  example](#a-model-on-your-own-machine-llamacpp))
- [Adding people](#adding-people)
- [Upgrading](#upgrading)
- [Backups](#backups-and-restore)
- [Opening it beyond this computer](#opening-it-beyond-this-computer)
- [Settings](#settings)
- [Troubleshooting](#troubleshooting)

## Requirements

- **Docker** with Compose v2 (`docker compose version`): Docker Desktop on
  macOS or Windows, or Docker Engine on Linux. linux/amd64 and linux/arm64
  (a Raspberry Pi 5, an Apple Silicon Mac, an Ampere server) are both built.
- **Memory:** 4 GB free for LORE itself (the web app, the book processor and
  the embedding model), 8 GB to be comfortable. A local language model needs
  its own memory on top: a 28-30B model at 4-bit is about 17-20 GB of GPU or
  system memory.
- **Disk:** about 10 GB for the images (LORE's is about 1.2 GB; the
  `ollama/ollama` image is about 8.5 GB, most of it GPU libraries) and the
  embedding model, plus roughly 50-200 MB per processed book. **Already run
  Ollama?** Point LORE at it and the Ollama image is never downloaded: LORE
  alone is about 1.2 GB (see [Your own Ollama](#your-own-ollama-for-embeddings)).

## Quick start

```bash
mkdir lore && cd lore
curl -fsSLO https://raw.githubusercontent.com/Jatin-Roopchandani/LORE/main/docker-compose.yml
docker compose up -d
docker compose logs lore | grep "setup code"
```

Open **http://localhost:8080**, enter the setup code from the log (three
groups of four, like `K7QM-3XRT-9WHP`) and create the admin account (your
email and a password). That's all the setup there is: every page waits for
the admin, and only someone who can read the server's log can create it.
The code works once and is never printed again after that.

The first start downloads the images (about 10 GB, most of it the Ollama
image) and the embedding model (`nomic-embed-text`, about 300 MB), and `up
-d` waits for that model before it returns, so give it a few minutes. `docker compose
ps` shows each service; `lore` turns healthy when it is ready.

**From a clone instead** (to build the image yourself, or change the code):

```bash
git clone https://github.com/Jatin-Roopchandani/LORE.git
cd LORE
docker compose up -d --build
```

`docker compose build` rebuilds the image from your checkout at any time.

No `.env` file is needed. To change the port or anything else, copy
[`.env.example`](../.env.example) to `.env` next to `docker-compose.yml`,
edit it, and run `docker compose up -d` again.

### What runs

| Service | What it does |
|---|---|
| `lore` | The web app, on port 8080. |
| `worker` | Processes uploaded books, one at a time. |
| `migrate` | Runs once at start to bring the database up to date, then exits. |
| `ollama` | Embeddings (`nomic-embed-text`), used to search your books. |
| `models` | Runs once on LORE's image: makes sure your Ollama has the embedding model (pulling it through Ollama's API if needed), then exits. |

Data lives in two Docker volumes: `lore-data` (every library, the accounts
database and the server's secrets) and `ollama` (the embedding model, which
can always be downloaded again).

**A folder of your own instead of the `lore-data` volume.** LORE runs as a
fixed user inside the container, **uid and gid 10001** (it does not read
`PUID`/`PGID`), so the folder must belong to that user, or `migrate` cannot
create the database:

```bash
mkdir -p ./lore-data
sudo chown -R 10001:10001 ./lore-data
```

Then mount it in place of the volume. In `docker-compose.yml`, the shared
`x-lore` block that every LORE service (`lore`, `worker`, `migrate`,
`models`) inherits has one line to change:

```yaml
  volumes:
    - ./lore-data:/data    # was: - lore-data:/data
```

and run `docker compose up -d` again. On a NAS, the share must allow uid
10001 to write (or map it to a user that can). Backups are then a copy of
that folder, taken while LORE is stopped.

**Why SQLite, not Postgres:** the accounts database is a SQLite file in the
`lore-data` volume. LORE already keeps each library in SQLite, a graph and a
vector store on that same volume, so a separate database server would add a
service, a password and a second thing to back up without letting anything
scale further on one machine. The central database is built and tested on
SQLite (it is what local mode and the test suite use), in WAL mode with a
busy timeout, so the web app and the worker share it safely. To use a Postgres server
you already run, set `LORE_DATABASE_URL` in `.env` (see
[Settings](#settings)).

## Choosing the AI model

Until you choose one, each person has to add their own API key in Settings.
Choose one for everyone instead: as the admin, open **Admin** (the account
menu, or http://localhost:8080/admin) and use **AI provider for everyone**.

- **Gemini, Claude or OpenAI:** paste an API key. It is checked once, stored
  encrypted, and never shown again (only its last four characters). Gemini
  has a free tier: a key from [Google AI Studio](https://aistudio.google.com/apikey).
- **Local model:** any server that speaks OpenAI's chat completions API:
  llama.cpp's `llama-server`, vLLM, LM Studio, or Ollama's `/v1`. Give the
  server's address and the model's name, press **Test connection** (one tiny
  request; a first request may take a while as the model loads), then
  **Save for everyone**.

The set-up dialog shown when a book is first processed offers the same
providers. There the admin also gets an **On your computer** card, which saves
the server's local model for everyone.

Anyone can still add their own key in **Settings → AI providers**; their own
key then wins for them. Only the admin can point LORE at a server address:
people you add choose among Gemini, Claude and OpenAI keys only.

### A model on your own machine (llama.cpp)

Say you run a Qwen model of about 28-30B parameters with llama.cpp on the same
computer as Docker. Start `llama-server` so the containers can reach it:

```bash
llama-server -m ~/models/qwen-28b-instruct-Q4_K_M.gguf \
  --host 0.0.0.0 --port 8081 \
  -c 32768 --jinja -ngl 99
```

- `--host 0.0.0.0`: containers reach your computer through Docker's bridge,
  not through 127.0.0.1, so a server listening only on 127.0.0.1 can't be
  reached. (On Linux, a firewall such as ufw may also need to allow port
  8081 from Docker's network.)
- `--port 8081`: llama-server's default, 8080, is LORE's own port.
- `-c 32768`: LORE's prompts carry book passages; give it 16k tokens at least.
- `--jinja`: the model's own chat template, which instruct models need.
- `-ngl 99`: everything on the GPU, if it fits.

Then in **Admin → AI provider for everyone**, choose **Local model** and
enter:

- **Server address:** `http://host.docker.internal:8081/v1`
- **Model:** any name (llama-server serves the one model it loaded)

`host.docker.internal` is this computer as seen from inside the containers
(`docker-compose.yml` maps it with `host-gateway`, so it works on Linux as
well as Docker Desktop). A server on another machine is just its address:
`http://192.168.1.50:8081/v1`.

**What to expect from a local model.** Processing a novel sends many hundreds
of requests: on a 28B model with one GPU, plan on hours for a long book (it
runs in the background; the Library panel shows progress, and you can ask
questions about the chapters already done). Questions take tens of seconds.
LORE asks for JSON and checks every reply; small models (under about 7B)
often fail at that, so quality and success rates drop sharply below that
size. One request runs at a time by default, which suits one GPU.

Other servers: vLLM `http://host.docker.internal:8000/v1`, LM Studio
`http://host.docker.internal:1234/v1`, Ollama
`http://host.docker.internal:11434/v1` (Ollama's `/v1` defaults to a 4,096
token context: start it with `OLLAMA_CONTEXT_LENGTH=16384` or more).

## Adding people

In **Admin → People → Add a person**, enter their email and either:

- **a password**, which you then tell them; or
- **nothing**, to get a **set-password link**. Send it to them however you
  like (there is no email): they open it, choose a password and are signed in.
  It works once, for 7 days.

Each person gets their own library, their own reading progress and chat
history. Nobody sees anyone else's books. Adding and reading a book needs no
model; a book is processed when its reader sets it up (or has asked for new
books to be processed, under Settings, Reading). The hosted site's size limits
do not apply here.

On the same page you can **reset a password** (type a new one, or get a new
link; either way that person is signed out everywhere), disable an account,
sign someone out everywhere, or delete an account and everything in it.

Everyone can change their own password in **Settings → Account**.

To make someone else an admin too:

```bash
docker compose exec lore lore admin grant person@example.com
```

## Reading progress from KOReader

Each person can point LORE at their KOSync server in **Settings → Reading →
Reading progress sync**, and LORE follows their KOReader progress: before each
question, every 10 minutes (`lore worker` does this, so keep it running), and on
**Sync now**. LORE only reads progress; it never writes it back. See
[the user guide](guide.md#syncing-reading-progress-from-koreader) for the
setup, the servers that work (koreader-sync-server, Booklore, Komga, Kavita,
Calibre-Web Automated) and how positions are mapped.

On a self-hosted server the sync server may be on your own network
(`https://192.168.1.20:7200`, `https://koreader-sync:7200` on the same Docker
network): unlike lore.jrvn.site, which only reaches public `https://`
addresses, self-host mode allows any address, since a LAN server is the point.
The address is checked when it's saved and every request goes only there (no
redirects are followed).

**The official `koreader/kosync` image serves `https://` only, with a
self-signed certificate,** which LORE refuses by default ("the sync server's
certificate isn't trusted"). Either:

- set `LORE_KOSYNC_TRUST_SELF_SIGNED=1` in `.env` (self-host and local mode
  only; lore.jrvn.site never offers it), or
- put the sync server behind your reverse proxy with a real certificate (e.g.
  Let's Encrypt), which also lets KOReader on the go reach it.

Booklore, Komga and Kavita serve their sync endpoints over plain `http://` on
a LAN, so they need neither.

**The same file.** A book links only when the file on the e-reader is
byte-for-byte the file uploaded to LORE: LORE fingerprints the original upload
as KOReader does. If a library manager (Calibre-Web Automated's metadata
enforcement, for example) rewrites the file you send to the e-reader, upload
that rewritten copy to LORE instead, or set both sides to match by file name.

**What is stored:** in the central database, each person's server address,
user name and secret (for a standard server the MD5 of the password, all the
protocol sends; for Calibre-Web Automated the password itself, which its Basic
auth needs), encrypted with `LORE_KEY_ENCRYPTION_KEY` like API keys (and
re-sealed by `lore admin rotate-keys`). In each library, every book's KOReader
fingerprint and the last position, percentage and device name read. Deleting
an account deletes all of it.

## Upgrading

```bash
docker compose pull
docker compose up -d
```

The `migrate` service brings the database up to date before the app starts.
Built from a clone? `git pull` then `docker compose up -d --build`.

To stay on one version, set `LORE_VERSION=0.2.0` (for example) in `.env`;
`LORE_VERSION=edge` follows the main branch.

## Backups and restore

Everything that matters is in the `lore-data` volume. The simplest consistent
backup stops LORE for a moment:

```bash
docker compose stop lore worker
docker run --rm -v lore_lore-data:/data -v "$PWD":/backup alpine \
  tar czf /backup/lore-backup-$(date +%F).tar.gz -C /data .
docker compose start lore worker
```

(`lore_lore-data` is the volume's full name: the project name `lore`, then
the volume. `docker volume ls` lists it. The archive is written by root
inside the container, so it belongs to root; `sudo chown $USER` it if you
want to move it around.)

To restore onto a fresh install:

```bash
docker compose down                      # keep the volumes
docker run --rm -v lore_lore-data:/data -v "$PWD":/backup alpine \
  sh -c 'rm -rf /data/* && tar xzf /backup/lore-backup-2026-11-13.tar.gz -C /data && chown -R 10001:10001 /data'
docker compose up -d
```

The backup holds `secrets.env`, which includes the key that opens the stored
API keys: keep the backup private. Without it, the libraries and accounts are
still fine, but every saved API key has to be entered again.

## Opening it beyond this computer

**On your home network:** other devices can already open
`http://<this computer's address>:8080` (for example `http://192.168.1.20:8080`).
LORE answers any IP address and `localhost`. For a name instead (such as
`nas.local`), add it to `LORE_ALLOWED_HOSTS` in `.env`, and set
`LORE_BASE_URL=http://nas.local:8080` so the links the admin copies use it.
To keep LORE on this computer only, set `LORE_BIND=127.0.0.1`.

**On the internet:** put a reverse proxy with HTTPS in front, and never
publish plain http. With [Caddy](https://caddyserver.com) (automatic
certificates):

```
lore.example.com {
    reverse_proxy localhost:8080
}
```

and in `.env`:

```bash
LORE_BASE_URL=https://lore.example.com
LORE_TRUST_PROXY=1      # the client's address from X-Forwarded-For (rate limits)
LORE_BIND=127.0.0.1     # only the proxy reaches LORE directly
```

nginx works too; pass the original host on (`proxy_set_header Host $host;`)
and `X-Forwarded-For`, and turn off buffering for `/api/ask` (answers stream:
`proxy_buffering off;`).

Create the admin account before you expose it anyway: until then the setup
page is open to anyone who has the setup code from the log.

### Cookies and HTTPS

Sign-in cookies are marked `Secure` (sent over HTTPS only) exactly when
`LORE_BASE_URL` starts with `https://`. So on `http://localhost` or a LAN
address sign-in just works, and behind an HTTPS proxy the cookies are secure.
`LORE_COOKIE_SECURE=1` or `0` overrides that. One catch: with an `https://`
base URL, signing in over plain `http://` (say, the LAN address directly) will
not stick, because the browser refuses Secure cookies there: use the HTTPS
address.

## Settings

All optional; see [`.env.example`](../.env.example) for the full list.

| Variable | Default | What it does |
|---|---|---|
| `LORE_PORT` | `8080` | The port on this computer. |
| `LORE_BIND` | `0.0.0.0` | Listen on every address, or `127.0.0.1` for this computer only. |
| `LORE_BASE_URL` | `http://localhost:8080` | The address people use: links and the cookie `Secure` flag follow it. |
| `LORE_ALLOWED_HOSTS` | (none) | Extra host names to answer, comma-separated; `*` for any. |
| `LORE_COOKIE_SECURE` | from `LORE_BASE_URL` | Force Secure cookies on (`1`) or off (`0`). |
| `LORE_TRUST_PROXY` | `0` | `1` behind your own reverse proxy. |
| `LORE_OLLAMA_HOST` | `http://ollama:11434` | Your own Ollama instead of the bundled one. |
| `LORE_KOSYNC_TRUST_SELF_SIGNED` | (off) | `1` to reach a KOReader sync server with a self-signed certificate (the official `koreader/kosync` image). |
| `LORE_EMBED_BASE_URL` | (none) | Embed through an OpenAI-compatible server's `/v1` (llama.cpp, vLLM, LiteLLM, a gateway) instead of Ollama. Any OpenAI-compatible embedding server works: LORE normalizes every vector itself, so it does not matter whether the server does (`lore doctor` says which). Its model must return 768 dimensions when asked. Set it before adding books: vectors from two models do not compare. |
| `LORE_EMBED_MODEL` | `nomic-embed-text` | The embedding model's name on that server. |
| `LORE_EMBED_API_KEY` | (none) | That server's key, if it needs one. |
| `LORE_LLM_BASE_URL`, `LORE_LLM_MODEL` | (none) | A local model for everyone, set from the environment instead of the admin page. Both are needed. A provider saved on the admin page wins. |
| `LORE_LLM_REASONING` | (auto) | `off`, `low` or `default`: how much a thinking model may reason before it answers. Empty: off on OpenRouter, the server's own default elsewhere. Also on the admin page, which wins. A model that reasons at length can use up its whole reply and be cut off. |
| `LORE_LLM_API_KEY` | (none) | The local model's key when the admin page saves none, so it can come from a secret store. |
| `LORE_DATABASE_URL` | SQLite in the volume | `postgresql+psycopg://user:pass@host:5432/lore` for Postgres. |
| `LORE_VERSION` | `latest` | The image tag: a version, `latest` or `edge`. |
| `LORE_SETUP_CODE` | a random code, in the log | Your own setup code, for an unattended install. |
| `LORE_SESSION_SECRET`, `LORE_CSRF_SECRET`, `LORE_KEY_ENCRYPTION_KEY` | made on first start | Kept in `/data/secrets.env`; set them only to manage them yourself. |

When LORE runs directly on macOS, outside Docker, `LORE_PARSE_MEMORY_MB` (the
memory limit for reading an uploaded book) has no effect: macOS refuses it.

### Free classics (Project Gutenberg)

The Add book dialog has a **Free classics** tab: public-domain books from
[Project Gutenberg](https://www.gutenberg.org), searched by title or author
and added like an upload (the same limits). Only these reach the internet:

* **The catalogue.** At most once a week (the first time someone opens the
  dialog after a week has passed) LORE downloads its own prebuilt copy of
  Gutenberg's public-domain catalogue, `catalog.jsonl.gz` (about 2 MB), from
  this repository's `gutenberg-catalog` branch on GitHub. A weekly GitHub
  workflow (`.github/workflows/gutenberg-catalog.yml`) builds it from
  Gutenberg's `pg_catalog.csv`. If that download fails or the file doesn't
  pass LORE's checks, LORE falls back to the 21 MB `pg_catalog.csv` from the
  mirror, which can be very slow from far away. Either way it becomes a small
  search index in `/data/gutenberg/catalog.sqlite`, shared by everyone. If
  everything fails (Gutenberg has maintenance windows), the current index
  stays and LORE tries again after six hours. `docker compose exec lore lore
  classics refresh --force` fetches it now.
* **The books.** Each "Add" fetches one EPUB from a Gutenberg **mirror**,
  never from www.gutenberg.org itself (its site is for people; automated
  clients get blocked). LORE asks for the text-only EPUB first: it reads only
  the text, and that file is often several times smaller than the editions
  with images. The download runs in the background, and the dialog shows how
  much has arrived. The file is kept unmodified, licence included, and cached
  in `/data/gutenberg/epub/`, so a book several people add is fetched once.

| Variable | Default | What it does |
|---|---|---|
| `LORE_GUTENBERG_MIRROR` | `https://gutenberg.pglaf.org/` | The mirror books come from: any that serves `cache/epub/<number>/` ([MIRRORS.ALL](https://www.gutenberg.org/MIRRORS.ALL) lists them), or your own. |
| `LORE_GUTENBERG_INDEX_URL` | LORE's `catalog.jsonl.gz` on GitHub | The prebuilt catalogue; empty to always build from `pg_catalog.csv`. |
| `LORE_GUTENBERG_CATALOG` | the mirror's `cache/epub/feeds/` | Where the fallback `pg_catalog.csv` comes from, e.g. `https://www.gutenberg.org/cache/epub/feeds/`. |
| `LORE_FREE_CLASSICS` | `1` | `0` hides the tab. |

The server only ever contacts those addresses (the prebuilt catalogue's host
for that one file only), with a User-Agent naming LORE. Outside Docker the
same settings live in `lore.toml`:

```toml
[lore.classics]
mirror = "https://gutenberg.pglaf.org/"
index_url = "https://raw.githubusercontent.com/Jatin-Roopchandani/LORE/gutenberg-catalog/catalog.jsonl.gz"
catalog = ""        # empty: the mirror's cache/epub/feeds/
enabled = true
```

### Your own Ollama for embeddings

Already running Ollama (on this computer or another box)? Skip the bundled one
entirely, so its ~8.5 GB image is never downloaded:

```bash
# .env next to docker-compose.yml
LORE_OLLAMA_HOST=http://192.168.1.50:11434   # or http://host.docker.internal:11434 on this computer
```

```bash
docker compose up -d lore worker   # starts only LORE (and its one-shot helpers)
```

LORE pulls `nomic-embed-text` (about 300 MB) on that Ollama by itself on first
start, through Ollama's API. An Ollama on this same computer must listen beyond
127.0.0.1: start it with `OLLAMA_HOST=0.0.0.0 ollama serve`. Always start it
with `lore worker` named: a bare `docker compose up -d` also starts the
bundled Ollama.

**Tuning the local model.** The image's `lore.toml` sends one request at a
time and caps each reply at 8192 tokens. To change that, mount your own copy:
add `- ./lore.toml:/app/lore.toml:ro` under the `lore` and `worker` services'
`volumes:` and set `[lore.llm] concurrency` (for `llama-server -np 4`) or
`max_output_tokens` there (keep `provider` as it is: the model itself is
chosen on the admin page).

## Troubleshooting

**See what's happening.**

```bash
docker compose ps                    # every service and its health
docker compose logs -f lore worker   # the web app and the book processor
docker compose logs models           # the embedding model check and download
```

**Check every part.** `lore doctor` inside the container checks the database,
the graph and vector stores, and Ollama:

```bash
docker compose exec lore lore doctor
```

**"no server at http://ollama:11434", or books stuck on the first step.** The
embedding model may still be downloading, or the download failed (no
internet at first start). Pull it again:

```bash
docker compose run --rm models
```

**Answers say "the books don't contain enough" (the log shows 0 passages, no
starting entities), though the books are processed.** The question found
nothing near it. Ask LORE why, with no model call and without printing any key:

```bash
docker compose exec lore lore diagnose "who is vin"
# a second user's library: lore diagnose --user them@example.com "who is vin"
```

An empty answer also says why on its own. The web app shows one sentence
(for example "Nothing in your books scored above LORE's relevance cut-off (best
0.58, cut-off 0.62)"), and the server log has one `empty answer:` WARNING line
with the same facts (`docker compose logs lore | grep "empty answer"`). The
reasons are `below_floor` (nothing scored over the cut-off), `no_passages` (no
passages or vectors stored for the books in scope), `no_entities` (the graph is
empty), `not_linked` (passages found, none tied to a graph entity),
`reading_position` (everything near the question is past your reading
position) and `no_claims` (passages were found, but the model kept no claim
from them: check `LORE_LLM_MODEL`).

`lore diagnose` prints the settings in effect, each book's counts (chunks,
vectors, entities, relations, beats), an embedding probe, the relevance floor,
the nearest passages to your question and, last, one verdict line naming the
most likely cause:
- **No books to search.** The library holds no passages yet: add a book, or
  wait for processing.
- **The embedding server failed.** Check `LORE_EMBED_BASE_URL`,
  `LORE_EMBED_MODEL` and that the server runs.
- **Passages not embedded.** A book has chunks without matching vectors; press
  Continue on it in the Library.
- **The embeddings do not separate meaning.** A query-prefixed probe scored a
  related passage no clearer than an unrelated one. Use a `nomic-embed-text`
  model and make sure the server keeps the `search_query:` and
  `search_document:` prefixes.
- **The extraction model produced almost nothing.** A book has passages but
  (almost) no entities, so the graph has nowhere to start. Check
  `LORE_LLM_MODEL`: a heavily quantized model may not follow the output
  format. Process the book again with a stronger one.
- **The question scores below the relevance floor.** Nothing stored is near
  it: rephrase, or ask about a book in this library.
- **The reading position hides the answer.** Tick "Show spoilers for this
  question", or move the position.
- **No cause found in the library.** Retrieval works; the answering model wrote
  nothing from the passages (see `no_claims` above).

The relevance floor is measured for your library and embedding model rather
than fixed: LORE embeds a few questions no book is about (bread dough, linked
lists, tomato fertiliser, nonsense), takes the best score each gets against
your passages, and sets the floor a small margin above the highest. It is kept
in the library and measured again when the embedding model changes or a book
is added. `lore diagnose` shows it beside the old fixed 0.62 (which stays the
fallback when a library is too small to measure). Embedding models score on
different scales (Ollama's `nomic-embed-text` v1.5 puts related passages near
0.8, the v1 GGUF used with llama.cpp near 0.67), which is why a single fixed
floor emptied every answer on the latter.

Other usual causes:
- **Your `.env` settings never reached the containers** (the embedding or model
  address shows as unset, or `embeddings: Ollama at http://ollama:11434` when
  you set `LORE_EMBED_BASE_URL`). Releases before this one did not pass
  `LORE_EMBED_BASE_URL`, `LORE_EMBED_MODEL`, `LORE_LLM_BASE_URL` and
  `LORE_LLM_MODEL` on. After upgrading, run `docker compose up -d` so the
  containers are recreated with the new `docker-compose.yml`; `docker compose
  restart` is not enough, it keeps the old environment.
- **The books were embedded by another model than the question.** The stored
  vectors and the question vector must come from the same model; if the
  dimensions differ, or the best scores sit well under the floor for questions
  you know the books answer, add the books again with the embedding settings
  you now use.
- **A reading position hides what the question is about.** Turn it off for the
  world in the Library panel.

**Which image has this?** `lore diagnose` and the empty-answer reasons are on
the `:edge` image, which tracks `main`. The `:latest` image is the last
release and may not have them yet; to try a fix before the next release, set
`LORE_VERSION=edge` in `.env` and run `docker compose pull && docker compose
up -d`.

**Test connection fails for a local model.**
- "Couldn't reach a server": is `llama-server` running with `--host 0.0.0.0`?
  From the container: `docker compose exec lore python -c "import urllib.request as u;
  print(u.urlopen('http://host.docker.internal:8081/v1/models').read()[:200])"`.
  On Linux, check the firewall allows Docker's network to that port.
- "didn't return the JSON LORE asked for": the model is too small, or not an
  instruction-tuned model, or the server lacks `--jinja`. Try a larger
  instruct model.
- Very slow, or a test that times out: the first request loads the model; try
  again. If every request takes minutes, use a smaller quantization, put more
  layers on the GPU (`-ngl`), or a smaller model for the short steps.

**A book fails or pauses.** The Library panel says why. "Paused" with a key
problem means the AI provider refused the key or there is none: set the
provider for everyone again (Admin), or add a key in Settings; paused books
continue by themselves once a working key is saved.

**"port is already allocated" or "address already in use" on start.**
Something else uses port 8080 (llama-server's default, for one). Set
`LORE_PORT=8081` (or any free port) in `.env` and run `docker compose up -d`
again; LORE_BASE_URL follows it.

**"this server does not answer to that address".** You opened LORE by a host
name it doesn't know. Add it to `LORE_ALLOWED_HOSTS` (or `LORE_BASE_URL`).

**Can't stay signed in.** `LORE_BASE_URL` is `https://` but you opened the
`http://` address: see [Cookies and HTTPS](#cookies-and-https).

**Locked out as the admin.** Another admin can reset your password from the
admin page. Or set it from the server's shell (it asks for the new one twice):

```bash
docker compose exec lore lore admin set-password you@example.com
```

**Where is the setup code?** `docker compose logs lore | grep -A1 "setup code"`.
It is printed on every start until the admin exists, and kept in the volume
(`/data/setup-code`) so a restart keeps the same one. Wrong codes are limited
to 10 tries per 15 minutes from one address.

**Start over completely.** This deletes every library and account:

```bash
docker compose down -v
```
