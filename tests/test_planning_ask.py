import json
import unittest
from unittest.mock import patch

from murel.employees.registry import select_employee
from murel.planning import ask as speech


def reply(**field):
    return {"status": "completed", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(field)}]}]}


class AskTests(unittest.TestCase):
    def setUp(self):
        self.person = select_employee("0006")

    def test_principles_are_sent(self):
        with patch.object(speech.meeting, "request_response", return_value=reply(idea="案")) as send:
            speech.ask(self.person, {}, "提案", {}, ["idea"])
        instructions = send.call_args.args[0]["instructions"]
        for principle in ("コア体験の探究", "境界の遵守", "失敗の許容"):
            self.assertIn(principle, instructions)

    def test_choice_outside_the_list_is_rejected(self):
        with patch.object(speech.meeting, "request_response", return_value=reply(choice="Z", reason="理由")):
            with self.assertRaises(ValueError):
                speech.ask(self.person, {}, "比較", {}, ["reason"], ["A", "X"])

    def test_too_large_input_is_not_sent(self):
        with patch.object(speech.meeting, "request_response") as send, self.assertRaises(ValueError):
            speech.ask(self.person, {"diff": "x" * 47000}, "提案", {}, ["idea"])
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
