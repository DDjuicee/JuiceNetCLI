"""Exercise the real optional terminal in an isolated, time-limited test process."""
import sys
import unittest

from juicenetcli.session import Session
from juicenetcli.simulator import Simulator
from juicenetcli.terminal import Workspace, reader


def stage(name: str) -> None:
    print("JNCLI_PROBE " + name, file=sys.stderr, flush=True)


class PromptProbe(unittest.TestCase):
    def test_prompt_toolkit_completion_history_and_ctrl_z(self):
        stage("imports")
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.document import Document
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        stage("pipe")
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            workspace = Workspace(Session(Simulator("cisco")))
            self.addCleanup(workspace.current.journal.close)
            stage("reader")
            read = reader(workspace)
            terminal = read.__self__
            stage("first-input")
            pipe.send_text("description password example-value\r")
            read("> ")
            stage("history")
            self.assertEqual(terminal.history.get_strings(), ["[redacted]"])
            workspace.send("enable")
            workspace.send("conf t")
            stage("completion")
            matches = terminal.completer.get_completions(Document("do sh ip "), None)
            self.assertEqual([match.text for match in matches], ["interface", "route"])
            stage("ctrl-z")
            pipe.send_text("\x1a")
            self.assertEqual(read("# "), "end")
            stage("cleanup")
        stage("done")


if __name__ == "__main__":
    unittest.main()
