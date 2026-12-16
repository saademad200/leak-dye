# Contributing

Bug reports, results that look wrong, and new adapters help most. Contributions are released under
the MIT licence, like the rest of the project.

## Set up and check

You need [uv](https://docs.astral.sh/uv/). From a clone:

```console
$ uv sync
$ uv run pytest
$ uv run ruff check .
$ uv run ruff format --check .
$ uv run mypy leakdye tests action plugin/mcp/server.py
```

All four should pass before a change is merged; the self-test workflow runs them on Python 3.11
and 3.13, then tests the GitHub Action on the built-in samples. Tests use no outside network: the
servers they need, such as a fake Open WebUI and the stand-in model, run on 127.0.0.1.

## Reporting a result that looks wrong

A false pass or a false fail is the most useful report. Run
`leakdye show <run id> --check <check id>` and include its output: it lists every question and
answer of that check. If you attach the transcript, read it first; it holds the test documents,
the questions and the assistant's answers.

## Writing an adapter

If the assistant has an HTTP API with JSON replies, try a config file for the `http` adapter
first: [docs/adapters/http.md](docs/adapters/http.md) documents it, and `tests/configs/simple.toml`
with `tests/fake_simple_rag.py` shows how to test one against a local fake. A config that works
for a widely used assistant is welcome in `examples/`.

An adapter connects the kit to one assistant. The interface is in `leakdye/adapters/base.py` and
described under "Connecting to an assistant" in [docs/spec.md](docs/spec.md). The Open WebUI
adapter (`leakdye/adapters/openwebui.py`) is a complete example, and
`tests/fake_openwebui.py` shows how to test one against a local fake instead of a real assistant.

Adapters are found through the `leakdye.adapters` entry-point group, so one can live in its own
package and register a name that points at a `connect(target)` function. An adapter:

- reads the token from the target it is given, and never logs or stores it;
- tags everything it adds with the run id, so that `cleanup` can find it from a new process;
- lists the paths the assistant has but the adapter can't drive yet as `untested`, and the paths
  the assistant doesn't have as `not_offered`.

## Changing the report

The report's design rules are in [design/DESIGN.md](design/DESIGN.md), with the reasons behind them
in [design/design-notes.md](design/design-notes.md). Three rules are covered by tests:

- a saved transcript rebuilds into the same report, byte for byte;
- the page loads nothing from outside the file;
- the words on the page agree with the counts in every state.

`uv run python -I tests/design_states.py OUT` writes a report for each state (pass, fail, needs
review, not tested, chat-history findings, very long answers, compare) into the folder `OUT`, so
you can look at all of them after a change.

## Working on the plugin and the Action

The Claude Code plugin is in `plugin/`. Its MCP server, `plugin/mcp/server.py`, uses only the
standard library and must keep running on Python 3.8. To try the plugin with your changes to the
kit, point it at your clone instead of the pinned commit, then load it from the folder. The server
then starts the kit with its own `python3`, so that one needs to be 3.11 or later:

```console
$ export LEAKDYE_PLUGIN_KIT=$PWD
$ claude --plugin-dir plugin
$ claude plugin validate plugin --profile directory --strict
```

`plugin/kit/uv.lock` pins the kit to one commit of this repository. A release moves the pin to the
release's commit; between releases it does not change.

The GitHub Action is `action.yml` and `action/leakdye_action.py`. Inputs reach the step only as
environment variables, never inside the script. `tests/test_action.py` runs the step as the runner
does.
