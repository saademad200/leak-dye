---
name: byhand
description: The command for a by-hand leak-dye run, where the person does each step in the assistant's own pages and confirms it in a terminal. Use for an assistant that has no adapter yet.
argument-hint: "[chat address]"
disable-model-invocation: true
---

# A by-hand run

In a by-hand run, leak-dye tells the person what to do in the assistant: add this file, delete that
folder, edit this figure. They press Enter in a terminal when each step is done. That needs a
terminal of their own, so the run cannot happen inside Claude Code.

1. If a leak-dye tool says the kit is not set up, call `setup` first.
2. Ask which paths the assistant offers for removing and changing documents (file, folder; edit,
   upload), and its chat address (`$ARGUMENTS`, if given) and model.
3. Give them the two commands to run in their own terminal, filled in. On Windows the program is
   `Scripts\leakdye.exe` instead of `bin/leakdye`.

   ```
   "${CLAUDE_PLUGIN_DATA}/venv/bin/leakdye" doctor byhand --url <chat address> --model <model> --set remove=file,folder --set change=edit
   "${CLAUDE_PLUGIN_DATA}/venv/bin/leakdye" run byhand --url <chat address> --model <model> --set remove=file,folder --set change=edit --out leakdye-runs
   ```

4. Tell them: paths they leave out of `--set` are reported as not tested. If the assistant has no
   chat address, `--set ask=paste` prints each question for them to send, and they paste the reply
   back; then start with one path and `--repeats 1`, about 25 questions.
5. When it ends, offer to read the results with the `show` and `report` tools, from the
   `leakdye-runs` folder where they ran it.
