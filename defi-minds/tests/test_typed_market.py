import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from typed_market import action_from, command_for, market_request, native_reply


def answer(name, args):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"tool_calls": [
        {"function": {"name": name, "arguments": json.dumps(args)}}]}}]}


class MarketToolTests(unittest.TestCase):
    def setUp(self):
        self.q = {"round": 12, "block": 25, "as_of": 100, "end": 600, "genesis": "g", "demand": None,
                  "primary": {"id": "0", "price": "1.000", "remaining": 160, "end": 600},
                  "peer_asks": [], "my_listings": [], "escrow_lots": 0,
                  "me": {"cash": "21.000", "lots": 0, "staked_lots": 0, "buys": 0, "sales": 0}}

    def test_typed_tools_and_actor_bound_native_command(self):
        payload = market_request("high_frequency_trader", self.q)
        self.assertEqual([t["function"]["name"] for t in payload["tools"]], ["quote", "register", "buy", "sell"])
        params = dict(round=12, auction=0, quantity=1, max_payment="1.000")
        name, result = action_from(answer("buy", params), "high_frequency_trader", self.q)
        native = native_reply(command_for(name, result))
        fn = native["choices"][0]["message"]["tool_calls"][0]["function"]
        text = json.loads(fn["arguments"])["text"].splitlines()
        self.assertEqual(fn["name"], "hive-run-response")
        self.assertEqual(json.loads(text[0].removeprefix("app-act ")), {
            "program": "defi-benchmark", "action": "buy", "params": {**params, "genesis": "g"}})

    def test_tainted_read_params_discarded_and_complete_writes_only(self):
        self.assertEqual(action_from(answer("quote", {"actor": "another"}), "farmer", self.q), ("quote", {}))
        base = dict(round=12, auction=0, quantity=1, max_payment="1.000")
        for update in ({"round": 11}, {"quantity": 2}, {"max_payment": "2.000"}, {"wallet": "other"},
                       {"quantity": True}, {"max_payment": "1.0\nwait"}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                action_from(answer("buy", {**base, **update}), "high_frequency_trader", self.q)
        for name in ("stake", "register"):
            with self.assertRaises(ValueError):
                action_from(answer(name, {"round": 12}), "farmer", self.q)

    def test_registration_and_sale(self):
        self.q["me"] = None
        self.assertEqual(action_from(answer("register", {"round": 12}), "farmer", self.q)[1]["round"], 12)
        self.q["me"] = {"lots": 2}
        sale = dict(round=12, quantity=2, start_price="1.500", floor_price="1.200", seconds=120)
        self.assertEqual(action_from(answer("sell", sale), "farmer", self.q)[0], "sell")
        for update in ({"quantity": 3}, {"seconds": 501}, {"floor_price": "1.600"}):
            with self.assertRaises(ValueError):
                action_from(answer("sell", {**sale, **update}), "farmer", self.q)
