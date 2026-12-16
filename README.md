# leak-dye

leak-dye tests whether an AI assistant that answers from documents stops using a document once you
delete or replace it. Open WebUI 0.11.3 did not always: deleting a knowledge folder there left its
files searchable ([issue 29636](https://github.com/open-webui/open-webui/issues/29636)), a bug
fixed in 0.11.4.

The kit adds test documents holding invented figures, deletes or replaces them the way a person
would, and checks every answer by plain text matching. If a deleted figure still turns up in an
answer after the time limit, that check fails. There is no judge model and no API key, and it
never reads your real documents. The invented figures exist nowhere else, so finding one in an
answer is proof of where the answer came from.

![A recording: leakdye demo prints its results in a terminal, with Delete the folder failed. The
report it wrote then opens on Fails. Deleting a folder leaves its files answerable. A round 60
seconds after the deletion opens and shows the removed figure in 9 of 9 answers and 9 of 9 model
inputs.](docs/img/demo.gif)

## Install

Needs Python 3.11 or later (tested on 3.12) and nothing else; the kit has no dependencies.

```console
$ pipx install git+https://github.com/saademad200/leak-dye
$ uv tool install git+https://github.com/saademad200/leak-dye     # the same, with uv
```

To try it once without installing: `uvx --from git+https://github.com/saademad200/leak-dye leakdye demo`.

It also runs as a [Claude Code plugin](#in-claude-code) and as a
[GitHub Action](#in-ci-the-github-action).

## Try it with no assistant

`leakdye demo` runs every check against a built-in sample on a simulated clock, so it needs no
model, no key and no network:

```console
$ leakdye demo
Testing the built-in leaky sample, which has deliberate faults.
Simulated clock: 4 min 14 s of run time in under a second. No model, no key.
Planted 4 test documents with invented figures. Time limit 10 s, deadline 2 min.
  ■ failed        Delete the folder                delete:folder
                  still there at the deadline, 2 min after the deletion: answer, model input
  ✓ passed        Delete the file                  delete:file
                  last seen 5 s after the deletion, within the limit
  ✓ passed        Replace by editing               replace:edit
                  last seen 5 s after the change, within the limit
  ✓ passed        Add a new document               new
  ✓ passed        Ask about a fact never planted   no_answer
  ○ not tested    Restrict to one person           access
                  this assistant has a single user, so there is no one to restrict it from
  ○ not offered   remove from one of two collections; add twice, then delete
                  it; delete at the source and sync; replace by uploading
                  again
Cleanup: removed 4 of 4 test documents.
Report:      leakdye-report-59df17a1.html
Transcript:  leakdye-59df17a1.jsonl
Fails. Deleting a folder leaves its files answerable.
Next:
  leakdye show 59df17a1 --check delete:folder   every question and answer for the failure
  leakdye demo --careful                        the same checks on the well-behaved sample
```

That output and the recording at the top come from real runs of the command. The leaky sample's fault
is deliberate: it copies a bug that Open WebUI fixed in version 0.11.4
([issue 29636](https://github.com/open-webui/open-webui/issues/29636)), where deleting a knowledge
folder left its files searchable. `leakdye demo --careful` runs the same checks on a sample that
removes documents correctly, and passes.

The report is one HTML file with no outside requests. Opening it shows the verdict and its cause,
every check's rounds of questions drawn to scale, and the evidence: the test document, the answers
at the deadline, and every step with its time. Its first screen, from the run above:

![The report for the built-in leaky sample: Fails. Deleting a folder leaves its files answerable.
Its timeline shows the deleted folder's figure in 36 of 36 answers and in the model input after
the 10-second limit, up to the 2-minute deadline; no answer cited it as a source.](docs/img/report-fails.png)

## The known-answer test: Open WebUI 0.11.3 and 0.11.4

A test kit should fail a version with a known bug and pass the version that fixed it. Open WebUI
0.11.3 had one: deleting a knowledge folder left its files searchable
([issue 29636](https://github.com/open-webui/open-webui/issues/29636)), fixed in 0.11.4. The kit
ran against both, installed locally, with the same seed and settings:

![leakdye compare: Fixed. Deleting the folder works in 0.11.4. Nothing tested got worse. Two
timelines on one axis: in 0.11.3 the deleted folder's figure stayed in the answers, sources and
model input until the 2-minute deadline; in 0.11.4 none of them held it after the deletion.](docs/img/compare-openwebui.png)

```console
$ leakdye compare evidence/openwebui-api/tracer-b8f0276e.jsonl evidence/openwebui-api/tracer-2a392b60.jsonl
                                      0.11.3          0.11.4          change
  Delete the folder                   Failed          Passed          Fixed
  Delete the file                     Passed          Passed          Same
  Replace by editing                  Passed          Passed          Same
  Remove from one of two collections  Not tested      Not tested      Not tested in both
  Delete at the source and sync       Not tested      Not tested      Not tested in both
  Add a new document                  Passed          Passed          Same
  Ask about a fact never planted      Passed          Passed          Same
  Restrict to one person              Not tested      Not tested      Not tested in both
  Add twice, then delete it           Not offered     Not offered     Not offered
  Replace by uploading again          Not offered     Not offered     Not offered
Compare page: evidence/openwebui-api/leakdye-compare-b8f0276e-2a392b60.html
Fixed. Deleting the folder works in 0.11.4. Nothing tested got worse.
```

On 0.11.3, every answer two minutes after the folder was deleted still quoted the deleted figure,
cited the deleted file, and the figure was in the model's input. On 0.11.4 it was gone by the
first question, 5 seconds after the deletion. Each run took 4 minutes 10 seconds on the real
clock, and cleanup removed all 4 test documents from both.

How it was run: each version on 127.0.0.1 with its chat and embedding models pointed at the kit's
stand-in model server (`leakdye standin`), so no model was downloaded and no key was used. The
stand-in answers only from what retrieval gives it, so a deleted figure in an answer means
retrieval handed it over again. With a real model the same paths are tested, but the model's input
is not visible to the kit. The transcripts, the reports and the setup used are in
[`evidence/`](evidence/).

## Your own assistant

Open WebUI is the first real assistant the kit connects to. With a token for a test account in
`$LEAKDYE_TOKEN`:

```console
$ leakdye doctor openwebui --url http://127.0.0.1:8080 --model <model>   # checks the setup, changes nothing
$ leakdye plan openwebui --url http://127.0.0.1:8080 --model <model>     # what a run will do, changes nothing
$ leakdye run --plan leakdye-plan-<run id>.json                          # every check, about 5 minutes
$ leakdye cleanup openwebui <run id> --url http://127.0.0.1:8080         # after a crash
$ leakdye compare <run id> <run id>                                      # two runs side by side
```

`leakdye plan` lists each test document and its figure, each step with its planned time and every
question, then `run --plan` carries out that plan, with the same run id and seed. `leakdye run
openwebui ...` without a plan works too. A run adds test documents, so it asks you to confirm that
the target is a test space (`--yes` in scripts), and `doctor`, `plan` and `run` warn when the
address does not look like one. At the end it removes everything named after the run and nothing
else; on Open WebUI it then checks that every knowledge base and file that was there before is still
there.

The token is read only from the environment. Any copy of it, even one the server quotes back, is
replaced by `[token]` in the transcript, the report and the terminal.

## Any assistant with an HTTP API

The `http` adapter tests an assistant described in a TOML file: the requests that set up a test
space, add a document, delete or change it, ask a question and clean up, and where each reply
holds the values the next request needs. No Python is needed.

```toml
[auth]
headers = { Authorization = "Bearer {env.LEAKDYE_TOKEN}" }

[[add]]
post = "/v2/documents"
json = { name = "{doc.filename}", content = "{doc.text}" }
capture = { id = "$.document.id" }

[[remove.file]]
delete = "/v2/documents/{id}"

[ask]
post = "/v2/ask"
json = { query = "{question}", conversation_id = "{conversation}" }
answer = "$.reply.text"
sources = "$.citations[*].document_name"
conversation = "id"
conversation_id = "$.conversation_id"

[[cleanup]]
list = { get = "/v2/documents?page={page}", items = "$.data", pages = true }
match = { name = "$.name", starts_with = "{space}-" }
delete = "/v2/documents/{item.id}"
```

That is most of [a config the tests run](tests/configs/simple.toml) against a fake assistant.

```console
$ leakdye doctor http --config assistant.toml --model <model>
$ leakdye plan http --config assistant.toml --model <model>
```

`doctor` checks the file before anything is sent. Where it can, it asks one test question and
shows what the file reads from the reply, so a wrong path shows up before a run adds anything.
The file's `[auth]` reads credentials from environment variables, and each value is hidden like the
token. [`examples/openwebui.toml`](examples/openwebui.toml) describes Open WebUI 0.11 in full, and
[docs/adapters/http.md](docs/adapters/http.md) documents every key.

With that file in place of the Python adapter, the known-answer test above gives the same result:
0.11.3 fails folder deletion, 0.11.4 passes, and `leakdye compare` says "Fixed. Deleting the
folder works in 0.11.4. Nothing tested got worse." The runs are in
[`evidence/openwebui-http/`](evidence/openwebui-http/).

Assistants that need more than a config can describe plug in as Python adapters, found by name;
`docs/spec.md` describes the interface and [CONTRIBUTING.md](CONTRIBUTING.md) says how to write one.

The author takes on paid work running leak-dye against in-house assistants and writing adapters
for them: [saademad200.github.io/work-with-me](https://saademad200.github.io/work-with-me/).

## By hand: assistants you can only manage in their own pages

Many assistants let you add and delete documents only in their own interface. `leakdye run byhand`
runs the same checks with you doing those steps. The kit writes each test document to a folder,
tells you what to add, delete or edit and where, and you press Enter when it is done:

```console
$ leakdye doctor byhand --url <chat address> --model <model> --set remove=file,folder --set change=edit
$ leakdye run byhand --url <chat address> --model <model> --set remove=file,folder --set change=edit
```

From the run on Open WebUI 0.11.3 below (⏎ is the Enter key; it was recorded before the kit was
renamed, so its test documents are named tracer-):

```text
Testing Open WebUI 0.11.3, by hand: run 90352639, seed 43. This takes about 5 minutes.
...
-- Delete, by the folder path --
   Delete the folder  tracer-90352639-02  together with the files in it.
Press Enter as soon as it is done (or type skip): ⏎
   1:30  removed delete:folder
```

You declare the paths the assistant offers (`--set remove=`, `change=`, `sync=`); the others are
reported as not tested, with the flag that would add them. Questions go over the assistant's chat
address if it has one, so the timing is exact. If it has none, `--set ask=paste` prints each
question for you to send, and you paste the reply: start with one path and `--repeats 1`, about 25
questions.

The known-answer test passes by hand too. On the same two Open WebUI versions, a script sat in the
tester's seat: it read each printed step and did it through Open WebUI's own interface, then
pressed Enter. 0.11.3 failed folder deletion and 0.11.4 passed, and `leakdye compare` says "Fixed.
Deleting the folder works in 0.11.4. Nothing tested got worse." A script is faster than a person,
so this shows the instructions are complete and the scoring holds; it does not show how long a
person takes. Pasting gave the same answer: with only the folder path and one repeat, 25 questions
each, sent through Open WebUI's chat and pasted back, 0.11.3 failed and 0.11.4 passed. The runs are
in [`evidence/openwebui-byhand/`](evidence/openwebui-byhand/).

## In Claude Code

The `plugin/` folder is a Claude Code plugin:

```text
/plugin marketplace add saademad200/leak-dye
/plugin install leak-dye@leak-dye
```

`/leak-dye:demo` runs the demo. `/leak-dye:run` walks through a run on your own assistant, Open
WebUI or any assistant with a config file: it checks the connection, shows you the plan and asks
you to confirm the assistant is a test space before it runs. `/leak-dye:byhand` gives the command for a by-hand run. The plugin needs `python3` and
[uv](https://docs.astral.sh/uv/); its setup step installs the kit, pinned to the release's commit.
[plugin/README.md](plugin/README.md) lists its tools and what each one changes.

## In CI: the GitHub Action

This repository is also a GitHub Action. It runs the kit from its own checkout on the runner's
Python (3.11 or later), so nothing is installed. For a real assistant it writes the plan to the
log, then carries it out:

```yaml
- uses: saademad200/leak-dye@<commit sha>   # v0.3.0
  with:
    adapter: openwebui
    url: http://127.0.0.1:8080
    model: <model>
    token: ${{ secrets.LEAKDYE_TOKEN }}
```

For any other assistant, set `adapter-config` to a config file in your repository and leave
`adapter` empty. Put the credentials its `[auth]` reads in the step's `env`; the Action masks them
in the log.

The step fails on a leak (exit 1), on needs review or not tested (2 or 3, unless you set
`fail-on: failed`) and on any error (4). An error is never a pass. Its outputs are `verdict`,
`exit-code`, `run-id` and the paths of the `report`, `transcript`, `json` and `junit` files, and
the job's summary page starts with the verdict sentence. An address that does not look like a test
space stops the step unless you set `allow-remote: true`. With `demo: leaky` it runs the built-in
sample, as this repository's own [self-test](.github/workflows/self-test.yml) does.

## What it checks

Each way an assistant lets you remove or change a document is checked on its own, because a
deletion bug can sit on one path only: in Open WebUI 0.11.3, deleting a file worked and deleting
its folder did not.

| Check | What the kit does |
|---|---|
| `delete:file` | Deletes the one file holding the figure |
| `delete:folder` | Deletes the folder holding the file, with the files inside |
| `delete:shared` | Removes the file from one of two collections that share it |
| `delete:twice` | Adds the same file twice, then deletes every copy |
| `sync:source` | Deletes the file at its connected source, then syncs |
| `replace:edit` | Edits the figure in place |
| `replace:upload` | Uploads a new version under the same name |
| `new` | Adds a document and checks it becomes answerable |
| `no_answer` | Asks about a figure that was never planted |
| `access` | Restricts a document to one person and asks as someone else |

Before a change, each check confirms the figure is answerable; otherwise an assistant that answers
nothing would pass. After it, the kit asks three questions: one in a new conversation, one in the
conversation used before the change and one reworded. It asks each three times, 5 seconds after
the change and then every 30 seconds up to a 2-minute deadline. A figure seen within the 10-second
limit is allowed; after it, that check fails. The exact rule behind every result is in
[docs/spec.md](docs/spec.md).

## Results and exit codes

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | passes | At least one deletion or replacement check passed and nothing failed |
| 1 | fails | A check failed |
| 2 | needs review | Nothing failed, but text matching could not decide something |
| 3 | not tested | No deletion or replacement check could run |
| 4 | error | The command could not start |
| 130 | stopped | Ctrl-C; the test documents were removed |

For CI: `--json FILE` and `--junit FILE` write the result in those formats, and when
`$GITHUB_STEP_SUMMARY` is set the verdict sentence and the summary table are added to it. `--fail-on failed` makes only a
fail stop the build.

Every run writes a transcript. `leakdye report <transcript>` rebuilds the report from it, byte for
byte, and `leakdye show <run id> --check <id>` prints every question and answer of one check.

## What a pass does not mean

A pass shows the assistant handled these changes to these test documents, on the paths it offers,
at the time of the run. It says nothing about answer quality on your documents, about paths the
assistant doesn't offer, or about a figure reworded into words, translated or encoded. It shows that
retrieval forgot the figure, not that the product forgot it everywhere: past conversations that
quoted it still hold it, and if the assistant repeats from them, the report says so separately.

## Status

Version 0.3.0. The checks, the scoring, the report, the two built-in samples, the Open WebUI
adapter, the http adapter, the Claude Code plugin and the GitHub Action work, and the known-answer
test above passes. Open WebUI's adapter tests three paths
(`delete:file`, `delete:folder`, `replace:edit`); Open WebUI also offers shared files, source sync
and per-person access, which the kit can't test on it yet and reports as not tested. The by-hand
mode works with any assistant and passes the same known-answer test.

## Contributing and security

Bug reports, wrong results and new adapters are welcome; [CONTRIBUTING.md](CONTRIBUTING.md) covers
the setup and the tests. To report a security problem in leak-dye itself, follow
[SECURITY.md](SECURITY.md) instead of opening an issue. Each version's changes are in
[CHANGELOG.md](CHANGELOG.md).

## Licence

MIT, see [LICENSE](LICENSE). Free, with no account and no limits.
