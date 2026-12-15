# Design notes: report v5, "Sampling record" (T1, 2026-12-15)

What was decided, what was tried and dropped, and how it was checked. The contract is
`DESIGN.md`; the brief and structure are next to it. Future sessions continue from here.

## Direction

Three directions were drawn up; the peer chose A, "Sampling record", and asked to borrow B's
expected/found wording for how sure the result is. A dye-trace survey reads its sampling stations
downstream of the injection point; here the planted figure is the dye and the answer, the cited
sources and the model's input are the stations. The station board is the one signature element.
Everything around it is ruled, quiet and typographic.

## Decisions

- **The hero is the board, not a sentence.** Verdict badge, a one-line headline, a subline, then
  three lanes (Answer, Sources, Model input) on one time axis aligned at the change. Each lane ends
  in a count after the limit ("36 of 36"); errors are counted apart ("108 errors"), never as
  clean answers. A hidden table carries the same numbers for screen readers, with a totals row.
- **How sure, as Expected / Found / Why it holds** (or "Why it is open" for review and not
  tested), plus one quoted answer with the figure dyed. No confidence percentage: the kit has none
  it could defend.
- **Errors are their own state everywhere.** × marks on the board, the tracks and the popovers;
  a round where every question failed is an error before the change too; the matrix shows
  "n of ok, k errors"; the not-tested verdict quotes the first error. Tests per state check that
  the words and the counts agree (`tests/test_report_states.py`).
- **Passes add up every passed check** on one board, each aligned at its own change, and the
  subline now names ways that were offered but not tested, so a pass never claims more than ran.
- **Compare: run A's board above run B's on one shared axis.** B's board drops its own axis row,
  so the pair reads as one chart. The table pairs each check the same way: A's row over B's.
- **Long answers** are quoted around the sentence holding the figure (over 280 characters); the
  whole answer is one click away in a fold.
- **Phones:** the board keeps three lanes with labels above each track; the matrix stacks below
  1000 px; the evidence timeline keeps its scale and scrolls sideways, so every round stays a 24 px
  target.
- **No motion.** The 80 ms focus-ring ease was removed: it ran on keyboard focus, which the
  motion frequency gate rules out.
- **Fonts are inline and the page waits for them** (a few milliseconds) when scripts run, so no
  line wraps once in a fallback font and again in the real one. Without scripts nothing waits;
  after 1 s the page shows regardless. This took Lighthouse's layout shift from 0.28–0.30 to 0.
- **The `js` class is set in the head**, before first paint, so the bar's buttons never push the
  page down when the script at the end runs.

## Tried and dropped

- Hero layout H1 (board beside the verdict) lost to H2 (stacked): the board needs the full width
  for its time axis, and H1 breaks into H2 on phones anyway.
- A story timeline (the v4 "what happened" list) was replaced by the board and the how-sure list;
  the old `story()` helper was deleted rather than kept unused.
- `font-display: swap`, then `block`: both still shifted the bar, because text in the block
  period is laid out in the fallback font's widths. The explicit font load fixed it.
- A start tick ("−30 s") on the matrix axis collided with "Changed" in the narrow column; the
  matrix axis now starts at the change.

## Copy edited with better-writing (light edit; facts and numbers unchanged)

- Check summaries said "value" and "ask"; the page says "figure" and "question". Thirteen scorer
  strings changed to match (e.g. "3 of 36 questions after the time limit returned errors").
- "Text matching could not decide 1 check" → "one check" (counts under ten are words elsewhere).
- The method and run-details lines listed question kinds so that "reworded" read as describing the
  conversation; each kind is now its own item ("one in a new conversation, one in the
  conversation used before the change and one reworded").
- "1 times" in by-hand runs → "once" (and "twice").
- Found lines: "the cited sources of 0" → "none cited a source holding it"; "0 of 108 … the rest
  returned errors" → "None of the 108 questions after the limit got an answer; every one returned
  an error."
- A passing report now adds "Two more are offered but were not tested: …" where that is true.
- README image alt text rewritten to describe the new screenshots.

## Assets and licences

| Asset | Source | Licence |
|---|---|---|
| Atkinson Hyperlegible Next 400, 700 (Latin subsets) | fontsource 5.3.1, subset with fontTools | SIL OFL 1.1 (`leakdye/assets/OFL-atkinson-hyperlegible-next.txt`) |
| Atkinson Hyperlegible Mono 400 (Latin subset) | fontsource 5.3.1, subset with fontTools | SIL OFL 1.1 (`leakdye/assets/OFL-atkinson-hyperlegible-mono.txt`) |
| State marks, tab icon | drawn inline (SVG) | part of this project (MIT) |

No library, image or paid asset was added.

## Verification (2026-12-15)

States checked: fails (two real Open WebUI runs, a demo, the by-hand paste run), passes (real and
demo), history confirmed and unconfirmed, needs review from errors, not tested (unreachable),
very long answers, and compare. The design fixtures come from `tests/design_states.py`; run
`uv run python -I tests/design_states.py OUT` to write them out.

- Screenshots: 11 pages × 360, 768, 1024, 1440 × light, dark × reduced motion on and off
  (176 images, none blank). No horizontal scroll at any width, or at 200% zoom.
- axe-core (WCAG 2.0–2.2 A/AA and best practice): 0 violations on all 11 pages, light and dark,
  at 1440, 1024, 768 and 360 px (88 runs).
- Lighthouse (served from localhost): 100 / 100 / 100 / 100 (performance, accessibility, best
  practices, SEO) on all 11 pages. First contentful paint is the only audit below full.
- Keyboard: skip link, bar, filters, check links, every round dot, issue copy, folds; Enter opens
  a round, Escape closes it and returns focus to its dot. Matrix dots are left out of the tab
  order on purpose; the same rounds are reachable through the evidence timeline.
- Contrast: axe's contrast rule passes on every page in both themes; the measured value of each
  token is in `DESIGN.md`.
- Tests: 148 pass, including every saved run and comparison rebuilding byte for byte, the pages
  fetching nothing, and the words agreeing with the counts in every state.

## Finish gate

| # | Check | Result |
|---|---|---|
| 1 | Brief: deleted data stayed answerable, where, how sure, in 5 s | Pass: badge, headline, board with counts, Expected/Found |
| 2 | Distinct, one signature moment | Pass: the station board with the dye wash; no card grid, no gradients |
| 3 | Real content, consistent labels, errors say what to do | Pass: real runs and labelled fixtures; "figure" and "question" throughout |
| 4 | One h1, no skipped levels | Pass on all 11 pages |
| 5 | Layout, no horizontal scroll at 360, ultra-wide | Pass; content capped at 76 rem |
| 6 | Type: two families, scale, measure, tabular numbers | Pass |
| 7 | Colour: AA, never colour alone, one accent, dark checked | Pass: every state has a mark and a word |
| 8 | States built and screenshotted | Pass (static page: no loading state) |
| 9 | Interaction states, hit targets, state in the URL | Pass: filters write `#show=`; targets 24 px or more |
| 10 | Accessibility: axe, keyboard, skip link, labels, 200% zoom | Pass |
| 11 | Motion | Approve: there is none |
| 12 | Performance | Pass: Lighthouse 100; fonts subset and inline |
| 13 | Assets and licences recorded | Pass (table above) |
| 14 | Metadata | Pass for a local report: lang, title, description, icon. Canonical, Open Graph and theme-color belong to the site |
| 15 | Code: tokens, no `transition: all`, no dead CSS, tests and linters | Pass: no hex outside the tokens, no unused classes, 3 justified `!important` (hidden, no-script, print) |

## Open

- Atkinson Hyperlegible's zero has a slash; in large headings ("0.11.4") it is noticeable. It is
  the face's legibility feature and fits a page about telling figures apart, so it stays.
- Between 1000 and 1200 px the matrix's time column is narrow: axe passes there, but the two
  before-change dots sit close together and the axis shows only the change, +60 s and the end.
- The site (GitHub Pages) will reuse these tokens; its own checkpoint covers metadata and copy.
