"""Execute the production contract in an isolated Rholang evaluation.

DEFI_TEST_API points at a disposable F1R3node /api with exploratory deploys.
The driver controls the block clock and registry wiring inside each evaluation.
"""
import json
import os
from pathlib import Path
import unittest
import urllib.error
import urllib.request

from omega_chain_deploy import decode

SOURCE = Path(__file__).resolve().parents[1] / "contracts/benchmark.rho"


@unittest.skipUnless(os.getenv("DEFI_TEST_API"), "requires a F1R3node exploratory endpoint")
class ContractTest(unittest.TestCase):
    def test_two_wallets_can_use_the_same_hive_id_without_sharing_funds(self):
        alice, bob = ("wallet-a", "same-id"), ("wallet-b", "same-id")
        steps = [(0, "register", '"Same name"', bob, "registration", "ok"),
                 (0, "stake", '("STBL",10000n)', alice, "early", "Register in this round first"),
                 (0, "register", '"Same name"', alice, "registration", "ok"),
                 (0, "stake", '("STBL",10000n)', alice, "trade", "ok"),
                 (0, "register", '"Second grant"', ("wallet-a", "alias"), "another", "Already registered"),
                 (0, "stake", '("STBL",10000n)', ("wallet-a", "alias"), "trade",
                  "Wallet already registered to another mind this round")]
        book, _ = self.execute(steps)
        self.assertEqual(set(book["players"]), {"wallet-a", "wallet-b"})
        self.assertEqual(book["players"]["wallet-a"]["cash"], 90000)
        self.assertEqual(book["players"]["wallet-b"]["cash"], 100000)

    def test_two_minds_and_hour_boundary(self):
        steps = [
            (0, "register", '"Alice"', "a", "r", "ok"),
            (0, "register", '"Alice"', "a", "r2", "Already registered"),
            (0, "register", '"Bob"', "b", "r", "ok"),
            (0, "stake", '("STBL", 50000n)', "a", "s", "ok"),
            (0, "stake", '("STBL", 50000n)', "a", "s", "ok"),  # replay
            (0, "stake", '("STBL", 60000n)', "a", "x", "Insufficient balance"),
            (0, "buy", '("0", 3n, 2999n)', "a", "limit", "Price exceeds balance or maximum payment"),
            (0, "buy", '("0", 3n, 3000n)', "a", "buy", "ok"),
            (0, "sell", '(2n, 8000n, 2000n, 1800)', "a", "sell", "ok"),
            (0, "stake", '("LOT", 1n)', "a", "stake-lot", "ok"),
            (900, "buy", '("1", 1n, 5000n)', "b", "bid", "ok"),
            (1800, "buy", '("1", 1n, 5000n)', "b", "expired",
             "Auction closed, insufficient inventory or self purchase"),
            (1800, "cancel", '"1"', "a", "cancel", "ok"),
            (1800, "claim", 'Nil', "a", "claim", "ok"),
            (1800, "unstake", '("STBL", 50000n)', "a", "u", "ok"),
            (1800, "buy", '("0", 4n, 3200n)', "a", "refill", "ok"),
            (1800, "sell", '(4n, 1200n, 1100n, 300)', "a", "consumer", "ok"),
            (1800, "sell", '(4n, 1200n, 1100n, 300)', "a", "consumer", "ok"),
            (1800, "fill-demand", '"2"', "b", "full", "No executable consumer bid"),
            (1860, "fill-demand", '"2"', "b", "next-minute", "ok"),
            (3600, "claim", "Nil", "a", "late", "Round closed or not yet open"),
            (3600, "register", '"Alice"', "a", "new", "ok"),
        ]
        old, fresh = self.execute(steps)
        a, b = old["players"]["a"], old["players"]["b"]
        self.assertEqual((a["cash"], a["staked"], a["lots"], a["lockedLots"]), (107060, 0, 1, 1))
        self.assertEqual((b["cash"], b["lots"]), (95000, 1))
        self.assertEqual(old["demand"], {"minute": 31, "used": 2, "budget": 199240, "retired": 4})
        self.assertEqual((a["buys"], a["sales"], b["buys"], old["fillCount"]), (2, 3, 1, 5))
        self.assertEqual((old["auctions"]["0"]["quantity"], old["auctions"]["2"]["sold"]), (153, 4))
        self.assertEqual(fresh["auctions"]["0"]["quantity"], 160)
        self.assertEqual((fresh["fillCount"], fresh["demand"]["budget"]), (0, 204000))
        self.assertEqual(fresh["players"]["a"]["cash"], 100000)
        self.assertEqual(len(fresh["players"]), 1)

    def test_opening_scarcity_and_multiple_independent_trader_fills(self):
        sizes = {"monopoly": 60, "oligarch1": 28, "oligarch2": 28, "oligarch3": 28,
                 "trader": 8, "farmer": 8, "sniper": 0}
        steps = [(0, "register", json.dumps(mind), mind, "register", "ok") for mind in sizes]
        for second, (mind, size) in enumerate(sizes.items(), 1):
            if size:
                steps.append((second, "buy", f'("0", {size}n, {size * 1000}n)', mind, "open", "ok"))
        steps.append((20, "sell", '(12n, 1320n, 1320n, 1800)', "monopoly", "offer", "ok"))
        # Each exploratory deploy has its own phlo limit. Carry the actual typed book
        # between short batches, using distinct command keys across checkpoints.
        checkpoint = self.execute(steps, checkpoint=True)
        steps = []
        for tick in range(6):
            when = 60 + tick * 120
            steps.extend([(when, "sell", '(2n, 1650n, 1650n, 60)', "trader", f"sell{tick}", "ok"),
                          (when + 5, "buy", '("1", 2n, 2640n)', "trader", f"buy{tick}", "ok")])
        checkpoint = self.execute(steps[:6], seed=checkpoint, checkpoint=True)
        book, _ = self.execute(steps[6:], seed=checkpoint)
        self.assertEqual(book["auctions"]["0"]["quantity"], 0)
        self.assertEqual(book["auctions"]["1"]["sold"], 12)
        self.assertEqual(book["demand"]["retired"], 12)
        self.assertEqual((book["players"]["trader"]["buys"], book["players"]["trader"]["sales"]), (7, 6))
        self.assertEqual(book["players"]["monopoly"]["sales"], 6)
        lot_total = sum(p["lots"] + p["lockedLots"] for p in book["players"].values())
        self.assertEqual(lot_total + book["demand"]["retired"], 160)

    @staticmethod
    def rho_literal(expr, *, numbered=False):
        (tag, obj), = expr.items()
        data = obj["data"]
        if tag == "ExprMap":
            fields = []
            for key, value in data.items():
                name = json.loads(key) if key.startswith('"') else key
                # Only the fill ring uses Int keys; auction IDs are numeric strings.
                literal = str(int(name)) if numbered else json.dumps(name)
                fields.append(literal + ": " + ContractTest.rho_literal(value, numbered=name == "fills"))
            return "{" + ", ".join(fields) + "}"
        if tag == "ExprString":
            return json.dumps(data)
        if tag in ("ExprBigInt", "ExprInt"):
            return str(int(data)) + ("n" if tag == "ExprBigInt" else "")
        raise AssertionError(f"Unexpected snapshot type {tag}")

    def execute(self, steps, *, seed=None, checkpoint=False):
        body = ('new old, fresh in { api!("snapshot", 0, *old) | api!("snapshot", 1, *fresh) | '
                'for (@a <- old; @b <- fresh) { out!((a,b)) } }')
        for ts, op, args, mind, key, expected in reversed(steps):
            wallet, mind = mind if isinstance(mind, tuple) else (mind, mind)
            hour = 1 if key == "new" else 0
            body = (f'new ack in {{ ticks!({ts*1000}) | '
                    f'api!("walletExecute", "{wallet}", {hour}, "{mind}", "{key}", "{op}", {args}, *ack) | '
                    f'for (@v <- ack) {{ if (v == {json.dumps(expected)}) {{ {body} }} '
                    f'else {{ out!(("{key}",v)) }} }} }}')
        body = ('new impostor, res in { api!("walletExecute", *impostor, 0, "z", "r", "register", "Z", *res) | '
                'for (@"Invalid wallet seat or command" <- res) {' + body + '} }')
        src = SOURCE.read_text().replace('clock(`rho:block:data`)', 'clock, ticks')
        # The market scenarios need several identities in one VM evaluation. The public
        # observer smoke test separately exercises the real deployer-to-vault primitive.
        src = src.replace('addr(`rho:vault:address`)', 'addr')
        if seed is not None:
            src = src.replace('rounds!({}) |', 'new state, receipts in { state!(' + self.rho_literal(seed)
                              + ') | receipts!({}) | rounds!({0: (*state, *receipts)}) } |', 1)
        start = src.index('  insert!(bundle+')
        src = src[:start] + '  contract addr(@"fromDeployerId", @identity, ret) = {ret!(identity)} | contract clock(ret) = {for (@t <- ticks){ret!(0,t,"")}} | ' + body + '\n}'
        term = 'new out in {' + src + '}'
        req = urllib.request.Request(os.environ["DEFI_TEST_API"] + '/explore-deploy',
                                     data=json.dumps({"term": term}).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as res:
                values = json.load(res)["expr"]
        except urllib.error.HTTPError as exc:
            self.fail(exc.read().decode()[:2000])
        self.assertEqual(len(values), 1)
        old, fresh = decode(values[0])
        self.assertIsInstance(old, dict, (old, fresh))
        return values[0]["ExprTuple"]["data"][0] if checkpoint else (old, fresh)
