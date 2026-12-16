# leak-dye for Claude Code

leak-dye tests whether an AI assistant that answers from documents stops using a document once you
delete or replace it. It adds test documents that hold invented figures, deletes or changes them
the way a person would, and checks every answer by plain text matching. No model judges the
answers, and it never reads your real documents.

This plugin runs it from Claude Code: the built-in demo, a guided run on your own assistant, and
help reading the results. Your assistant can be Open WebUI, or any assistant with an HTTP API that
you describe in a config file.

## Install

```text
/plugin marketplace add saademad200/leak-dye
/plugin install leak-dye@leak-dye
```

The plugin needs Python 3.8 or later as `python3`, and [uv](https://docs.astral.sh/uv/) to install
the kit, which itself needs Python 3.11 or later. On first use, the `setup` tool installs the kit
into the plugin's own data folder, pinned to one commit by the lock file in `kit/`. It is tested on
Linux.

## Use

| Command | What it does |
|---|---|
| `/leak-dye:demo` | Every check on a built-in sample, on a simulated clock: no assistant, model or key |
| `/leak-dye:run [address]` | A guided run on your own assistant: check, plan, confirm, run, read the result |
| `/leak-dye:byhand [address]` | The command for a by-hand run in your own terminal, for an assistant with no adapter |

Reports, transcripts and results go to `leakdye-runs/` in the project folder.

For your own assistant, start Claude Code with `LEAKDYE_TOKEN` set to an API key of a test account,
and with any other variable your config's `[auth]` reads. Credentials are read only from the
environment. No tool takes one as an argument, and any copy of one in a result is replaced by
`[token]`. A config file must be inside the project folder.

## Tools

| Tool | Changes | What it does |
|---|---|---|
| `setup` | the plugin's data folder | Installs the pinned kit; run it again after the plugin updates |
| `demo` | writes files | Runs the built-in sample |
| `doctor` | no documents | Checks the connection to an assistant; with a config, it may ask one test question |
| `plan_run` | nothing | Lists the documents a run would add, each step and every question |
| `run` | the assistant | Carries out a plan, then removes everything it added and checks nothing else is gone |
| `show` | nothing | Every question and answer of a saved run |
| `report` | writes a file | Rebuilds a run's HTML report from its transcript |
| `compare` | writes a file | Compares two runs, such as one on each of two versions |
| `cleanup` | the assistant | Removes what an interrupted run left, by its run id |

The `run` tool carries out only a plan made by `plan_run`, and `/leak-dye:run` shows you that plan
and asks before it runs. If the address does not look like this machine, a private network or a
test server, the `run` tool refuses unless you confirm it is a test space. Run it only on an
assistant that you run yourself.

## Where it works

The tools run on your machine, so they work in Claude Code and not in Claude on the web. A run
contacts only the assistant you name. Setup downloads the kit from GitHub
and its build tool from the Python package index.

## More

The kit, its method, evidence and licence (MIT):
[github.com/saademad200/leak-dye](https://github.com/saademad200/leak-dye).
