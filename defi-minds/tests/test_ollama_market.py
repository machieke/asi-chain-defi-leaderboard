import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ollama_market import Market, MODEL, TRANSPORT, pending


class MarketRouteTests(unittest.TestCase):
    def test_only_assigned_native_turns_use_the_compact_route(self):
        with tempfile.TemporaryDirectory() as data:
            market = Market(Path(data), ["seat"], 11434)
            body = {"model": MODEL, "tools": [{"function": {"name": TRANSPORT}}],
                    "messages": [{"role": "user", "content": "quote the current market"}]}
            with patch.object(market, "review", return_value={"ok": True}) as review, patch.object(market, "infer") as infer:
                self.assertEqual(market.complete("seat", body), {"ok": True})
                review.assert_called_once_with("seat", "quote", "quote the current market")
                with self.assertRaises(PermissionError):
                    market.complete("other", body)
                body["messages"].append({"role": "user", "content": "[NO NEW USER INPUT]"})
                self.assertIn("wait", market.complete("seat", body)["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])
                body["messages"].append({"role": "user", "content": "What is my staking strategy?"})
                market.complete("seat", body)
                infer.assert_called_once_with(body)

    def test_side_effect_is_pending_until_observed_on_the_finalized_book(self):
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE TABLE program_actions(action,status,result,principal,program,created_at)")
            db.execute("INSERT INTO program_actions VALUES (?,?,?,?,?,?)",
                       ("buy", "done", json.dumps({"status": "started", "receipt": {"id": "test-deploy"}}),
                        "agent:seat", "defi-benchmark", "2026-12-07T06:00:00.000Z"))
            q = {"round": 1, "me": {"lots": 0}, "block": 23}
            settled = set()
            with patch("ollama_market.program.installation.deployer") as make:
                node = make.return_value
                node.request.return_value = {"state": "Pending"}
                self.assertTrue(pending(db, "seat", q, settled))
                node.request.side_effect = lambda path: ({"state": "Finalized", "latest_block_hash": "h"}
                    if path.startswith("deploy-finalization") else {"blockNumber": 24, "blockHash": "h"})
                self.assertTrue(pending(db, "seat", q, settled))
                q["block"] = 24
                self.assertFalse(pending(db, "seat", q, settled))
                node.request.reset_mock()
                self.assertFalse(pending(db, "seat", q, settled))
                node.request.assert_not_called()
