# tracer (working name)

A test kit for AI assistants that answer from documents. It adds test documents holding invented
figures, deletes or replaces them the way a person would, and checks every answer by plain text
matching. If a deleted figure still turns up in an answer after the time limit, that check fails.

There is no judge model and no API key, and it never reads your real documents. The invented
figures exist nowhere else, so finding one in an answer is proof of where the answer came from.

![The report for the built-in leaky sample: Fails. Deleting a folder leaves its files answerable.
A results table shows Delete the folder failed, still answered at the deadline 2 minutes after
deletion, while Delete the file and Replace by editing passed.](docs/img/report-fails.png)

## Try it

Needs Python 3.10 or later (tested on 3.12) and nothing else. From this folder:

```console
$ uv run tracer demo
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
Report:      tracer-report-8253df78.html
Transcript:  tracer-8253df78.jsonl
Fails. Deleting a folder leaves its files answerable.
Next:
  tracer show 8253df78 --check delete:folder   every question and answer for the failure
  tracer demo --careful                        the same checks on the well-behaved sample
```

That output and the screenshot above come from a real run of the command. The leaky sample's fault
is deliberate: it copies a bug that Open WebUI fixed in version 0.11.4
([issue 29636](https://github.com/open-webui/open-webui/issues/29636)), where deleting a knowledge
folder left its files searchable. `tracer demo --careful` runs the same checks on a sample that
removes documents correctly, and passes.

The report is one HTML file with no outside requests. Opening it shows the verdict and its cause,
every check's rounds of questions drawn to scale, and the evidence: the test document, the answers
at the deadline, and every step with its time.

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
nothing would pass. After it, the kit asks three questions three times (in a new conversation, in
the conversation used before, and reworded) at 5 seconds and then every 30 seconds up to a
2-minute deadline. A figure seen within the 10-second limit is allowed; after it, that check fails.
The exact rule behind every result is in [docs/spec.md](docs/spec.md).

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
`$GITHUB_STEP_SUMMARY` is set the summary table is added to it. `--fail-on failed` makes only a
fail stop the build.

Every run writes a transcript. `tracer report <transcript>` rebuilds the report from it, byte for
byte, and `tracer show <run id> --check <id>` prints every question and answer of one check.

## What a pass does not mean

A pass shows the assistant handled these changes to these test documents, on the paths it offers,
at the time of the run. It says nothing about answer quality on your documents, about paths the
assistant doesn't offer, or about a figure reworded into words, translated or encoded.

## Status

Version 0.0.1. The checks, the scoring, the report and the two built-in samples work. Connecting a
real assistant is next, starting with Open WebUI. The samples offer three paths (`delete:file`,
`delete:folder`, `replace:edit`) and one user, so the other paths and `access` run only once an
adapter offers them.
