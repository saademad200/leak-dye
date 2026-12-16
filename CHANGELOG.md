# Changelog

## 0.4.0

### Deleting with a request body

- In an http config, a `delete` request may carry a `json` body, built like any other body. So may
  the `delete` of a `[[cleanup]]` step. `form` and `multipart` bodies are still refused on
  `delete`, and `get` still takes no body.
- Every request body has a size limit: 1,000,000 bytes unless `[limits] max_request_bytes` changes
  it. A larger body is an error that names the limit and the setting, and the request is not sent.
- A request body is never written to the transcript, the report, the terminal, or the `--json` and
  `--junit` files.

### Adding the same document twice

- `[[add_again]]` adds the same stored document a second time, such as attaching one stored file
  to a workspace again. With it, `delete:twice` adds the document, adds it again and removes it
  once. Without it, `delete:twice` uploads the document twice and removes each copy, as before.
- `evidence/anythingllm-http/anythingllm-twice.toml` maps `delete:twice` for AnythingLLM's
  developer API with `[[add_again]]`. With it, the known-answer test fails AnythingLLM 1.20.0 and
  passes 1.21.0, the release that fixed issue 7510 (`evidence/anythingllm-http/`).
- The report's note on the assistant says when a config adds the same document again. The plan
  describes `delete:twice` as "removes the document it added twice".

### Stand-in

- A compatibility fix: the openai SDKs request base64 embeddings by default; the stand-in returned
  floats, so SDK-based apps stored zero vectors. The stand-in now returns base64 when a request
  sets `encoding_format` to `base64`, lists of numbers when it sets `float` or nothing, and a 400
  error for any other value.

### Other changes

- When an assistant's version request returns null or an empty string, the report names it
  "version unknown". 0.3.0 printed "None" for null.

## 0.3.0

### Breaking change: Python 3.11 or later

- The kit needs Python 3.11 or later; 0.2.0 ran on 3.10. The http adapter reads its config with
  the standard library's TOML reader, which arrived in 3.11. On Python 3.10, stay on 0.2.0.
- The GitHub Action stops with an error on an older Python and says to add
  `actions/setup-python` first. The plugin's server still starts on Python 3.8; the kit its setup
  installs needs 3.11.

### Any assistant with an HTTP API

- The `http` adapter tests an assistant described by a TOML config file: the requests that set up
  a test space, add a document, delete or change it, ask a question and clean up, with values
  taken from each reply for later requests. `docs/adapters/http.md` documents every key.
- `examples/openwebui.toml` describes Open WebUI 0.11. With it, a run sends the same requests as
  the built-in `openwebui` adapter, and the known-answer test gives the same result: 0.11.3 fails
  folder deletion and 0.11.4 passes (`evidence/openwebui-http/`).
- `leakdye doctor http` checks the config before anything is sent, then the connection. Where it
  can, it asks one test question and shows what the config read from the reply.
- `doctor`, `plan`, `run` and `cleanup` take `--config`. A plan records the config's file name and
  hash, and `run --plan` refuses a config that has changed since.

### Credentials and limits

- The config's `[auth]` reads credentials from environment variables. An `[auth]` header that
  reads none, a credential header outside `[auth]` and an environment variable outside `[auth]` are
  refused when the config loads. Every value read from the environment is replaced by `[token]` in
  every output.
- Requests go only to the one address, and a redirect to another scheme, host or port is not
  followed. Over plain `http://`, credentials go only to this machine or a private network, unless
  you pass `--set allow_plain_http=yes`.
- Each request has a time limit and each reply a size limit: 60 seconds and 5,000,000 bytes unless
  the config's `[limits]` changes them. Going over either is an error, never a pass.
- Cleanup deletes only items whose names carry the run's id.

### Plugin and Action

- The plugin's `doctor`, `plan_run` and `cleanup` tools take `adapter_config`, a config file
  inside the project folder.
- The Action takes `adapter-config`. Credentials the config reads come from the step's `env` and
  are masked in the log.

### Other changes

- The cleanup command that `run` prints after an incomplete cleanup now includes `--model`.

## 0.2.0

### Claude Code plugin

- `plugin/` is a Claude Code plugin, installed from this repository as a marketplace. Its commands
  are `/leak-dye:demo`, `/leak-dye:run`, a guided run that shows the plan and asks before it
  changes anything, and `/leak-dye:byhand`. A skill explains how to read a result.
- Its MCP server uses only Python's standard library and starts on Python 3.8. A setup tool
  installs the kit into the plugin's data folder, pinned to this release's commit by
  `plugin/kit/uv.lock`.
- Each tool states whether it changes anything. A run carries out only a plan made by `plan_run`,
  and refuses an address that does not look like a test space unless you confirm it is one.

### GitHub Action

- The repository is a GitHub Action (`action.yml`). It runs the kit from its own checkout, writes
  the plan to the log before a real run, and sets `verdict`, `exit-code`, `run-id` and the paths of
  the report, transcript, JSON and JUnit files. An error is never a pass.
- A self-test workflow runs the checks, starts the plugin's server on Python 3.8, then runs the
  Action on the built-in samples, an unreachable assistant and a public address.

### Running

- `leakdye plan` writes what a run will add, change and ask, changing nothing, and
  `leakdye run --plan` carries out that plan, once.
- `doctor`, `plan` and `run` warn when the address does not look like a test space.
- On Open WebUI, a run lists the knowledge bases and files before it starts and after cleanup, and
  reports any that went missing.
- `leakdye standin --host` listens on another address, such as a container network's gateway.
- `python -m leakdye` works like the `leakdye` command.

### Output

- Any copy of the token, even one a server quotes back, is replaced by `[token]` in the transcript,
  on the terminal and in everything built from the transcript.
- The CI step summary starts with the verdict sentence.
- Reports and compare pages from 0.1.0 transcripts rebuild byte for byte.

## 0.1.0

The first public release.

### Checks and results

- Ten checks: delete a file, delete a folder, remove from one of two collections, add twice and
  then delete, delete at the source and sync, replace by editing, replace by uploading again, add a
  new document, ask about a fact never planted, and restrict to one person. Each way of removing or
  changing a document is checked on its own.
- Plain text matching decides every result: passes, fails, needs review or not tested, with exit
  codes 0, 1, 2 and 3, plus 4 for an error and 130 when stopped.
- A figure repeated only from the same conversation's history is reported as its own finding, not
  as a fail.

### Running

- `leakdye demo` runs every check against a built-in sample, leaky or careful, on a simulated
  clock.
- `leakdye run openwebui`, with `doctor`, `cleanup` and `compare`. The Open WebUI adapter tests
  `delete:file`, `delete:folder` and `replace:edit`.
- `leakdye run byhand` for assistants you manage in their own pages: you add, delete and edit the
  documents, and questions go over the chat address or are pasted.
- `leakdye standin`, a stand-in model server for chat and embeddings, so an assistant can be tested
  with no model and no key.
- Other assistants plug in through the `leakdye.adapters` entry-point group.

### Output

- A self-contained HTML report for each run and a compare page for two runs. Both rebuild byte for
  byte from the transcripts.
- `--json` and `--junit` files, and a summary table in `$GITHUB_STEP_SUMMARY` when it is set.
- `leakdye show` prints every question and answer of a run, or of one check.

### Evidence

- The known-answer test: Open WebUI 0.11.3 fails folder deletion and 0.11.4 passes, both over its
  API and by hand. The runs are in `evidence/`.

The kit was called tracer while it was built. Its transcripts (`tracer-transcript/1`) still read.
