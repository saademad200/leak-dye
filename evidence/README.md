# Evidence: the known-answer test on Open WebUI

A test kit should fail a version with a known bug and pass the version that fixed it. Open WebUI
0.11.3 left a knowledge folder's files searchable after the folder was deleted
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

## What each file is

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

## Checking the files yourself

Each report rebuilds from its transcript, byte for byte:

```console
$ leakdye report evidence/openwebui-api/tracer-b8f0276e.jsonl --out /tmp/b8f0276e.html
$ cmp /tmp/b8f0276e.html evidence/openwebui-api/leakdye-report-b8f0276e.html
```

`leakdye show b8f0276e --dir evidence/openwebui-api --check delete:folder` prints every question
and answer of the failed check.

## How the runs were set up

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

## What these runs show, and what they don't

They show that the kit fails 0.11.3 and passes 0.11.4 on the folder-deletion path, in all four
pairs. The http pair also shows that `examples/openwebui.toml` works on a real Open WebUI: its JSON
paths read the answers and the cited file names from the replies. They come from one machine, one seed and the stand-in model. With a real model the
same paths are tested, but the model's input is not visible to the kit.
