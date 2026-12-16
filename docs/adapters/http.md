# The http adapter

The `http` adapter tests any assistant that has an HTTP API with JSON replies. You describe the API
in one TOML file: which requests set up a test space, add a document, delete or change it, ask a
question and clean up. No Python is needed.

```console
$ export LEAKDYE_TOKEN=...                           # and any other variable your [auth] reads
$ leakdye doctor http --config assistant.toml        # checks the config and the connection
$ leakdye plan http --config assistant.toml          # what a run will do; changes nothing
$ leakdye run --plan leakdye-plan-<run id>.json      # every check the config maps
$ leakdye cleanup http --config assistant.toml <run id>   # after a crash
```

[`examples/openwebui.toml`](../../examples/openwebui.toml) is a complete, commented config for Open
WebUI 0.11. With it, the http adapter sends the same requests as the built-in `openwebui` adapter,
and on the in-memory Open WebUI in the tests the two record the same events. On Open WebUI 0.11.3
and 0.11.4 it gives the same known-answer result as the built-in adapter; the runs are in
[`evidence/openwebui-http/`](../../evidence/openwebui-http/). Start from it.

Python 3.11 or later is needed, for its TOML reader.

## How a run uses the config

A run first makes its test space with `[[space]]`, such as a knowledge base or a collection. It
plants one invented figure per check, each in its own test document, and for each document it:

1. runs `[[place]]` to make the document's folder, for assistants with folders;
2. runs `[[add]]` to add the document;
3. asks with `[ask]` until the figure is answerable, then runs the check's `[[remove.<path>]]` or
   `[[change.<path>]]`;
4. asks again until the deadline, and records each answer and its sources.

At the end it runs `[[cleanup]]`, which finds the run's items by name and deletes them, and, if
the config has `[[inventory]]`, checks that everything else the account could see is still there.

Each step is a list of requests. A request can capture values from its reply, such as a new id,
and later requests use them.

## The blocks

| Block | Required | What it holds |
|---|---|---|
| `[assistant]` | yes | `name` (shown in reports), `url` (`--url` overrides it), optional `version = { get = "...", value = "$.path" }` |
| `[auth]` | no | `headers`, each value built from environment variables only: `"Bearer {env.LEAKDYE_TOKEN}"` |
| `[limits]` | no | `timeout_s` (default 60, at most 600), `max_response_bytes` (default 5000000) and `max_request_bytes` (default 1000000) |
| `[paths]` | no | `not_offered` and `untested`: check id = the reason, shown in the report |
| `[[check]]` | no | For `doctor` only: a `get` request, a `show` path and a `label` |
| `[[space]]` | no | Once per run: make the test space |
| `[[place]]` | no | Once per folder |
| `[[add]]` | yes | Add one document |
| `[[add_again]]` | no | For `delete:twice`: add the same stored document a second time |
| `[[remove.file]]`, `[[remove.folder]]`, `[[remove.twice]]` | at least one remove or change | Delete a document by that path |
| `[[change.edit]]`, `[[change.upload]]` | | Replace a document by that path |
| `[ask]` | yes | Ask one question and read the answer |
| `[[cleanup]]` | yes | List items, match the run's by name, delete them |
| `[[inventory]]` | no | List everything the account can see, for the footprint check |

The blocks you write decide the checks: `remove.file` gives `delete:file`, `remove.folder` gives
`delete:folder`, `remove.twice` gives `delete:twice`, `change.edit` gives `replace:edit` and
`change.upload` gives `replace:upload`. A check with no block is reported as not tested, "This
config does not map it", unless `[paths]` gives another reason.
`delete:shared`, `sync:source` and `access` are not tested by this adapter yet.

### Adding a document twice

`delete:twice` adds one document twice, removes it, and checks that no copy still answers. It
works in one of two ways:

- **Two uploads.** Without `[[add_again]]`, `[[add]]` runs twice, so the assistant stores two
  copies, and `[[remove.twice]]` runs once for each copy.
- **The same stored document, added again.** With `[[add_again]]`, `[[add]]` runs once and
  `[[add_again]]` runs after it, using what `[[add]]` captured. A person removes one stored
  document once, so `[[remove.twice]]` runs once, with the captures of both steps.

```toml
[[add_again]]                       # attach the stored file to the workspace a second time
post = "/api/v1/workspace/{slug}/update-embeddings"
json = { adds = ["{docpath}"] }
```

Use the second way when the assistant lets the same stored file be attached twice. Two uploads
give two stored files, each removed on its own, and miss a bug in how one removal clears every
attachment. `[[add_again]]` needs `[[remove.twice]]`. The report's note on the assistant says
when a config adds the same document again.

### A request

```toml
[[add]]
post = "/api/v1/files/?process=true"        # one of get, post, put, patch, delete
multipart = { file = { filename = "{doc.filename}", text = "{doc.text}", type = "text/markdown" } }
headers = { X-Request-Source = "leak-dye" } # optional; never credentials
capture = { file = "$.id" }                 # name = JSON path into the reply
```

- The address is a path on the assistant's address, starting with one `/`. A full URL is refused,
  so the credentials never go to another host.
- The body is one of `json` (any TOML value), `form` (text values) or `multipart` (text fields, or
  a file as `{ filename, text, type }`). `get` takes no body, and `delete` takes only `json`.
- A body larger than `max_request_bytes` is an error, and the request is not sent. No request body
  is written to the transcript, the terminal or the reports.
- A reply other than 2xx stops the step with the status and the first 200 characters of the
  reply. A capture that matches nothing also stops it.

### `[ask]`

```toml
[ask]
post = "/api/chat/completions"
json = { model = "{model}", stream = false, messages = "{messages}" }
answer = "$.choices[0].message.content"     # the reply's text; required
sources = "$.sources[*].metadata[*].name"   # the cited file names; optional
conversation = "history"                    # history, id or none
```

- `history`: the kit keeps each conversation and sends it all in `{messages}`, as a list of
  `{ role, content }`.
- `id`: the assistant keeps the conversation. `{conversation}` is empty for the first question;
  `conversation_id = "$.path"` reads the id from the first reply, and later questions send it.
- `none`: every question is a new conversation.

Ask for a whole reply, not a stream. Without `sources`, the kit records no sources for any answer.

### `[[cleanup]]`

```toml
[[cleanup]]
list = { get = "/api/v1/files/?page={page}", items = "$.items", total = "$.total", pages = true }
match = { name = "$.filename", starts_with = "{space}-" }
delete = "/api/v1/files/{item.id}"
```

`list` reads every page (with `pages = true` and `{page}` in the address) until a page is empty,
repeats the last one, or `total` items are read. `match` reads each item's name and keeps the
items whose name equals, or starts with, a value that must include `{space}` or `{run}`. So
cleanup can delete only what the run added. `delete` is a path or a full request, run for each
match, with `{item.…}` from the listed item, such as
`delete = { delete = "/api/v1/documents", json = { names = ["{item.name}"] } }`.

`[[inventory]]` lists the same way, and `id = "file {item.id}"` names each item.

## Variables

| Variable | Where | Value |
|---|---|---|
| `{run}`, `{space}` | the run's steps and `[[cleanup]]` | the run id, and `leakdye-<run id>` |
| `{model}` | the run's steps, `version` and `[[check]]` | the value of `--model` |
| captures from `[[space]]` | after the request that captures them | such as `{kb}` |
| `{place}`, captures from `[[place]]` | `[[place]]`, add, remove, change | the folder's name, and values such as `{folder}` |
| `{doc.filename}`, `{doc.text}`, `{doc.title}`, `{doc.id}` | add, remove, change | the test document; in a change, the new version |
| captures from `[[add]]` | `[[add_again]]`, remove, change | such as `{file}`; a change can capture new values |
| captures from `[[add_again]]` | `[[remove.twice]]` | such as `{link}` |
| `{question}`, `{messages}`, `{conversation}` | `[ask]` | see above |
| `{page}`, `{item.…}` | lists, cleanup, inventory | the page number, and a listed item's fields |
| `{env.NAME}` | `[auth]` only | the environment variable `NAME` |

A value that is exactly one variable keeps its JSON type: `messages = "{messages}"` sends a list
and `id = "{file}"` sends a number if the captured id was one. A variable inside longer text is put
in as text, and in the address it is URL-encoded. `{{` and `}}` are literal braces. A variable
that has no value at that step is refused when the config loads, before anything is sent.

## JSON paths

A small subset, read by a parser; nothing in a path is run as code.

| Path | Matches |
|---|---|
| `$` | the whole reply |
| `$.a.b` | key `b` inside key `a` |
| `$.a[0]`, `$.a[-1]` | the first, or last, item of a list |
| `$.a[*].b` | `b` in every item of `a` (or every value, if `a` is a table) |
| `$["key with spaces"]` | a key in quotes; `\` escapes the next character |

A path that matches nothing gives an empty list for `sources` and `items`, and an error for
`capture`, `answer` and `version`.

## Credentials

- `[auth]` reads credentials from environment variables, through `{env.NAME}`. When the config
  loads, the kit refuses an `[auth]` header that reads no environment variable, `{env.…}` anywhere
  outside `[auth]`, and a credential header anywhere else: `Authorization`, `Proxy-Authorization`,
  `Cookie`, `Api-Key`, `X-Api-Key`, or a name ending in `-key`, `-token` or `-secret`. It cannot
  tell a secret typed into a request body, so keep them out of the file.
- Every value read from the environment is replaced by `[token]` in the transcript, the terminal,
  the report, the JSON, the JUnit file and the CI summary, even when the assistant quotes it back.
- Requests go only to the one address. A redirect to another scheme, host or port is not
  followed.
- Over plain `http://`, `[auth]` headers go only to this machine or a private network. For another
  host, use https, or pass `--set allow_plain_http=yes` if you mean it. The check reads the address
  and what its name resolves to; it guards against mistakes, not against someone who controls your
  network's names.
- A request that takes longer than `timeout_s`, or a reply larger than `max_response_bytes`, is an
  error. An error is never a pass.
- The transcript records the config's file name and SHA-256 hash, not its contents. A plan records
  them too, and `run --plan` refuses a config that has changed since.

## doctor

`leakdye doctor http --config FILE` checks the config, reaches the assistant's `version`, runs each
`[[check]]`, and lists items left from earlier runs. If `[ask]` needs nothing from `[[space]]`, it
asks one test question and shows what `answer` and `sources` read from the reply, so you can fix a
wrong path before a run adds anything. It adds no documents. An assistant that saves conversations
keeps that one question.

## Not covered

Streaming replies, OAuth flows and token refresh, cookie or browser logins, GraphQL, and the checks
listed above as not tested yet. For an assistant with no usable API, `leakdye run byhand` runs the
same checks with you doing the steps in its own pages.
