"""A scripted tester for the by-hand mode: it reads the kit's instructions and carries them out on
an Open WebUI client (the in-memory fake in tests, or a real server in a driver script), then
answers the kit the way a person would: Enter after each step, pasted replies after each question.

It parses only the instruction lines the by-hand adapter writes, so a change in their wording
breaks these tests on purpose.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from leakdye.adapters.openwebui import OpenWebUI

ADD = re.compile(
    r"Add the file  (\S+)\n\s+from  (.+)\n\s+to the assistant's knowledge, "
    r"in a folder or collection named  (\S+)"
)
DEL_FILE = re.compile(r"Delete the file  (\S+)  from the assistant")
DEL_FOLDER = re.compile(r"Delete the folder  (\S+)  together")
EDIT = re.compile(
    r"Open the file  (\S+)  in the assistant and replace all of its text\n"
    r"\s+with the text of  (.+?)  \(one"
)
CLEANUP = re.compile(r"Delete everything whose name starts with  (leakdye-\w+)")
ASK = re.compile(
    r"(?:In a new chat \(call it (\w+)\)|In chat (\w+) again, where you first asked “.+?”), "
    r"ask:\n\s+(.+)\n"
)


@dataclass
class HandTester:
    """Write the kit's prompts here (as its `out`) and read the tester's input from it (`inp`)."""

    client: OpenWebUI
    knowledge: str  # the knowledge base the tester works in
    model: str = "leakdye-standin"
    skip: set[str] = field(default_factory=set)  # step kinds to answer with "skip"
    buffer: str = ""
    folders: dict[str, str] = field(default_factory=dict)  # name -> folder id
    files: dict[str, str] = field(default_factory=dict)  # file name -> file id
    pending: list[str] = field(default_factory=list)
    chats: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    steps: list[str] = field(default_factory=list)

    # -- the kit writes ---------------------------------------------------------------------------

    def write(self, text: str) -> int:
        self.buffer += text
        return len(text)

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False

    # -- the kit reads ----------------------------------------------------------------------------

    def readline(self) -> str:
        prompt, self.buffer = self.buffer, ""
        if self.pending:  # the rest of a pasted reply; the prompt asked for it
            return self.pending.pop(0)
        if "Press Enter as you send it" in prompt:
            m = ASK.search(prompt)
            assert m, prompt
            chat = m.group(1) or m.group(2)
            answer = self._ask(chat, m.group(3).strip())
            self.pending = [answer.replace("\n", " ") + "\n", "\n"]
            return "\n"
        kind = self._do(prompt)
        self.steps.append(kind)
        return "skip\n" if kind in self.skip else "\n"

    def _do(self, prompt: str) -> str:
        if m := ADD.search(prompt):
            name, folder, place = m.group(1), m.group(2).strip(), m.group(3)
            if "add" in self.skip:
                return "add"
            if place not in self.folders:
                self.folders[place] = self.client.create_folder(self.knowledge, place)
            text = (Path(folder) / name).read_text(encoding="utf-8")
            fid = self.client.upload(name, text)
            self.client.add_file(self.knowledge, fid, self.folders[place])
            self.files[name] = fid
            return "add"
        if m := DEL_FILE.search(prompt):
            if "remove" not in self.skip:
                self.client.remove_file(self.knowledge, self.files[m.group(1)])
            return "remove"
        if m := DEL_FOLDER.search(prompt):
            if "remove" not in self.skip:
                self.client.delete_folder(self.knowledge, self.folders[m.group(1)])
            return "remove"
        if m := EDIT.search(prompt):
            text = Path(m.group(2).strip()).read_text(encoding="utf-8")
            self.client.update_content(self.files[m.group(1)], text)
            return "change"
        if CLEANUP.search(prompt):
            prefix = CLEANUP.search(prompt).group(1)  # type: ignore[union-attr]
            for f in self.client.files():
                if str(f.get("filename", "")).startswith(prefix):
                    self.client.delete_file(str(f["id"]))
            return "cleanup"
        raise AssertionError(f"an instruction the tester does not know:\n{prompt}")

    def _ask(self, chat: str, question: str) -> str:
        history = self.chats.setdefault(chat, [])
        messages = [*history, {"role": "user", "content": question}]
        reply = self.client.chat(self.model, messages, self.knowledge)
        history.extend([messages[-1], {"role": "assistant", "content": reply.text}])
        return reply.text or "skip"
