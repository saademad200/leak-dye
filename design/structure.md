# Structure, states and copy (v5)

Phase 2 of the redesign: what each surface carries, in priority order, and every state it must
handle. The look is decided in DESIGN.md.

## The report

What a reader must get in five seconds, then on demand:

| Priority | Content | Where |
|---|---|---|
| 1 | The verdict: mark and word, and the cause in one sentence | Hero |
| 2 | Where the figure turned up: answer, sources, model input, over time from the change to the deadline | Hero: the station board |
| 3 | How sure: the counts and conditions behind the verdict | Hero, under the board |
| 4 | Which assistant, which run, when, real or simulated clock; copy and download actions | Top bar |
| 5 | What was planted, removed and asked | One compact block after the hero |
| 6 | Every check, with its result and its rounds to scale | Results |
| 7 | The evidence for each check: the test document, the answers, every step with times | Evidence (failures open, the rest folded) |
| 8 | What the run does not show; run details; the exit code | Tail |
| 9 | How to rebuild the page from the transcript | Footer |

### The station board (hero)

Rows are always the three places a figure can turn up: the answer, the sources the assistant
cited, and the text handed to the model. Columns are the rounds of questions, drawn to scale from
before the change to the deadline, with the change, the time limit and the deadline marked.

- On a fail it shows the failing check (the worst one if several fail).
- On a pass it adds up every tested check, so "no dye after the limit" covers all of them.
- On needs review and couldn't test it shows the check in question, with errors as their own mark.
- A place the assistant doesn't show (sources, model input) is a row that says "not visible",
  never an empty row that looks clean.

### States

| State | Verdict | Hero | Built from |
|---|---|---|---|
| Fails | Fails | The failing check's board, dye after the limit; how sure: answers that still held it, places, clock | Open WebUI 0.11.3 (real); leaky sample; by hand (real) |
| Passes | Passes | All tested checks added up, no dye after the limit; how sure: answers after the limit, and that the figure was answerable before each change | Open WebUI 0.11.4 (real); careful sample |
| Needs review | Needs review | The undecided check, its errors or disagreeing answers marked; what a person should check | Design fixture: careful sample with some answers turned into errors |
| Couldn't test | Not tested | Errors marked as errors; the first error quoted; never a clean-looking track | Design fixture: careful sample unreachable from 0:40 |
| History finding | Passes, with a note | Bullseye marks in the answer row; the note says whether retrieval is ruled out | Design fixture: careful sample that repeats its chat |
| Sparse | Any | One path tested by hand; the untested paths listed once, briefly | By hand, pasted answers (real) |
| Dense | Any | Every check and every way not offered | Open WebUI runs (real) |
| Long answers | Any | Quotes cut around the figure with an ellipsis; the whole answer one click away | Design fixture: Open WebUI 0.11.3 answers padded to a chatty model's length |

Every fixture says "design fixture" in its target name, and none ships as evidence.

### Two hero layouts

```
H1, side by side (wide screens)          H2, stacked (chosen)
+-----------------+--------------------+ +---------------------------------------+
| ■ Fails         | answer   ●●●●●     | | ■ Fails                               |
| Deleting a      | sources  ●●●●●     | | Deleting a folder leaves its files    |
| folder leaves   | model    ●●●●●     | | answerable.                           |
| its files       |  |chg  |limit  dl| | | answer       ··|▨●  ●  ●  ●  ●       |
| answerable.     |                    | | sources      ··|▨●  ●  ●  ●  ●       |
| how sure ...    |                    | | model input  ··|▨●  ●  ●  ●  ●       |
+-----------------+--------------------+ | 36 of 36 answers ... | real clock     |
                                         +---------------------------------------+
```

H2 wins: the board is a time axis and needs the width; the same layout works at 360 px; the
eye reads verdict, then where, then how sure, in order. H1 squeezes the axis into half the page
and breaks into H2 on phones anyway.

## The compare page

1. The change as the headline: Fixed, Worse, Better, Same, or nothing comparable.
2. Hero: the changed check's station board for run A above run B, on one shared axis, so the
   dye visibly disappears (or appears).
3. Every check: result in A, result in B, the change.
4. What was the same in both runs (seed, settings), and links to both reports.

## The terminal

- The same words as the report: Fails, Needs review, Passes, Not tested, Not offered.
- Marks carry the state without colour: ■ ◐ ✓ ○; `NO_COLOR` and non-terminal output keep them.
- Exit codes, printed in `--help` and the README: 0 passes, 1 fails, 2 needs review, 3 not
  tested, 4 error, 130 stopped.

## Copy inventory (each goes through the better-writing skill)

- Verdict headlines: one per verdict, plus each check's own failure headline (`checks.py`).
- Sublines and the story of the run.
- How-sure lines for each verdict.
- Section headings, column headings, the legend.
- "What was planted, removed and asked".
- Empty, error and not-offered reasons (`checks.py` and the adapters' notes).
- What the run does not show; run-details labels; footer.
- Buttons and their confirmations: Copy summary, Download JSON, Transcript, Copy as GitHub
  issue, "Copied".
- Compare headlines and sublines.
- Terminal lines: help, progress, results, next steps.
