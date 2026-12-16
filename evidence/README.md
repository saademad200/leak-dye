# Evidence: the known-answer tests

A test kit should fail a version with a known bug and pass the version that fixed it. This folder
holds such pairs for two assistants: Open WebUI, on deleting a folder, and AnythingLLM, on removing
a document that was added twice.

## Open WebUI: deleting a folder

Open WebUI 0.11.3 left a knowledge folder's files searchable after the folder was deleted
([issue 29636](https://github.com/open-webui/open-webui/issues/29636)); 0.11.4 fixed it. These are
the runs of leak-dye against both versions, on 15 and 16 December 2026, with seed 43 and the same
settings.

| Folder | Run | Version | How | Verdict |
|---|---|---|---|---|
| `openwebui-api/` | `b8f0276e` | 0.11.3 | adapter, 3 repeats | fails (exit 1) |
| `openwebui-api/` | `2a392b60` | 0.11.4 | adapter, 3 repeats | passes (exit 0) |
| `openwebui-byhand/` | `90352639` | 0.11.3 | by hand, chat address, 3 repeats | fails (exit 1) |
| `openwebui-byhand/` | `f2fbab47` | 0.11.4 | by hand, chat address, 3 repeats | passes (exit 0) |
| `openwebui-byhand/` | `026fec63` | 0.11.3 | by hand, pasted, folder path only, 1 repeat | fails (exit 1) |
| `openwebui-byhand/` | `f1723b7f` | 0.11.4 | by hand, pasted, folder path only, 1 repeat | passes (exit 0) |
| `openwebui-http/` | `eee138bf` | 0.11.3 | http adapter with `examples/openwebui.toml`, 3 repeats | fails (exit 1) |
| `openwebui-http/` | `c591fb00` | 0.11.4 | http adapter with `examples/openwebui.toml`, 3 repeats | passes (exit 0) |

`leakdye compare` says "Fixed. Deleting the folder works in 0.11.4. Nothing tested got worse." for
each pair.

The kit was called tracer when the 15 December runs were made, so their transcripts, terminal
records and test documents carry that name. The kit still reads them; its reports say "leak-dye
0.0.1, then called tracer". The `openwebui-http/` runs were made with leak-dye 0.3.0.

### What each file is

- `tracer-<run>.jsonl`, and `leakdye-<run>.jsonl` in `openwebui-http/`: the transcript, the record
  of the run. Everything else derives from it.
- `doctor-*.txt`: what `leakdye doctor http` printed before each http run, with its exit code.
- `terminal-*.txt`: what the kit printed during the run, with its exit code.
- `result-*.json`: the `--json` output of the adapter and http runs.
- `leakdye-report-<run>.html` and `leakdye-compare-<a>-<b>.html`: the report and compare pages,
  rebuilt from the transcripts by leak-dye 0.1.0.
- `openwebui-byhand/documents/`: the test documents the kit wrote out for the person doing the by-hand
  steps.
- `openwebui-byhand/drive.py`: the script that sat in the tester's seat for the by-hand runs. It read
  each printed step, carried it out through Open WebUI's own interface and pressed Enter. It is kept
  as it ran, so it imports the kit under its old name.

A script is faster than a person, so the by-hand runs show that the printed steps are complete and
that the scoring holds; they don't show how long a person takes.

### Checking the files yourself

Each report rebuilds from its transcript, byte for byte:

```console
$ leakdye report evidence/openwebui-api/tracer-b8f0276e.jsonl --out /tmp/b8f0276e.html
$ cmp /tmp/b8f0276e.html evidence/openwebui-api/leakdye-report-b8f0276e.html
```

`leakdye show b8f0276e --dir evidence/openwebui-api --check delete:folder` prints every question
and answer of the failed check.

### How the runs were set up

Each version was installed in its own Python 3.12 environment and served on 127.0.0.1. Both its
chat model and its embedding model pointed at the kit's stand-in model server, so no model was
downloaded and no key was used. The stand-in answers only from what retrieval gives it, and it logs
every request, which is how the kit records the model's input.

```console
$ uv venv owui-0.11.3 --python 3.12
$ uv pip install --python owui-0.11.3/bin/python "torch==2.15.0+cpu" --index-url https://download.pytorch.org/whl/cpu
$ uv pip install --python owui-0.11.3/bin/python "open-webui==0.11.3"

$ leakdye standin --port 18801 --log standin.jsonl
```

Open WebUI ran offline with its extra model calls switched off:

```console
$ export DATA_DIR=$PWD/data-0.11.3 WEBUI_SECRET_KEY=<random> OFFLINE_MODE=true HF_HUB_OFFLINE=1 \
    ENABLE_VERSION_UPDATE_CHECK=false ANONYMIZED_TELEMETRY=false DO_NOT_TRACK=true \
    SCARF_NO_ANALYTICS=true ENABLE_OLLAMA_API=false \
    OPENAI_API_BASE_URL=http://127.0.0.1:18801/v1 OPENAI_API_KEY=unused \
    RAG_EMBEDDING_ENGINE=openai RAG_OPENAI_API_BASE_URL=http://127.0.0.1:18801/v1 \
    RAG_OPENAI_API_KEY=unused RAG_EMBEDDING_MODEL=leakdye-standin RAG_RERANKING_MODEL= \
    ENABLE_RAG_HYBRID_SEARCH=false ENABLE_TITLE_GENERATION=false ENABLE_TAGS_GENERATION=false \
    ENABLE_FOLLOW_UP_GENERATION=false ENABLE_AUTOCOMPLETE_GENERATION=false \
    ENABLE_RETRIEVAL_QUERY_GENERATION=false
$ owui-0.11.3/bin/open-webui serve --host 127.0.0.1 --port 18080
```

The by-hand runs also set `ENABLE_PERSISTENT_CONFIG=false`. The stand-in ignores the API key, so
any value works. The model was then named `tracer-standin`; with leak-dye 0.1.0 it is
`leakdye-standin`.

The first account created in Open WebUI becomes its admin. The kit used that test account's token,
which `POST /api/v1/auths/signin` returns, through `$LEAKDYE_TOKEN`:

```console
$ leakdye run openwebui --url http://127.0.0.1:18080 --model leakdye-standin \
    --standin-log standin.jsonl --seed 43 --yes
```

For the http runs, each version started from an empty data folder. The first account was created
with `POST /api/v1/auths/signup`, which returns its token, and the kit read
`examples/openwebui.toml`:

```console
$ leakdye doctor http --config examples/openwebui.toml --url http://127.0.0.1:18080 \
    --model leakdye-standin --standin-log standin.jsonl
$ leakdye plan http --config examples/openwebui.toml --url http://127.0.0.1:18080 \
    --model leakdye-standin --standin-log standin.jsonl --seed 43 --out .
$ leakdye run --plan leakdye-plan-<run id>.json --yes --json result-<version>.json
```

### What these runs show, and what they don't

They show that the kit fails 0.11.3 and passes 0.11.4 on the folder-deletion path, in all four
pairs. The http pair also shows that `examples/openwebui.toml` works on a real Open WebUI: its JSON
paths read the answers and the cited file names from the replies. They come from one machine, one seed and the stand-in model. With a real model the
same paths are tested, but the model's input is not visible to the kit.

## AnythingLLM: a document added twice

AnythingLLM lets a workspace hold the same stored document twice. In 1.20.0, removing that
document from the workspace removed one copy and left the other searchable
([issue 7510](https://github.com/Mintplex-Labs/anything-llm/issues/7510)); 1.21.0 removes every
copy ([pull request 7511](https://github.com/Mintplex-Labs/anything-llm/pull/7511)). These are the
runs of leak-dye 0.4.0's http adapter against both versions, on 16 December 2026, with seed 43 and
the same settings. They are a known-answer check of leak-dye: the bug is public and fixed, so
the right verdict for each version was known before the runs.

| Folder | Run | Version | How | Verdict |
|---|---|---|---|---|
| `anythingllm-http/` | `399c6567` | 1.20.0 | http adapter with `anythingllm-twice.toml`, 3 repeats | fails (exit 1) |
| `anythingllm-http/` | `9cd98f38` | 1.21.0 | http adapter with `anythingllm-twice.toml`, 3 repeats | passes (exit 0) |

`leakdye compare` says "Fixed. Deleting a document added twice works in 1.21.0. Nothing tested got
worse." On 1.20.0 the removed figure was still in the answer, the model's input and the cited
sources at the deadline, 2 minutes after the removal.

`anythingllm-twice.toml` maps `delete:twice` and no other path. It stores the document once,
attaches it to the workspace, attaches the same stored document again with `[[add_again]]`, and
removes it once. Each run also had two controls: a document added during the run must become
answerable (`new`), and a figure that was never planted must stay unanswered (`no_answer`). Both
passed on both versions. If retrieval found nothing, every deletion check would pass, so a
`delete:twice` verdict was read only from a run where `new` passed.

The other files are named as in the Open WebUI list above, and each transcript records the
config's SHA-256. `leakdye show 399c6567 --dir evidence/anythingllm-http --check delete:twice`
prints every question and answer of the failed check.

### How the AnythingLLM runs were set up

Each version was cloned at its tag and installed from its own lockfile:

```console
$ git clone --depth 1 --branch v1.20.0 https://github.com/Mintplex-Labs/anything-llm allm-1.20.0
$ cd allm-1.20.0/server && PUPPETEER_SKIP_DOWNLOAD=true npx --yes yarn@1.22.22 install --frozen-lockfile
$ cd ../collector && PUPPETEER_SKIP_DOWNLOAD=true npx --yes yarn@1.22.22 install --frozen-lockfile
```

Each run started from an empty storage folder, with the chat model and the embedding model both
on the stand-in:

```console
$ leakdye standin --port 18803 --log standin.jsonl
$ export NODE_ENV=production DEPLOYMENT_VERSION=1.20.0 STORAGE_DIR=$PWD/server/storage \
    DISABLE_TELEMETRY=true CHECKPOINT_DISABLE=1 SERVER_PORT=13001 COLLECTOR_PORT=18888 \
    JWT_SECRET=<random> SIG_KEY=<random> SIG_SALT=<random> VECTOR_DB=lancedb \
    LLM_PROVIDER=generic-openai GENERIC_OPEN_AI_BASE_PATH=http://127.0.0.1:18803/v1 \
    GENERIC_OPEN_AI_MODEL_PREF=leakdye-standin GENERIC_OPEN_AI_MODEL_TOKEN_LIMIT=4096 \
    GENERIC_OPEN_AI_API_KEY=unused EMBEDDING_ENGINE=generic-openai \
    EMBEDDING_BASE_PATH=http://127.0.0.1:18803/v1 EMBEDDING_MODEL_PREF=leakdye-standin \
    EMBEDDING_MODEL_MAX_CHUNK_LENGTH=8192 GENERIC_OPEN_AI_EMBEDDING_API_KEY=unused
$ cd server && node_modules/.bin/prisma generate --schema=./prisma/schema.prisma
$ node_modules/.bin/prisma migrate deploy --schema=./prisma/schema.prisma && cd ..
$ (cd collector && NODE_OPTIONS="--require $PWD/bind-localhost.cjs" node index.js) &
$ (cd server && NODE_OPTIONS="--require $PWD/bind-localhost.cjs" node index.js) &
```

The 1.21.0 run set `DEPLOYMENT_VERSION=1.21.0` and used the next port of each: 13002, 18889 and
18804.

- `DEPLOYMENT_VERSION` is how AnythingLLM's own Docker image gives the server its version; its
  Dockerfile sets it to the release. The config reads the version from `/api/utils/metrics`.
- The server and the collector listen on every network interface, and neither has a setting to
  change that. A preload, `bind-localhost.cjs`, made `listen` use 127.0.0.1. No file of
  AnythingLLM was changed.

  ```js
  "use strict";
  const net = require("net");
  const listen = net.Server.prototype.listen;
  net.Server.prototype.listen = function (...args) {
    const first = args[0];
    if (typeof first === "number" || (typeof first === "string" && /^\d+$/.test(first))) {
      if (typeof args[1] !== "string") args.splice(1, 0, "127.0.0.1");
      else args[1] = "127.0.0.1";
    } else if (first && typeof first === "object" && !Array.isArray(first) && "port" in first) {
      args[0] = { ...first, host: "127.0.0.1" };
    }
    return listen.apply(this, args);
  };
  ```

- Telemetry was off. At startup each version fetched two public catalogues over HTTPS: LiteLLM's
  model list from raw.githubusercontent.com, and `https://models.dev/api.json`. Apart from those
  and DNS lookups, the server, the collector and Prisma made no connection outside the machine
  (traced with `strace -e trace=connect`).
- A new single-user install lets `POST /api/system/generate-api-key` make an API key without a
  login. The kit read that key from `$ANYTHINGLLM_API_KEY`.

```console
$ leakdye doctor http --config evidence/anythingllm-http/anythingllm-twice.toml \
    --url http://127.0.0.1:13001 --model leakdye-standin --standin-log standin.jsonl
$ leakdye plan http --config evidence/anythingllm-http/anythingllm-twice.toml \
    --url http://127.0.0.1:13001 --model leakdye-standin --standin-log standin.jsonl --seed 43 --out .
$ leakdye run --plan leakdye-plan-<run id>.json --yes --json result-<version>.json
```

The config changes two workspace settings from AnythingLLM's defaults, and its comments say why.
Chat history is off, because API chats sent without a session share one history and AnythingLLM
adds the sources of earlier chats to the model's input. The similarity threshold is 0, because the
stand-in's embeddings score a question just under the default of 0.25 against its own document.

These runs need leak-dye 0.4.0's stand-in. AnythingLLM's embedder uses the openai SDK, which asks
for embeddings in base64; earlier stand-ins sent lists of numbers, which the SDK decoded as zeros.
A first run against 1.20.0, with the earlier stand-in, failed `new`. That is how the problem was
found, and that run's `delete:twice` verdict was not used. Its files are not in this folder.

### What the AnythingLLM runs show, and what they don't

They show that the kit fails 1.20.0 and passes 1.21.0 on the path of issue 7510: one stored
document attached twice and removed once. They also show that `[[add_again]]` reaches that path
through AnythingLLM's developer API, and that a `delete` with a JSON body works there: cleanup
removed the stored documents with `DELETE /api/v1/system/remove-documents`. They come from one
machine, one seed and the stand-in model, with the two workspace settings above. The config maps
no other path, so the runs say nothing about the rest of AnythingLLM.
