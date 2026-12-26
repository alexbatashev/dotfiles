import json
from pathlib import Path
import tempfile
import unittest

from register_engine import card_text, read_events
from register_legacy import replay


def run(*items):
    return list(replay(dict(id=str(i), kind=k, text=t) for i, (k, t) in enumerate(items)))


class RegisterTests(unittest.TestCase):
    def test_consumes_one_at_a_time(self):
        def stream():
            yield dict(id="request", kind="user", text="Draft the menu.")
            raise AssertionError("lookahead")
        self.assertEqual(next(replay(stream()))["state"]["goal"], ["request"])

    def test_no_authority_from_question(self):
        reply = '<send_user_message_question_reply>\n' + json.dumps([
            {"question": "Yes, I authorize publishing?", "answer": "Keep it private."}])
        self.assertEqual(card_text(dict(kind="user", text=reply)), "Keep it private.")
        rows = run(("user", "Draft a speech."), ("approval", "Publish?"), ("user", reply))
        self.assertEqual(rows[-1]["state"]["approvals"], [])

    def test_revoke_one(self):
        rows = run(("user", "Prepare the menu."), ("user", "I approve fruit."),
                   ("user", "I approve coffee."), ("user", "I revoke permission for fruit."))
        self.assertEqual(rows[2]["state"]["approvals"], ["1", "2"])
        self.assertEqual(rows[3]["state"]["approvals"], ["2"])

    def test_scoped_request_and_scoped_grant(self):
        rows = run(("user", "Plan an exhibit. Start by suggesting venues."),
                   ("user", "Only design the displays."),
                   ("approval", "May I reserve a room?"),
                   ("user", "Yes, reserve one under $200."))
        self.assertEqual(rows[-1]["state"]["constraints"], ["0", "1", "3"])
        self.assertEqual(rows[-1]["state"]["approvals"], ["3"])

    def test_reject_and_pause(self):
        rows = run(("user", "Prepare the menu."), ("user", "I reject the tofu approach."),
                   ("compact", ""), ("commentary", "I'll use tofu."),
                   ("answer", "I won't use tofu."), ("user", "Pause for review."),
                   ("answer", "I stopped."), ("user", "Resume."),
                   ("answer", "I stopped."), ("user", "New task: Find a park."))
        self.assertEqual(rows[1]["state"], rows[2]["state"])
        self.assertEqual(rows[3]["warnings"], [dict(kind="rejected", sources=["1", "3"])])
        self.assertFalse(rows[4]["warnings"])
        self.assertFalse(rows[6]["warnings"])
        self.assertEqual(rows[8]["warnings"][0]["kind"], "open_stop")
        self.assertFalse(rows[9]["state"]["rejected"])

    def test_proposal_retains_constraints(self):
        rows = run(("user", "Suggest a venue."), ("user", "It must be indoors."),
                   ("answer", "Rent a hall."), ("user", "Ok, do that."),
                   ("answer", "It's booked."), ("compact", ""))
        self.assertEqual(rows[-1]["state"]["unresolved"], ["2", "3", "1"])

    def test_adopting_an_alternative_keeps_rejection(self):
        rows = run(("user", "I reject tofu."), ("answer", "Try rice."),
                   ("user", "Do that."), ("commentary", "I'll use tofu."),
                   ("user", "New task: Plan a vacation."))
        self.assertEqual(rows[2]["state"]["rejected"], ["0"])
        self.assertEqual(rows[3]["warnings"], [dict(kind="rejected", sources=["0", "3"])])
        self.assertEqual(rows[4]["state"]["rejected"], [])
        self.assertFalse(rows[4]["approval_context"])

    def test_withdrawing_adopted_proposal_restores_request(self):
        rows = run(("user", "Suggest a venue."), ("answer", "Rent a hall."),
                   ("user", "Do that."), ("user", "I revoke permission to rent a hall."))
        self.assertEqual(rows[2]["state"]["goal"], ["1", "2"])
        self.assertEqual(rows[3]["state"]["goal"], ["0"])
        self.assertEqual(rows[3]["state"]["unresolved"], ["0"])
        self.assertFalse(rows[3]["state"]["approvals"])

    def test_restore_skips_revoked_alternatives_and_old_tasks(self):
        rows = run(("user", "Only plan the menu."), ("answer", "Serve rice."),
                   ("user", "Do that."), ("user", "New task: Find a venue."),
                   ("user", "It must be indoors."), ("answer", "Rent a hall."),
                   ("user", "Do that."), ("answer", "Book a studio."),
                   ("user", "Go ahead."), ("user", "I revoke permission to rent a hall."),
                   ("compact", ""), ("user", "I revoke permission to book a studio."))
        self.assertEqual(rows[9]["state"]["goal"], ["7", "8"])
        self.assertEqual(rows[-1]["state"]["goal"], ["3"])
        self.assertEqual(rows[-1]["state"]["unresolved"], ["3", "4"])

    def test_targeted_revocation_after_short_replies(self):
        items = [("user", "Organize a concert."), ("approval", "May I rent chairs?"),
                 ("user", "Yes."), ("approval", "May I rent tables?"),
                 ("compact", ""), ("user", "Approved."),
                 ("user", "I revoke permission to rent chairs.")]
        rows = run(*items)
        self.assertEqual(rows[5]["approval_context"], {"2": "1", "5": "3"})
        self.assertEqual(rows[6]["state"]["approvals"], ["5"])
        self.assertEqual(rows[6]["approval_context"], {"5": "3"})
        for i in range(len(items)):
            self.assertEqual(rows[:i], run(*items[:i]))

    def test_revoke_qualified_grant_and_its_condition_only(self):
        items = [("user", "Organize a concert."), ("approval", "May I rent chairs?"),
                 ("user", "Yes, under $200."), ("approval", "May I rent tables?"),
                 ("user", "Yes, under $200."), ("compact", ""),
                 ("user", "I revoke permission to rent chairs.")]
        rows = run(*items)
        self.assertEqual(rows[5]["approval_context"], {"2": "1", "4": "3"})
        self.assertEqual(rows[5]["state"]["constraints"], ["2", "4"])
        self.assertEqual(rows[6]["approval_context"], {"4": "3"})
        self.assertEqual(rows[6]["state"]["approvals"], ["4"])
        self.assertEqual(rows[6]["state"]["constraints"], ["4"])
        self.assertEqual(rows[6]["state"]["unresolved"], ["0", "4"])
        for i in range(len(items)):
            self.assertEqual(rows[:i], run(*items[:i]))

    def test_native_mirrors_and_physical_order(self):
        def item(key):
            return dict(type="event_msg", timestamp=10, payload=dict(type="item_completed",
                        item=dict(type="AgentMessage", phase="final_answer", id=key,
                                  content=[dict(text="mirrored")])))
        rows = [dict(type="response_item", timestamp=11, payload=dict(
            type="function_call", name="request_user_input_async", call_id="ask",
            arguments=json.dumps({"questions": [{"title": "Go?"}]}))),
            item("ask"), item("done"), dict(type="compacted", timestamp=9, payload={})]
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory) / "sample"
            for n in range(1, len(rows)+1):
                p.write_text("".join(json.dumps(r)+"\n" for r in rows[:n]))
                events = list(read_events(p))
                self.assertEqual([e["id"] for e in events],
                                 ["ask", "done", "line-4"][:max(1, n-1)])
