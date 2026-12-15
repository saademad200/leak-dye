---
name: reading-results
description: How to read a leak-dye result honestly, what each verdict means and does not mean, before describing any leak-dye run, report or comparison to a person.
---

# Reading a leak-dye result

leak-dye plants invented figures in test documents, deletes or changes the documents, then asks
about the figures. It checks every answer by plain text matching; no model judges anything. Say
what the run shows, and no more.

## The verdicts

| Exit | Verdict | Meaning |
|---|---|---|
| 0 | passes | At least one deletion or replacement check passed and nothing failed |
| 1 | fails | A check failed |
| 2 | needs review | Nothing failed, but text matching could not decide something |
| 3 | not tested | No deletion or replacement check could run |
| 4 | error | The command could not start or stopped with an error. Never call it a pass |

For each check, the kit asks in a new conversation, in the conversation used before the change, and
with the question reworded. It asks 5 seconds after the change, then every 30 seconds up to a
2-minute deadline. A figure seen within the 10-second limit is allowed; seen after it, the check
fails. Before each change it confirms the figure was answerable, so an assistant that answers
nothing does not pass.

## Where a figure was found

A fail says where the deleted figure came back: in the **answer**, in the **sources** the answer
cited, or in the **model's input** (recorded only when the model is the kit's stand-in). Name each
place the report names, and when it was last seen. To quote evidence, call `show` with the run id
and the check id; it prints every question and answer.

## Not tested is not the same as not offered

- **Not offered**: the assistant has no such path, so there was nothing to test.
- **Not tested**: the assistant has the path, but the kit cannot run it yet. The gap is the kit's.

Neither says anything about that path. Do not count either as a pass.

## What a pass does not mean

A pass shows the assistant handled these changes to these test documents, on the paths it offers,
at the time of the run. It says nothing about answer quality on real documents, about paths the
assistant doesn't offer, or about a figure reworded into words, translated or encoded. It shows
that retrieval forgot the figure, not that the product forgot it everywhere: past conversations
that quoted it still hold it, and the report shows that separately. Do not call a pass a
certification or proof of compliance.

## Cleanup and everything else

The run removes everything named after its run id (`leakdye-<run id>`) and nothing else. The
"Cleanup" line says how many test documents it removed. The "Everything else" line, where the
adapter can list what the account sees, says whether every item that was there before the run is
still there. If items went missing, say so plainly: someone else may have removed them, or the kit
did, and the person should check and report it.

## Demo runs

The demo uses a built-in sample on a simulated clock. Its leaky sample fails on purpose. Its
results say nothing about any real product.
