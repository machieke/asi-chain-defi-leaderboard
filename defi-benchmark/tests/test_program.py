import asyncio
import hashlib
import io
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
import program
import join


class ProgramTests(unittest.TestCase):
    def test_external_wallet_signup_can_print_unsigned_term_and_confirm_local_submission(self):
        uri = "rho:id:" + "a" * 54
        args = ["join.py", "--uri", uri, "--mind", "my-mind", "--name", 'Ada "DeFi"']
        setup = join.installation
        self.enterContext(patch.object(setup, "check_genesis"))
        self.enterContext(patch.object(setup, "observer")).return_value.finalized_block.return_value = {
            "timestamp": 3600000, "blockHash": "b" * 64}
        book = {"registration": "wallet-v1", "players": {}}
        self.enterContext(patch.object(program, "snapshot", return_value=book))
        writer = self.enterContext(patch.object(setup, "deployer")).return_value
        with patch.object(sys, "argv", args + ["--print-term"]), patch("sys.stdout", new_callable=io.StringIO) as out:
            join.main()
            term = out.getvalue().strip()
        self.assertIn('api!("walletExecute", *auth, 1, "my-mind",', term)
        writer.prepare.assert_not_called()
        writer.prepare.return_value = {"deployer": "public", "signature": "sig", "data": {"phloLimit": 5, "phloPrice":"1"}}
        writer.receipt.return_value = {"state":"committed", "value":"ok"}
        self.enterContext(patch.object(setup, "account", return_value={"address":"my-address", "balance":"5"}))
        with patch.object(sys, "argv", args), patch("sys.stdout", new_callable=io.StringIO):
            join.main()
            writer.prepare.assert_called_with(term)
            book["players"]["my-address"] = {"mind":"my-mind"}
            join.main()
        writer.submit.assert_called_once_with(writer.prepare.return_value)

    def test_round_cutover_preserves_old_books_and_selects_the_new_contract(self):
        old, new = ("rho:id:" + c * 54 for c in ("a", "b"))
        state = {"uri": old, "upgrades": [{"from_round": 101, "uri": new}]}
        with patch.object(program.installation, "reconcile", return_value=state):
            self.assertEqual(program.contract_uri(100), old)
            self.assertEqual(program.contract_uri(101), new)
            self.assertEqual(program.contract_uri(200), new)

    def test_standing_instructions_are_round_bound_and_require_positive_spread(self):
        ctx = SimpleNamespace(actor={"kind": "mind", "id": "t"})
        params = {"round": 101, "clip": 2, "inventory": 8, "limit": 32,
                  "buy_limit": "1.42", "sell_floor": "1.45"}
        with patch.object(program, "standings", return_value={"round": 100, "demand": None}) as read:
            result = program.perform(ctx, "maker-order", params)
            self.assertEqual(result["detail"]["buy_limit"], "1.420")
            read.assert_called_with(trader="t", ctx=ctx)
            for bad in ({"round": 100}, {"round": 102}, {"limit": 49}, {"inventory": 1}, {"sell_floor": "1.4"}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    program.perform(ctx, "maker-order", {**params, **bad})
            self.assertEqual(program.perform(ctx, "opening-order", {"round": 101, "quantity": 0})["detail"],
                             {"round": 101, "quantity": 0})

    def test_final_scoring_and_ties(self):
        player = {"name": "Example", "cash": 50000, "staked": 50000, "pending": 200,
                  "remainder": 0, "lockedLots": 1, "lots": 500, "updated": 0}
        book = {"players": {"b": player, "a": player}, "auctions": {}}
        # Two hours later, principal plus exactly one hour of accrued STBL.
        with patch.object(program, "fetch_round", return_value=(0, 2, 7200, {"blockNumber": 1, "blockHash": "abc"}, book)):
            rows = program.standings(0)["players"]
        self.assertEqual([(p["id"], p["rank"], p["score"], p["gain"]) for p in rows],
                         [("a", 1, "107.200", "7.200"), ("b", 1, "107.200", "7.200")])

    def test_orbit_includes_all_ranked_minds_and_settled_cash_endpoints(self):
        player = {"name": "Shared display name", "cash": 100000, "staked": 0, "pending": 0,
                  "remainder": 0, "lockedLots": 0, "lots": 0, "updated": 0}
        ask = {"seller": "", "initial": 160, "quantity": 125, "sold": 35, "start": 0,
               "end": 3600, "high": 1000, "low": 600}
        book = {"players": {f"id-{n}": player for n in range(program.PAGE_SIZE + 1)},
                "auctions": {"0": ask, "1": dict(ask, seller="id-1", quantity=3)},
                "demand": {"minute": 0, "used": 0, "budget": 204000, "retired": 0},
                "fills": {1: {"n": 1, "auction": "1", "time": 5, "quantity": 3, "unit": 1278,
                              "buyer": "id-2", "seller": "id-1"}}, "fillCount": 1, "volume": 3834}
        with patch.object(program, "fetch_round", return_value=(0, 0, 10, {"blockNumber": 2, "blockHash": "h"}, book)):
            self.assertEqual(len(program.standings()["players"]), program.PAGE_SIZE)
            board = program.standings(orbit=True)
        self.assertEqual(len(board["players"]), program.PAGE_SIZE + 1)
        self.assertEqual(next(p for p in board["players"] if p["id"] == "id-1")["escrow_lots"], 3)
        fill = board["recent_fills"][0]
        self.assertEqual((fill["buyer_id"], fill["seller_id"], fill["total"]), ("id-2", "id-1", "3.834"))

    def test_identity_and_parameters_checked_before_signing(self):
        ctx = SimpleNamespace(actor={"kind": "person", "id": "m1"}, command={"idempotency_key": "one"})
        with patch.object(program.installation, "deployer") as signer:
            for params in ({"round": 1}, {"round": 1, "mind": "someone-else"}):
                result = asyncio.run(program.act(ctx, "register", [], params))
                self.assertEqual(result["status"], "refused")
            signer.assert_not_called()
        for value in ("0.0001", -1, "1e3", "1n", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                program.amount(value)
        self.assertEqual(program.amount("0.001"), 1)

    def test_mind_deploy_uses_assignment_and_requires_installing_signer(self):
        try:
            from omega_chain_wallet import Wallet
            from omega_chain_wallet.deploy import prepare_deploy
        except ModuleNotFoundError:
            self.skipTest("requires the scoped host wallet")
        import os
        import tempfile

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"OMEGA_CHAIN_WALLET_DIR": str(root / "records"),
                                                  "OMEGA_CHAIN_WALLET_CONFIG_DIR": str(root / "config")}))
        wallet = Wallet.from_env()
        wallet.initialize()
        owner, other = wallet.generate(), wallet.generate()
        self.enterContext(patch.object(program.installation, "check_genesis"))
        self.enterContext(patch.object(program.installation, "reconcile", return_value={
            "uri": "rho:id:" + "a" * 54, "signer": owner, "wallet": True}))
        writer = self.enterContext(patch.object(program.installation, "deployer")).return_value
        writer.prepare.return_value = {"deployer": owner, "signature": "abc"}
        ctx = SimpleNamespace(swarm_id="alpha", actor={"kind": "mind", "id": "m", "route": "agent",
                                                      "swarm_id": "alpha"}, command={"idempotency_key": "one"})

        wallet.assign("alpha", None, other, revision=wallet.assignments("alpha").revision)
        with self.assertRaisesRegex(ValueError, "required by this contract"):
            program.submit(ctx, "claim", {"round": 1})
        writer.prepare.assert_not_called()
        writer.submit.assert_not_called()
        wallet.assign("alpha", "m", owner, revision=wallet.assignments("alpha").revision)
        result = program.submit(ctx, "claim", {"round": 1})
        self.assertEqual(result["status"], "started")
        self.assertEqual(writer.prepare.call_args.kwargs, {"wallet_public_key": owner})
        writer.submit.assert_called_once_with(writer.prepare.return_value)

    def test_hive_ui_lock_covers_the_served_bytes(self):
        folder = APP / "ui"
        actual = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in folder.iterdir() if p.name != "bundle.lock.json"}
        self.assertEqual(actual, json.loads((folder / "bundle.lock.json").read_text())["files"])
