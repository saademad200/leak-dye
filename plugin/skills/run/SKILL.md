---
name: run
description: A guided leak-dye run on the person's own assistant (Open WebUI for now). It checks the connection and shows the plan, then runs only after the person confirms the assistant is a test space.
argument-hint: "[assistant address]"
disable-model-invocation: true
---

# Test an assistant with leak-dye

A run adds test documents to the assistant, deletes or changes them, and removes them at the end.
Run it only on a test space that the person runs themselves.

1. **Gather** the adapter (`openwebui` is the one available), the address (`$ARGUMENTS`, if given)
   and the model to ask. Do not ask for the token. It must already be in `$LEAKDYE_TOKEN`, in the
   environment Claude Code was started from. If `doctor` says it is missing, tell the person to set
   it to an API key of a test account and restart Claude Code. Never ask them to paste it here.
2. **Set up.** If a tool says the kit is not set up, call `setup`.
3. **Check.** Call `doctor`. If a line fails, explain it and stop.
4. **Plan.** Call `plan_run` and show the plan as it came back: the documents, the steps, the
   questions, any warning and the time it takes.
5. **Confirm.** Ask the person to confirm that this assistant is a test space and that they want
   the run, and wait for a clear yes. If the plan warns that the address does not look like a test
   space, say so plainly. Pass `remote_ok: true` only if they confirm it is a test space anyway.
6. **Run.** Call `run` with the plan's run id. It takes several minutes.
7. **Report.** Read the result with the `reading-results` skill. Give the verdict sentence, what
   failed and where (the answer, the cited sources, the model's input), the cleanup and "Everything
   else" lines, and the report's path. If cleanup left anything, offer `cleanup` with the run id.
