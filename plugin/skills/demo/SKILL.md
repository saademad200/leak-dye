---
name: demo
description: Run leak-dye's built-in demo, with no assistant, model or key, and explain what it found. Use when someone wants to see what leak-dye does, or to try it for the first time.
---

# Run the leak-dye demo

1. If a leak-dye tool says the kit is not set up, call `setup` once. It installs the kit into the
   plugin's own data folder and changes nothing else.
2. Call `demo` with `sample: leaky`. This sample has deliberate faults, so the expected verdict is
   **fails**, exit code 1. It runs on a simulated clock and takes about a second.
3. Tell the person, in a few sentences:
   - the verdict sentence, the line that starts with "Fails.";
   - which check failed and what that means, read with the `reading-results` skill;
   - the report's path, to open in a browser.
4. Offer the careful sample (`sample: careful`), which passes, and `/leak-dye:run` for their own
   assistant.

Every figure in the demo is invented. Do not describe it as data about a real product.
