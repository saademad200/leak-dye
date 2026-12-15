---
version: 5
name: leak-dye
description: The report, compare page and terminal of leak-dye, designed as a dye-trace sampling record. The planted figure is the dye; the answer, the sources and the model's input are the sampling stations.
colors:
  page: "#ffffff"
  sub: "#f4f5f7"
  ink: "#14181f"
  ink-2: "#4b5563"
  ink-3: "#687180"
  hair: "#e3e6ea"
  line: "#cdd2d9"
  dye: "#c8107a"
  hl: "#ff8cc6"
  hl-ink: "#14181f"
  wash: "rgba(200, 16, 122, 0.14)"
  pre: "#7d8794"
  failed: "#c4281c"
  review: "#a35f00"
  passed: "#1d7f3c"
  untested: "#687180"
  on-state: "#ffffff"
typography:
  sans:
    fontFamily: "Atkinson Hyperlegible Next (embedded), system-ui, sans-serif"
    weights: "400, 700"
  mono:
    fontFamily: "Atkinson Hyperlegible Mono (embedded), ui-monospace, monospace"
    weights: "400"
    use: "check ids, run ids, file names, commands; never for labels"
  scale: "1.25: 0.8, 0.875, 1, 1.25, 1.5625 rem; h1 clamp(1.75rem, 1.15rem + 2.3vw, 2.6rem)"
  body: "1rem / 1.55"
  headings: "line-height 1.15, tracking -0.015em, text-wrap balance"
  numbers: "tabular-nums wherever counts or times are compared"
spacing:
  base: "4px"
  scale: "4, 8, 12, 16, 24, 32, 48, 64"
rounded:
  mark: "3px"
  control: "6px"
  popover: "10px"
  board: "0 (it is a ruled record, not a card)"
elevation:
  popover: "1px line border + 0 1px 2px rgba(0,0,0,.08), 0 12px 32px rgba(15,20,30,.18)"
  z: "sticky 2, toast 10, skip link 20; popovers use the top layer"
motion:
  all: "none; nothing moves on load, on hover or on focus"
---

## Overview

Hydrologists find where water goes by injecting a dye upstream and sampling at stations
downstream, reading each station over time. leak-dye does the same to an AI assistant: it plants
an invented figure (the dye), deletes or changes the document, and samples three stations every
round until the deadline: the answer, the sources the assistant cites, and the text handed to the
model. Rhodamine WT, the tracer dye used in the field, is magenta, which is where the dye colour
comes from.

**Signature moment: the station board.** At the top of every report, three labelled lanes (answer,
sources, model input) run across the same time axis as the rounds of questions, with the change,
the time limit and the deadline marked. Wherever the removed figure came back, its lane carries
dye. A failing report shows dye running past the limit; a passing one shows none. Everything else
on the page stays quiet so this reads first.

Under the board, **how sure** is stated the way a lab result is: what was expected, what was
found, and why the finding holds (counts and conditions, never a percentage).

## Colors

- The dye marks planted figures and nothing else: sightings on the board and tracks, the
  highlight behind a figure in a quote, the wash along a lane that still holds it.
- States are a mark, a word and a colour, never colour alone: ■ failed (red), ◐ needs review
  (amber), ✓ passed (green), dashed ○ not tested or not offered (grey). An error is × in grey:
  unknown, never a clean answer.
- Measured contrast (WCAG), light / dark, on the page colour: ink 17.8 / 15.3; ink-2 7.6 / 8.4;
  ink-3 4.9 / 6.0; dye 5.5 / 6.8; failed 5.7 / 6.6; review 5.0 / 8.9; passed 5.1 / 8.4; untested
  4.9 / 6.0; pre-change dots 3.6 / 4.0; error mark 7.6 / 8.4. Text on the highlight 8.3 / 6.8.
  Badge text on the state colours 5.7, 5.0, 5.1 (white) / 6.6, 8.9, 8.4 (page colour).
- Not-tested grey is used on the page colour only (4.4 on `sub`).

## Themes

| Token | Light | Dark |
|---|---|---|
| page | `#ffffff` | `#101318` |
| sub | `#f4f5f7` | `#181c23` |
| ink | `#14181f` | `#e6e9ee` |
| ink-2 | `#4b5563` | `#a7afbb` |
| ink-3 | `#687180` | `#8a93a1` |
| hair | `#e3e6ea` | `#232831` |
| line | `#cdd2d9` | `#353c47` |
| dye | `#c8107a` | `#ff5cc8` |
| hl / hl-ink | `#ff8cc6` / ink | `#ff5cc8` / page |
| wash | dye at 14% | dye at 20% |
| pre | `#7d8794` | `#6b7584` |
| failed | `#c4281c` | `#ff6a5c` |
| review | `#a35f00` | `#f0a43a` |
| passed | `#1d7f3c` | `#4fc46e` |
| untested | `#687180` | `#8a93a1` |
| on-state | `#ffffff` | page |

Dark is its own theme: surfaces step lighter, the dye and states lighten for contrast, badges take
page-coloured text.

## Typography

Atkinson Hyperlegible Next (400, 700) for all text and Atkinson Hyperlegible Mono (400) for ids,
commands and file names. Both are SIL Open Font License 1.1, embedded in every report as Latin
subsets (about 29 KB together), so the page looks the same on every machine and makes no request.
The family was designed so similar characters (0 and O, 1, l and I) can't be confused, which
matters on a page whose evidence is figures and ids. Scale ratio 1.25; body 16 px at 1.55; reading
measure at most 46 rem; counts and times use tabular figures.

## Layout

One column, left aligned, content up to 76 rem with fluid side padding. Order: bar, hero (verdict,
board, how sure), what was planted, changed and asked, results, evidence, limits and run details,
footer. The board's lanes share one axis, aligned at the change. At 760 px and below, lane labels
move above their lanes and tables become stacked rows.

## Elevation & depth

Flat. Rules separate rows; only popovers float (border plus a two-layer shadow).

## Shapes

3 px on marks and highlights, 6 px on buttons and the verdict badge, 10 px on popovers; the board
and tables are square, ruled records.

## Components

- **Verdict badge:** filled state colour, mark and word, for all four verdicts.
- **Station board:** a figure with three lanes and a shared axis, a count per lane, and a table
  with the same numbers for screen readers. Static; the dots that open rounds live in the results.
- **How sure:** a definition list: Expected, Found, Why it holds, and one quoted answer.
- **Track:** one check's rounds to scale; dots are 24 px buttons that open their round.
- **Buttons:** Copy summary, Download JSON, Transcript, Copy as GitHub issue; focus ring 2 px ink.

## Motion

None. Nothing moves on load, and the focus ring appears at once: it follows keyboard use, which
the frequency gate says never to animate. Popovers and the "copied" notice appear without
animation, so reduced motion needs no separate rule.

## Do's and Don'ts

- Do keep the dye for planted figures only.
- Do give every state a mark and a word; give errors their own mark.
- Don't count an error as a clean answer anywhere: lanes, columns, stories, exit codes.
- Don't add a confidence percentage; state counts and conditions.
- Don't fetch anything: no fonts, scripts or images from outside the file.
