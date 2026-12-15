# Security

## Reporting a problem in leak-dye

Report security problems privately through GitHub: open the repository's **Security** tab and
choose **Report a vulnerability**. Please don't open a public issue for them.

Problems worth reporting privately include:

- a token appearing in a transcript, a report, the JSON or JUnit output, or the terminal;
- a run or `leakdye cleanup` deleting anything the run did not add;
- text from an answer or a test document running as script when a report is opened;
- the stand-in model server (`leakdye standin`) accepting connections from other machines when
  it was started without `--host`;
- the Claude Code plugin or the GitHub Action passing the token anywhere except the kit's
  environment, or a plugin tool changing the assistant without a plan you were shown.

Include the version (`leakdye --version`), the command you ran and what happened. If you attach a
transcript, read it first: it holds the test documents, the questions and the assistant's answers.

Only the latest release gets fixes.

## What a run does to the assistant you test

A run adds test documents, removes or edits them, and asks questions. Point it at a test space, not
at a knowledge base other people rely on. Before it changes anything, `leakdye run` asks you to
confirm that the target is a test space; `--yes` gives that confirmation in scripts, and the
transcript records which was used.

The Open WebUI adapter works inside a knowledge base it creates and names after the run
(`leakdye-<run id>`). It removes and edits only the documents and folders it added in that run.
`leakdye cleanup openwebui <run id>` deletes that knowledge base and the files whose names start
with `leakdye-<run id>-`, and lists anything it could not remove.

When the adapter can list what the account sees, as the Open WebUI adapter can, the run lists the
knowledge bases and files before it starts and again after cleanup, and names any that are gone.

The token is read from `$LEAKDYE_TOKEN`. Any copy of it, even one the server quotes back, is
replaced by `[token]` in the transcript, the report and the terminal. Use a token for a test
account.

`leakdye standin` listens on 127.0.0.1 unless `--host` names another address, and it prints a
warning when it does. It has no authentication: give it another address only on a network you
control, such as a container network on your own machine.

## When leak-dye finds a problem in someone else's product

A deleted document that an assistant still answers from can be a security problem in that
assistant. Report it to its maintainers privately first, through their own security policy, and
give them time to fix it before you publish the result.
