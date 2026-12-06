"""Opt-in, fee-free rehearsal of the bundled contract on the ASI public observer."""
import json
import hashlib
import os
from pathlib import Path
import sys
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import installation
from chain_observer import ASI_TESTNET_RPC, ObserverClient
from omega_chain_deploy import Deployer, decode


@unittest.skipUnless(os.getenv("DEFI_PUBLIC_TESTNET_SMOKE") == "1", "requires the public testnet profile")
class PublicTestnetTest(unittest.TestCase):
    @unittest.skipUnless(os.getenv("DEFI_WALLET_PLAN"), "requires a staged wallet plan")
    def test_assigned_seats_register_trade_and_reject_cross_seat_requests(self):
        plan = json.loads(Path(os.environ["DEFI_WALLET_PLAN"]).read_bytes())
        reader = installation.observer()
        self.assertEqual(reader.observer, ASI_TESTNET_RPC)
        self.assertEqual(plan["chain"], installation.identity())
        self.assertEqual(installation.check_genesis(writer=True), plan["chain"]["genesis"])
        block = reader.finalized_block()["blockHash"]
        source = installation.contract_source(plan["delegates"])
        self.assertEqual(hashlib.sha256(source.encode()).hexdigest(), plan["source"])
        for seat in plan["seats"]:
            mind = seat.split("/")[1]
            key = plan["delegates"].get(mind, plan["owner"])
            with self.subTest(mind=mind):
                body = f'''new snap in {{ api!("snapshot", hour, *snap) | for (@book <- snap) {{
                  match book.get("players").get("{mind}") {{ p => {{
                    if ((p.get("staked") == 10000n) and (p.get("buys") == 1) and (p.get("sales") == 1)
                        and (book.get("fillCount") == 2)) {{ verified!("passed") }} else {{ Nil }}
                  }} }} }} }}'''
                steps = [(other, "register", '"Other"', "Hive signer required")
                         for other, signer in plan["delegates"].items() if signer != key]
                steps += [(mind, "register", '"Assigned seat"', "ok"),
                          (mind, "stake", '("STBL", 10000n)', "ok"),
                          (mind, "buy", '("0", 1n, 1000n)', "ok"),
                          (mind, "sell", '(1n, 1000n, 1000n, 1)', "ok")]
                for n, (target, op, args, expected) in reversed(list(enumerate(steps))):
                    body = (f'new ack in {{ api!("execute", *auth, hour, "{target}", "{n}", "{op}", {args}, *ack) | '
                            f'for (@{json.dumps(expected)} <- ack) {{ {body} }} }}')
                term = ('new out, result(`rho:system:deployId`), auth(`rho:system:deployerId`), '
                        'lookup(`rho:registry:lookup`), found, clock(`rho:block:data`), ticks, '
                        'verified(`rho:execution:abort`) in { ' + source
                        + ' | for (@uri <- result) { lookup!(uri, *found) | clock!(*ticks) | '
                        'for (api <- found; @_, @ms, @_ <- ticks) { match ms / 3600000 { hour => { '
                        + body + ' } } } } }')
                # estimate-cost accepts the real public deployer identity but only returns a cost.
                # Its distinct user_abort response proves the last assertion ran. A missing
                # acknowledgement, ordinary completion or VM failure cannot pass the test.
                req = urllib.request.Request(reader.observer + "/api/estimate-cost?block_hash=" + block,
                    data=json.dumps({"term": term, "deployer": key}).encode(),
                    headers={"Content-Type": "application/json"})
                with self.assertRaises(urllib.error.HTTPError) as response:
                    urllib.request.urlopen(req, timeout=30).close()
                error = response.exception
                self.assertEqual((error.code, json.load(error).get("error")), (422, "user_abort"))
        print(f"Verified {len(plan['seats'])} assigned seats at public block {block}.")

    def test_permissionless_wallet_registration_and_control(self):
        reader = installation.observer()
        self.assertEqual(reader.observer, ASI_TESTNET_RPC)
        block = reader.finalized_block()
        # The seat key in the snapshot must be the VM-derived native address.
        # Both the invented name and copied local ID use ordinary public entry points.
        body = '''new r in { api!("snapshot", hour, *r) | for (@s <- r) {
          match s.get("players").get(who) { p => out!((s.get("registration"),
            s.get("players").size(), p.get("mind"), p.get("cash"), p.get("staked"), p.get("lots"))) }
        } }'''
        steps = [("*impostor", "m", "0", "register", '"Mind"', "Invalid wallet seat or command"),
                 ("*auth", "m", "1", "register", '"Mind"', "ok"),
                 ("*auth", "m", "1", "register", '"Mind"', "ok"),
                 ("*auth", "copy", "1", "register", '"Mind"', "Already registered"),
                 ("*auth", "m", "2", "stake", '("STBL",10000n)', "ok"),
                 ("*auth", "copy", "2", "stake", '("STBL",10000n)', "Wallet already registered to another mind this round"),
                 ("*auth", "m", "3", "buy", '("0",1n,1000n)', "ok")]
        for signer, mind, key, op, args, expected in reversed(steps):
            body = (f'new ack in {{ api!("walletExecute", {signer}, hour, "{mind}", "{key}", "{op}", {args}, *ack) | '
                    f'for (@v <- ack) {{ if (v == {json.dumps(expected)}) {{ {body} }} else {{ out!(v) }} }} }}')
        term = ('new out, result(`rho:system:deployId`), auth(`rho:system:deployerId`), impostor, '
                'lookup(`rho:registry:lookup`), found, clock(`rho:block:data`), ticks, addr(`rho:vault:address`), a in { '
                + installation.contract_source() + ' | for (@uri <- result) { lookup!(uri,*found) | clock!(*ticks) | '
                'addr!("fromDeployerId",*auth,*a) | for (api <- found; @_, @ms, @_ <- ticks; @who <- a) { '
                'match ms / 3600000 { hour => { ' + body + ' } } } } }')
        result = reader.query(term, block_hash=block["blockHash"])
        [report] = result["expr"]
        policy, count, mind, cash, staked, lots = decode(report)
        self.assertEqual((policy, count, mind, staked, lots), ("wallet-v1", 1, "m", 10000, 1))
        self.assertTrue(89000 <= cash <= 89400)

    def test_legacy_relay_installation_and_seven_seats(self):
        reader = ObserverClient.from_env()
        self.assertEqual(reader.observer, ASI_TESTNET_RPC)
        expected = Deployer().public_genesis_hash
        self.assertEqual(installation.pinned_genesis(), expected)
        self.assertEqual(installation.check_genesis(writer=True), expected)
        block = reader.finalized_block()
        names = ["Monopolist", "Oligarchy Member 1", "Oligarchy Member 2", "Oligarchy Member 3",
                 "Farmer", "Sniper", "High-Frequency Trader"]
        steps = [(name, "register", json.dumps(name)) for name in names]
        steps.extend([("Monopolist", "buy", '("0", 2n, 2000n)'),
                      ("Monopolist", "sell", '(2n, 2500n, 2000n, 1)'),
                      ("High-Frequency Trader", "buy", '("1", 2n, 5000n)'),
                      ("Farmer", "stake", '("STBL", 10000n)')])
        body = 'new reply in { api!("snapshot", hour, *reply) | for (@book <- reply) { out!((uri, book)) } }'
        for index, (name, action, args) in reversed(list(enumerate(steps))):
            body = (f'new ack in {{ api!("execute", *auth, hour, {json.dumps(name)}, "{index}", '
                    f'"{action}", {args}, *ack) | for (@v <- ack) {{ if (v == "ok") {{ {body} }} '
                    f'else {{ out!(("{action}", v)) }} }} }}')
        # An exploratory VM can supply a synthetic block clock. Use that same clock for
        # the actions while executing the production bytes and real registry interface.
        term = ('new out, result(`rho:system:deployId`), auth(`rho:system:deployerId`), '
                'lookup(`rho:registry:lookup`), found, clock(`rho:block:data`), ticks in { '
                + installation.contract_source({}) + ' | for (@uri <- result) { lookup!(uri, *found) | '
                'clock!(*ticks) | for (api <- found; @_, @ms, @_ <- ticks) { match ms / 3600000 '
                + '{ hour => { ' + body + ' } } } } }')
        result = reader.query(term, block_hash=block["blockHash"])
        self.assertEqual(len(result["expr"]), 1)
        uri, book = decode(result["expr"][0])
        self.assertRegex(uri, installation.URI)
        self.assertIsInstance(book, dict)
        self.assertEqual(set(book["players"]), set(names))
        treasury_spend = sum(f["unit"] * f["quantity"] for f in book["fills"].values() if f["seller"] == "")
        total_stables = sum(p["cash"] + p["staked"] for p in book["players"].values())
        self.assertEqual(total_stables + treasury_spend, 700000)
        self.assertEqual(book["players"]["Farmer"]["staked"], 10000)
        self.assertEqual(book["players"]["High-Frequency Trader"]["lots"], 2)
        self.assertEqual(book["auctions"]["0"]["sold"], 2)
        self.assertEqual(book["auctions"]["1"]["sold"], 2)
        self.assertEqual(book["fillCount"], 2)
        print(f"Public observer block {block['blockNumber']}, exploratory cost {result['cost']} phlo.")
