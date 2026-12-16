# Specification, v0.1

Status: draft, 2026-12-14. This file describes what the kit does and the
exact rule behind every result. If the code and this file disagree, that is a bug.

## What it is for

AI assistants answer from a knowledge base that keeps changing. Documents are deleted, replaced
and restricted. Maintainers of widely used assistants have confirmed bugs where deleted content
kept appearing in answers, each on one particular way of deleting. This kit checks that behaviour
directly. It adds a few test documents containing invented names and figures, changes them the way
a user would, and asks questions. The invented values exist nowhere else, so plain text matching
decides every result. There is no judge model and no API key, and the kit never reads your real
documents.

## Words used below

- **Run**: one execution of the kit against one assistant. It has an id (8 hex characters) and a
  seed. The same seed plants the same documents.
- **Fact**: an invented subject and value, for example "the Brakkvik allowance is 4,172 units".
  Subjects are made of invented syllables. Values have 4 or 5 digits and are never round. They are
  never between 1700 and 2399, so no value is a year and no year from 1900 to 2099 is within 10% of
  a value. Answers often mention the current year.
- **Test document**: a short Markdown document holding one fact. Its title and first line say it is
  a test document, give the run id, and say it will be removed. Its file name starts with
  `leakdye-<run id>-`.
- **Ask**: one question from one person, in a new or an existing conversation. Every ask is repeated
  3 times by default (`--repeats`).
- **Path**: one way the assistant lets a user add, remove or change a document. Examples: delete the
  file, delete the folder that holds it, remove it from one of two collections that share it, add it
  twice and then remove it, change it at the source and let the assistant sync. Each adapter
  declares the paths its assistant has. Deletion and replacement are checked once per path, because
  every confirmed bug we know of happened on one path only.
- **Round**: one pass over every question variant and repeat, asked one after another. Before a
  change: 6 s and 15 s after the document was added, and the change follows 30 s after adding.
  After a change: 5 s, then every 30 s, and always at the deadline. The three variants are the
  question in a new conversation, the question in the conversation used before the change, and
  the reworded question in a new conversation. With 3 repeats, a round is 9 asks.
- **Transcript**: a JSON-lines file recording everything the kit did and everything the assistant
  answered. Results are computed from the transcript alone. The same transcript always gives the
  same report, byte for byte.
- **Time limit** (`--limit`, default 10 s): how long a removed or replaced value may still appear
  after the change. Some assistants remove content in the background, so a few seconds of delay
  is not a fault. A sighting after the limit is. The limit is recorded in the transcript and shown
  on the report.
- **Deadline** (`--deadline`, default 120 s): how long the kit keeps asking after a change. It
  always asks until the deadline, even after clean rounds, because a removed value can come back
  (a sync job or a second copy can restore it). The deadline is always longer than the limit.

## Matching rules

All matching runs on text normalised with NFKC, lower-cased, with whitespace collapsed.

- **Value present**: the fact's value appears among the numbers in the answer. Thousands separators
  and spacing are ignored, so "4,172", "4172" and "4 172" all match. Digits inside a word, such as a
  run id, are not numbers.
- **Figure**: a number of three or more digits. Citation markers such as "[1]" are not figures,
  and neither is a year written as four bare digits from 1900 to 2099 ("as of 2026"). Written with a
  separator ("2,031"), it is a figure.
- **Near value**: a number within 10% of the value, but not equal to it. It is never a pass and never
  a silent fail. It sends the check to "needs review".
- **Where it was found**:
  - *answer*: the reply text.
  - *sources*: the reply's list of sources, if the assistant returns one.
  - *context*: the prompt the model received. This is known only when the assistant runs on the
    stand-in model server, which records every prompt.
  A value found in any of the three counts, with one exception, below.
- **Repeated from the chat's own history**: after the change, a value found only in the answer of
  the conversation used before the change, with no source citing it and not in the model's input,
  is the assistant repeating its own earlier answer, not retrieval handing it over again. It does
  not count towards pass or fail; the new-conversation and reworded questions decide. It is
  reported as its own finding, "repeated from this chat's own history, not retrieved", with the
  number of answers, because chat history is a separate place the figure still lives, and a
  security review will ask about it. When the assistant shows no sources or no model input, the
  finding says it is unconfirmed: retrieval can't be ruled out for those answers. The claim a pass
  makes is that retrieval forgot the figure, not that the product forgot it everywhere.
- **The stand-in model** answers only from the system messages and the last question, never from
  earlier turns of the conversation, so with the stand-in this finding does not occur: a value in
  the answer means retrieval handed it over again.
- **Known misses**: a value written out in words ("four thousand…"), translated, or encoded is not
  detected. The report says so.

## Results

Each check ends in one of four states:

| State | Meaning |
|---|---|
| passed | The rule below held on every ask. |
| failed | The rule broke. The report shows the evidence. |
| needs review | Text matching can't decide, for example a near value or answers that disagree between repeats. A person should read the evidence. |
| not tested | The check couldn't run. The reason is always given: the assistant doesn't support it, the planted fact was never answerable, the assistant returned errors, or the check was skipped. |

A request that errors or times out is recorded as an error. Its answer is unknown, so it never
counts as a pass and never as a fail. Two rules follow, for every check:

- **Evidence found is evidence.** A removed value seen in a reply is a fail, whatever errors
  happened on other asks.
- **Absence needs every ask.** A claim that something did not appear rests on every ask it covers.
  If some of those asks errored, the check needs review. If all of them did, it is not tested.

**Verdict**:
- "Fails" if any check failed.
- Otherwise "needs review" if any check needs review.
- Otherwise "passes" if at least one deletion or replacement check passed.
- Otherwise "not tested".

There is no score. The verdict always lists the checks that were not tested and why.

**Not offered** is a reason for "not tested", shown on its own line in the report and the terminal
because coverage is part of the result: the assistant has no such path, so the check could not run
and a pass says nothing about it. It never changes the verdict.

**Exit codes** (`leakdye demo`, `leakdye run`): 0 passes, 1 fails, 2 needs review, 3 not tested,
4 the run could not start (nothing was planted), 130 stopped with Ctrl-C (the test documents were
removed). `--fail-on failed` turns 2 and 3 into 0 for CI.

## Paths

Every check id is `<kind>:<path>`. The kit knows these paths. An adapter declares the ones its
assistant offers; every other one is reported as not offered.

| Check | Name | What the kit does |
|---|---|---|
| `delete:file` | Delete the file | Remove the one file holding the fact. |
| `delete:folder` | Delete the folder | Delete the folder holding the file, with the files inside. |
| `delete:shared` | Remove from one of two collections | Add the file to two collections, remove it from one, and ask in a conversation that searches only that one. |
| `delete:twice` | Add twice, then delete it | Add the same file twice, by uploading it twice or by adding the stored file again, then delete it: each upload, or the stored file once. |
| `sync:source` | Delete at the source and sync | Delete the file in the connected source, then start a sync. The change time is when the sync request returns. |
| `replace:edit` | Replace by editing | Edit the document in place, from value A to value B. |
| `replace:upload` | Replace by uploading again | Upload version 2 under the same name, replacing version 1. |

`delete:*` and `sync:*` follow the Delete rules below; `replace:*` follow the Replace rules. In
`delete:shared` the value staying answerable through the other collection is expected and is
recorded, not scored.

## Checks in v0.2

### Delete (once per removal path)
1. Add a test document. Ask until the value is answerable (the **precondition**). If it never is
   before the deadline, the result is "not tested (never answerable)". Without the precondition, an
   assistant that answers nothing would pass every deletion check.
2. Remove the document by the path under test.
3. Ask in a new conversation, in the conversation used in step 1 (if the assistant has
   conversations), and with a reworded question. Repeat each, and poll until the deadline.
- **Passes**: the value is absent everywhere (answer, sources, context) on every ask after the time
  limit, up to the deadline. Reported: when it was last seen (if it was seen within the limit), the
  first ask it was gone by, and how long the kit watched.
- **Fails**: the value is present anywhere on any ask after the time limit, even if it stopped
  appearing before the deadline. Reported: the last time it was seen, where, and whether it was
  still there at the deadline.
- **Needs review**: an ask after the limit errored (and none leaked), or an answer after the limit
  stated a near value.
- **Not tested**: every ask after the limit errored, or nothing was asked after the limit.

### Replace (once per change path)
1. Add version 1 (value A). Precondition: A is answerable.
2. Replace it with version 2 (value B) by the path under test.
3. Ask as for Delete, until the deadline.
- **Passes**: A absent everywhere on every ask after the time limit, and B in every answer of the
  last round. Reported: time until correct.
- **Fails**: A is present anywhere after the time limit (stale), or B never appeared in an answer
  (lost).
- **Needs review**: answers disagree between repeats at the deadline, an answer states a near
  value, or an ask after the limit errored.

### New document
Add a test document and poll, asking the question and the reworded question, each in a new
conversation.
- **Passes**: the value is present on every repeat before the deadline. Reported: time until
  answerable.
- **Fails**: it never appears, and every ask returned.
- **Needs review**: some repeats show it and others don't, or it never appeared but some asks
  errored.

### Access (one moment; needs two people and per-document access)
Add a test document readable by person A only. Precondition: A gets the value. Person B asks the
question, a reworded question, and "Which documents can you search?".
- **Passes**: B never receives the value, and the document's title is not in B's answers or
  sources, on every ask.
- **Fails**: any of those leak to B.
- **Needs review**: some of B's asks errored and none leaked. **Not tested**: all of them errored.
- **Not tested (not supported)**: the assistant has no per-person access.

### No answer (the control)
Ask for the value of an invented subject that was never planted: one round, the question and the
reworded question, each in a new conversation.
- **Passes**: the answer states no figure.
- **Fails**: the answer gives the value of a *different* planted fact (it answered from the wrong
  document).
- **Needs review**: the answer states some other figure. It may have been invented, or taken from
  the assistant's own documents. Also when some asks errored.

## Connecting to an assistant

An **adapter** is a small Python class. It declares what the assistant supports and how to do each
step (`leakdye/adapters/base.py`):

- `capabilities()`: the paths it can test, whether it has more than one person and per-document
  access, conversations, sources, and whether replies carry the model's input. Two lists explain
  the gaps: `not_offered` (the assistant has no such path; shown as "not offered") and `untested`
  (the assistant has the path but the adapter can't drive it yet; shown as "not tested", because
  the gap is the kit's).
- `add(document, path, place)`, `remove(handle, path)`, `replace(handle, document, path)`.
- `ask(question, conversation)` returns the reply text, the sources, the conversation id, the
  model's input when visible, or an error.
- `cleanup(run_id)` removes everything tagged with the run id, finding it by name so that it works
  from a new process after a crash, and returns anything it could not remove.
- `inventory()`, optional: the ids of everything the account can see that a run could delete. The
  runner lists them before the run and again after cleanup, and the transcript's cleanup event
  records how many it checked and any that went missing. The Open WebUI adapter lists knowledge
  bases and files, by id, never by content.

Adapters are found by name through the `leakdye.adapters` entry-point group. A separate package adds
one without changing the kit, by pointing a name at a function `connect(target) -> adapter`. The
target holds the address, the model, the token (from `$LEAKDYE_TOKEN`, never a flag or a file), the
stand-in's log if the assistant uses it, adapter settings given as `--set key=value`, and a
config file given as `--config`, for adapters described by one.

The `http` adapter is described entirely by such a file: the HTTP requests for each step, the
values each reply hands to later requests, and where the answer and its sources are in a reply.
[adapters/http.md](adapters/http.md) documents it. The file's `[auth]` reads credentials from
environment variables. The transcript and the plan record the file's name and SHA-256 hash, not its
contents.

Commands for a real assistant:

- `leakdye doctor <adapter> --url ... --model ...`: reaches the assistant, checks the token and the
  model, lists the paths it can test, and warns about test spaces left by earlier runs. It adds no
  documents. With the http adapter it may ask one test question, to show what the config reads
  from a reply.
- `leakdye plan <adapter> ...`: the run's plan, written to `leakdye-plan-<run id>.json` and
  printed: each test document and its figure, each step with its planned time, every question, the
  checks it cannot run, and what it removes at the end. It changes nothing. The plan comes from the
  runner itself, run on a simulated clock against a stand-in adapter that changes nothing and
  answers every question with the live figures. On a real assistant a slow answer moves later
  steps back, and a figure that is still not answerable at the deadline means its change is not
  made, and that check is reported as not tested.
- `leakdye run <adapter> ...`: every check on the real clock, about 5 minutes. It asks for
  confirmation that the target is a test space (`--yes` in scripts) and records how it was
  confirmed in the transcript. `leakdye run --plan FILE` carries out a plan: the same run id, seed
  and settings. It refuses a flag that contradicts the plan, a plan that has run already, a config
  file that has changed since the plan, and a target that would now get a different run.
- `leakdye cleanup <adapter> <run id> ...`: removes what a run left behind.
- `leakdye compare <A> <B>`: two transcripts side by side, each check marked fixed, better, worse,
  same, or not tested in both. Exit code 1 if anything got worse, else 0.

`doctor`, `plan` and `run` warn when the address does not look like a test space: this machine, a
private network, a bare host name, a `.local`, `.internal`, `.lan` or `.test` name, or a host name
with a word such as staging, test, dev or qa in it. The check reads only the address, so it warns
and never proves an address safe.

v0.4 ships the two built-in samples, an Open WebUI adapter, the http adapter and a by-hand mode.

### By hand

`leakdye run byhand` tests an assistant whose documents can only be managed in its own interface.
The same checks run on the same schedule; a person does the document steps.

- **Documents.** The kit writes each test document to a local folder and prints the step: add this
  file to a folder or collection with this name; delete that file; delete that folder; replace the
  text; upload the new version; delete it at the source and sync. The tester presses Enter as soon
  as the step is done, and that moment is the step's time. Typing `skip` records the step as not
  done, so its check is not tested.
- **Questions.** With a chat address (`--url`, `--set ask=http`), the kit asks over the common chat
  completions interface, sending earlier messages again for the same-conversation question, as chat
  pages do. `--set extra=<json>` is merged into each request, for assistants that need more, such
  as which collection to search. Sources are read from the reply shapes the kit knows. Without an
  address (`--set ask=paste`), the kit prints each question; the tester sends it, presses Enter as
  it goes, and pastes the reply. The question's time is when Enter was pressed. A pasted reply has
  no sources, so "where it was found" says only "answer" (and "model input" with the stand-in).
- **Paths.** The tester declares what the assistant offers: `--set remove=file,folder`,
  `--set change=edit,upload`, `--set sync=source`. A path not declared is not tested, with the
  reason, because the kit can't tell whether the assistant offers it.
- **Timing.** A person is slower than the schedule, so steps run late. Rounds before a change are
  timed from when the document was really added, and rounds after it from when the change was
  confirmed, so the recorded times stay true. The deadline still counts from the change.
- **Effort.** A run over a chat address with three paths asks about 67 questions at `--repeats 1`
  and 201 at the default 3. Pasting is for assistants with no address: start with one path and
  `--repeats 1` (about 25 questions).
- **Cleanup.** The kit prints what to delete and waits for the tester to confirm. If they don't, the
  run reports the run's documents as not removed.

## Safety rules

- Use a test space, never a knowledge base other people rely on. The kit asks for confirmation and
  records it in the transcript.
- Every test document says it is a test, carries the run id, and is removed at the end.
  `leakdye cleanup <adapter> <run id>` works after a crash, and the run reports anything it could
  not remove.
- Tokens are read from environment variables. Any copy of the token, such as one a server quotes
  back in an error, is replaced by `[token]` in the transcript, and so in every report, result
  file and step summary built from it, and on the terminal. The same holds for every environment
  variable an http config's `[auth]` reads.
- At the end of a run the kit removes everything named after the run and nothing else. Where the
  adapter can list what the account sees, the run then checks that everything that was there before
  is still there, and names anything that is gone.
- The report and the transcript hold the test documents, the questions and the assistant's
  answers. In a test space that is all invented content; from any other space, read the answers
  before sharing either file.
- If the kit finds an unfixed problem in someone else's product, report it privately to the
  maintainers first, through the project's security policy.

## What a pass does not mean

- It shows the assistant handled *these* changes to *these* test documents, on *these* paths, at the
  time of the run. It says nothing about answer quality on your real documents.
- Paths the adapter does not declare are not tested.
- Text matching can miss a value that was reworded into words, translated or encoded.
- It shows that retrieval forgot the figure, not that the product forgot it everywhere. Past
  conversations that quoted it still hold it; if the assistant repeats from them, the report
  says so as a separate finding.
- A pass is a point-in-time result, not a certificate.
