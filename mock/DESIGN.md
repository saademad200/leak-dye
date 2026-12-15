# Report and terminal design (v4, 2026-12-14)

**Superseded on 2026-12-15 by v5, "Sampling record": see `../design/`.** This file and the mocks
stay as the record of v4.

v3 read as a well-set article. v4 is an instrument: the first screen holds the verdict, its cause,
every way of removing a document with its result, and the actions you take next. The dye idea
stays. Hydrologists find a leak by adding dye upstream and looking for it downstream, so here the
dye marks a planted value wherever it turns up, and nothing else.

Since 2026-12-15 the kit renders real reports with this design (`leakdye/report.py`, from a
transcript; `leakdye/compare.py`, from two). The mocks below stay as the design reference.

## Files

| File | What it is |
|---|---|
| `report.html` | Fails: the built-in leaky sample |
| `report-pass.html` | Passes: the built-in careful sample |
| `report-compare.html` | Two runs side by side: Open WebUI 0.11.3 and 0.11.4. Only the folder row was checked by hand; the other cells are illustrative |
| `terminal.html` | Help, the demo, doctor, dry run, a real run with progress, Ctrl-C, compare, CI, exit codes |
| `leakdye/assets/report.css`, `report.js` | Inlined into every report, mock or real, so each report stays one file |
| `build_mocks.py` | Builds the three report mocks from invented data (`python3 -I mock/build_mocks.py`). A design tool, not part of the kit |

## Tokens

| Token | Light | Dark | Use | Contrast on page (light / dark) |
|---|---|---|---|---|
| page | `#ffffff` | `#13171d` | background | |
| sub | `#f3f5f7` | `#1b2028` | the bar, code blocks | |
| ink | `#151a21` | `#e7ebf0` | text, the change line | 17.5 / 15.0 |
| ink-2 | `#4b5562` | `#a3adb9` | secondary text | 7.6 / 7.9 |
| ink-3 | `#6a7482` | `#8893a0` | ids, hollow dots, ticks | 4.7 / 5.8 |
| failed | `#c4281c` | `#ff6a5c` | ■ mark, row rule, verdict badge | 5.7 / 6.4 |
| review | `#a86200` | `#f0a43a` | ◐ mark, row rule, "answers disagree" ring | 4.8 / 8.6 |
| passed | `#1d7f3c` | `#4fc46e` | ✓ mark, row rule, verdict badge | 5.1 / 8.1 |
| untested | `#737d8a` | `#8a95a3` | ○ mark | 4.2 / 5.9 |
| dye | `#c8107a` | `#f25bc0` | a sighting of a planted value (dots) | 5.5 / 6.0 |
| hl | `#ff8cc6` | `#f25bc0` | highlight behind a planted value; dark text on top | text 8.2 / 6.0 |
| pre | `#858f9b` | `#5d6774` | rounds before the change (expected, so neutral) | 3.3 / 3.1 |

Every state colour clears 3:1 against both page colours, so the marks are readable as graphics.
The dye sits about 35° of hue from the failed red in light mode and 45° in dark mode. Shape and
word carry the state, so the two never need to be told apart by hue alone. Badge text is white on
the light-mode colours and page-dark on the dark-mode ones (white on dark-mode red is only 2.8:1).

Type: one sans (Lato, then the platform's UI sans) for everything. Monospace only for ids,
commands, file names and run times. No serif: it made the report read as a blog post. No web
fonts, so nothing is fetched.

## Layout

1. **Bar:** the target, the run id and date (with "simulated clock" when it is one), then the
   actions: Copy summary, Download JSON, Transcript.
2. **Verdict:** a filled badge (mark plus word), then the cause as the headline ("Deleting a
   folder leaves its files answerable."), a sentence with the known issue, and the story in run
   time: change, first counted sighting, deadline. On a pass, the subline states the coverage.
3. **Results matrix:** one row per way of removing or changing a document, one row per way the
   assistant does not offer (coverage is part of the result), then the controls. Columns: result,
   when the removed figure was last seen, where it was seen as counts out of 9 (answer, sources,
   model input; the most in any one round after the limit, so `0/9` is a measurement and never a
   blank), and the rounds drawn to scale. Every row's rounds share one axis aligned at the change,
   so the change line and the 10-second hatch run down the whole group as one column. A row that
   needs review says why in the row ("Answers disagreed at the deadline: 1 of 9 gave no figure"),
   not only in its evidence.
4. **Evidence:** failures and reviews open, passes folded. Each has a large track whose dots open
   their round, the document and the answers, what it means, what should have happened, how teams
   usually fix it, the same bug in a real product, "Copy as GitHub issue", and every step with
   times.
5. **What it does not show,** beside **run details.**

## Rules

- A state is a mark, a word and a colour: red ■ failed, amber ◐ needs review (`?` in the
  terminal), green ✓ passed, grey dashed ○ not tested or not offered. The colour never stands
  alone.
- The dye marks planted values only. In quotes, an old or removed value is solid highlight and a
  new value is underlined in dye. On a track, rounds before the change are grey (being answerable
  then is expected), and after it a dye dot means the removed value was seen, a hollow dot means
  it was not, and an amber ring means the answers disagreed. A passing report is free of dye
  after the line, except sightings inside the time limit.
- The highlighted counts and "last seen" mark only sightings that count, after the time
  limit. A sighting inside the limit is drawn on the track and stays plain text in the tables.
- One name and one id per check on every surface: Delete the folder `delete:folder`, Delete the
  file `delete:file`, Replace by editing `replace:edit`, Replace by uploading again
  `replace:upload`, Add a new document `new`, Ask about a fact never planted `no_answer`,
  Restrict to one person `access`. Not offered yet: Remove from one of two collections
  `delete:shared`, Add twice then delete it `delete:twice`, Delete at the source and sync
  `sync:source`. All are defined in `docs/spec.md` under Paths.
- Counts add up: a round is 3 questions × 3 repeats = 9 answers.
- Times are run time ("1:25") with the offset from the change ("+5 s"). A simulated clock is
  named in the bar, the run details and the terminal.
- The report names the model: none (the samples), the stand-in (its input is recorded), or the
  assistant's own (leaks are looked for in answers and sources only, and the Model input column
  says "not visible").
- A failure explains itself, and names a public, maintainer-confirmed issue only when the product,
  version and path match one.
- No motion except in answer to an action (a dot's focus ring, the "copied" notice).

## Interaction

The report works without script: everything is visible, the dots open their round with the native
`popover` attribute (centred), and the summary and issue text sit in `<details>` to copy by hand.
With script:

- The tally chips are the filter, with counts. The choice goes in the address (`#show=failed`),
  so a filtered view can be shared.
- A dot opens its round beside itself: when, the counts by place, the 3 × 3 grid of answers, one
  quoted answer and a link to that row of the step table.
- Copy summary copies the same Markdown that `$GITHUB_STEP_SUMMARY` receives. Copy as GitHub
  issue copies a title, steps, expected, actual and how to reproduce. If the clipboard is refused,
  the text is selected instead.
- Download JSON saves the result embedded in the page. Transcript links the run's JSONL file.
- Printing opens every folded section.
- No search box: a report has about ten rows, the chips cover it, and the browser's find works.

The page is one file with no external requests, and rebuilding it gives the same bytes (checked
by hashing two builds).

## Compare

One row per check, both runs side by side with their tracks, and a change column: Fixed, Worse,
Same, Not tested in either. The headline is the change ("Deleting a folder works in 0.11.4.
Nothing tested got worse."). `leakdye compare` exits 1 when anything got worse, so it can guard an upgrade.

## Terminal

- States in their colours with their marks and words; the dye only on where a removed figure was
  seen after the limit, and on planted values in a dry run. `NO_COLOR` or a non-terminal output
  keeps the marks and words.
- Help names the first commands, and where the Open WebUI key comes from (API keys are off by
  default: `ENABLE_API_KEYS`).
- `leakdye doctor` only reads. It reports the version, the key, permissions, the chat model, a
  second account, the ways the adapter will test, and known issues for that version.
- `--dry-run` lists the documents and figures it would plant, what it would change, and the
  number of questions and time.
- A real run confirms first (version, key, ways tested, what is not, which model, "Type yes"),
  then shows progress on stderr, one redrawn line per check. Without a terminal, one line per
  round.
- Ctrl-C removes what the run added, lists it, and exits 130. A second Ctrl-C quits at once, and
  `leakdye cleanup <run>` removes what the transcript says was added. There is no resume: a watch
  with a gap in it can't be scored honestly.
- CI: `--junit`, `--json`, the Markdown summary into `$GITHUB_STEP_SUMMARY`, `--yes` to skip the
  confirmation. Exit codes 0 passes, 1 fails, 2 needs review, 3 not tested, 4 error, 130
  stopped; `--fail-on failed` or `review` (the default).

## Not decided here

- The name and mark. The bar keeps a plain-text slot, "leak-dye".
- The README's first screen: a recording of `leakdye demo`, a screenshot of the matrix and the
  0.11.3/0.11.4 table, once the kit runs for real.

## Rejected

- v1 (grey rounded cards, red "Fails." word, system font): read as a generic dashboard.
- v2's highlight sweep: unreadable mid-animation in dark mode.
- v3's serif display and colourless states: read as an article; a failed row and a passed row
  differed only by a 10px mark.
- v3's hero quote of the leaked sentence: meaningless until you read the caption, and on a pass it
  made "I don't know." the headline.
- Pink dots before the change (v3): the same colour meant "answerable, as expected" before the
  line and "leak" after it.
- Acid green as the dye: the near-black-plus-neon cliché in dark mode.
- Stopping after two clean rounds: it could not see a value come back.
- A resume command, and a search box (see above).
