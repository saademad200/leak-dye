# Changelog

## 0.1.0 (not yet released)

The first public release.

### Checks and results

- Ten checks: delete a file, delete a folder, remove from one of two collections, add twice and
  then delete, delete at the source and sync, replace by editing, replace by uploading again, add a
  new document, ask about a fact never planted, and restrict to one person. Each way of removing or
  changing a document is checked on its own.
- Plain text matching decides every result: passes, fails, needs review or not tested, with exit
  codes 0, 1, 2 and 3, plus 4 for an error and 130 when stopped.
- A figure repeated only from the same conversation's history is reported as its own finding, not
  as a fail.

### Running

- `leakdye demo` runs every check against a built-in sample, leaky or careful, on a simulated
  clock.
- `leakdye run openwebui`, with `doctor`, `cleanup` and `compare`. The Open WebUI adapter tests
  `delete:file`, `delete:folder` and `replace:edit`.
- `leakdye run byhand` for assistants you manage in their own pages: you add, delete and edit the
  documents, and questions go over the chat address or are pasted.
- `leakdye standin`, a stand-in model server for chat and embeddings, so an assistant can be tested
  with no model and no key.
- Other assistants plug in through the `leakdye.adapters` entry-point group.

### Output

- A self-contained HTML report for each run and a compare page for two runs. Both rebuild byte for
  byte from the transcripts.
- `--json` and `--junit` files, and a summary table in `$GITHUB_STEP_SUMMARY` when it is set.
- `leakdye show` prints every question and answer of a run, or of one check.

### Evidence

- The known-answer test: Open WebUI 0.11.3 fails folder deletion and 0.11.4 passes, both over its
  API and by hand. The runs are in `evidence/`.

The kit was called tracer while it was built. Its transcripts (`tracer-transcript/1`) still read.
