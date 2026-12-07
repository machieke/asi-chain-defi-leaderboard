"""Exercise the Hive action entry point with real wallet assignments and local signing."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import program
import deploy
from chain_observer import ObserverClient
from omega_chain_deploy import Deployer

try:
    from omega_chain_wallet import NO_ASSIGNMENT, Wallet, network_revision
    from omega_chain_wallet.networks import NetworkProfile
except ImportError:
    Wallet = None


@unittest.skipUnless(Wallet, "requires the wallet with network assignments")
class WalletAssignmentTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "HIVE_DATA_DIR": str(root), "OMEGA_CHAIN_WALLET_DIR": str(root / "wallet"),
            "OMEGA_CHAIN_WALLET_CONFIG_DIR": str(root / "config"), "CHAIN_NETWORK_ID": "lab",
            "CHAIN_SHARD_ID": "test", "CHAIN_OBSERVER_URL": "http://127.0.0.1:40453",
            "CHAIN_DEPLOY_URL": "http://127.0.0.1:40413", "CHAIN_DEPLOY_PUBLIC_KEY": "",
            "CHAIN_DEPLOY_KEY_FILE": "", "DEFI_BENCHMARK_GENESIS_HASH": "", "DEFI_BENCHMARK_URI": "",
        }))
        self.wallet = Wallet.from_env()
        self.wallet.initialize()
        self.owner = self.wallet.generate("Competition")
        self.other = self.wallet.generate("Other signer")
        self.operator = SimpleNamespace(swarm_id="alpha",
            viewer={"kind": "operator", "local_operator": True, "route": "operator", "swarm_id": "alpha"},
            actor={"kind": "person", "local_operator": True, "route": "operator", "swarm_id": "alpha"})
        self.mind = SimpleNamespace(swarm_id="alpha", command={"idempotency_key": "claim-1"},
            actor={"kind": "mind", "id": "m", "route": "agent", "swarm_id": "alpha"})
        self.fields = NetworkProfile.host().fields()
        self.confirm = {"signer": self.owner, "max_fee": "5000000"}
        self.enterContext(patch.object(program.installation, "account", return_value={"balance": "5000000"}))
        # No external nodes. Give distinct shards distinct finalized genesis blocks.
        self.enterContext(patch.object(ObserverClient, "status", return_value={"isReady": True}))
        def probe(client, term, **kw):
            self.assertIn('matches BigInt', term)
            return {"expr": [{"ExprTuple": {"data": [{"ExprBool": {"data": True}},
                {"ExprBool": {"data": client.network_id == "sfi-testnet"}}]}}]}
        self.enterContext(patch.object(ObserverClient, "query", autospec=True, side_effect=probe))
        self.enterContext(patch.object(program.installation, "genesis_header",
            side_effect=lambda http, base, shard: "a" * 64 if shard == "test" else "b" * 64))
        self.submissions = []
        self.enterContext(patch.object(Deployer, "request", autospec=True, side_effect=self.transport))

    def transport(self, writer, path, payload=None):
        if path == "status":
            return {"isReady": True, "isReadOnly": False, "isValidator": True,
                    "networkId": writer.network, "shardId": writer.shard,
                    "minPhloPrice": 1 if writer.network == "sfi-testnet" else "1"}
        if path == "last-finalized-block?view=summary":
            return {"blockNumber": 42}
        if path == "deploy":
            self.submissions.append((writer.base, payload))
            return {}
        self.fail(f"Unexpected transport request: {path}")

    def profile(self, name, **updates):
        return self.wallet.save_network(None, {**self.fields, "name": name, **updates},
                                        revision=network_revision(self.wallet.networks()))

    def assign(self, mind, signer, network):
        self.wallet.assign("alpha", mind, signer, network=network, revision=self.wallet.assignments("alpha").revision)

    def act(self, ctx, action, params):
        return asyncio.run(program.act(ctx, action, [], params))

    def test_operator_confirmations_and_saved_deployment(self):
        incompatible = self.profile("Other shard", shard="elsewhere")
        self.assign(None, self.other, None)
        info = program.installation.panel(self.operator, {})
        self.assertEqual((info["keys"], info["selected"]), ([self.other], self.other))
        self.assertEqual(self.act(self.operator, "deploy-benchmark", self.confirm)["status"], "refused")
        self.assign(None, NO_ASSIGNMENT, None)
        self.assertIn("disabled", self.act(self.operator, "deploy-benchmark", self.confirm)["message"])
        self.assign(None, self.owner, incompatible)
        with patch.object(Wallet, "sign_digest", side_effect=AssertionError("signed on a mismatching network")):
            self.assertIn("network differs", self.act(self.operator, "deploy-benchmark", self.confirm)["message"])
        self.assertEqual(self.submissions, [])
        self.assertEqual(program.installation.read(), {})

        self.assign(None, self.owner, self.profile("Same connection"))
        with patch.object(Deployer, "submit", side_effect=OSError("lost response")):
            pending = self.act(self.operator, "deploy-benchmark", self.confirm)
        signed = program.installation.read()["signed"]
        self.assertEqual(pending["receipt"]["id"], signed["signature"])
        self.assertEqual(signed["deployer"], self.owner)
        self.assign(None, NO_ASSIGNMENT, incompatible)
        resumed = self.act(self.operator, "resume-deployment", {})
        self.assertEqual(resumed["receipt"]["id"], signed["signature"])
        self.assertEqual(self.submissions, [(self.fields["validator"], signed)])

    def test_mind_inheritance_overrides_and_disabled_signing(self):
        with program.installation.exclusive() as root:
            program.installation.save({"phase": "ready", "chain": program.installation.identity(),
                "uri": "rho:id:" + "a" * 54, "signer": self.owner, "wallet": True}, root)
        self.wallet.save_network("host", self.fields | {"validator": "http://127.0.0.1:41413"},
                                 revision=network_revision(self.wallet.networks()))
        claim = {"round": 1}
        self.assertIn("finish contract setup", self.act(self.mind, "claim", claim)["message"])
        match = self.profile("Competition")
        self.assign(None, self.owner, match)
        for field, value in (("chain", "other"), ("shard", "other"), ("observer", "http://127.0.0.1:41453"),
                             ("validator", "http://127.0.0.1:41413")):
            with self.subTest(field=field):
                self.assign("m", None, self.profile(field, **{field: value}))
                self.assertIn("network differs", self.act(self.mind, "claim", claim)["message"])
        self.assign("m", self.other, None)
        self.assertIn("required by this contract", self.act(self.mind, "claim", claim)["message"])
        self.assign("m", NO_ASSIGNMENT, None)
        self.assertIn("disabled", self.act(self.mind, "claim", claim)["message"])
        self.assertEqual(self.submissions, [])

        self.assign("m", None, None)
        result = self.act(self.mind, "claim", claim)
        [(url, signed)] = self.submissions
        self.assertEqual((url, signed["deployer"], signed["data"]["shardId"]),
                         (self.fields["validator"], self.owner, self.fields["shard"]))
        self.assertEqual(result["receipt"]["id"], signed["signature"])

    def test_prepared_upgrade_uses_real_assignments_only_from_cutover(self):
        setup = program.installation
        self.enterContext(patch.object(deploy, "installation", setup))
        old, new = ("rho:id:" + c * 54 for c in "ab")
        with setup.exclusive() as root:
            setup.save({"phase": "ready", "chain": setup.identity(), "uri": old,
                        "signer": self.owner, "wallet": True}, root)
        self.assign(None, self.owner, None)
        self.assign("m", self.other, None)
        seats = ["alpha/m", "alpha/relay"]
        deploy.prepare_next_round(seats)
        root = setup.directory()
        stage, = (root / "releases").iterdir()
        self.assertEqual(self.submissions, [])
        self.assertFalse((stage / "installation.json").exists())
        self.assertEqual(program.contract_uri(101), old)
        with self.assertRaisesRegex(ValueError, "Duplicate mind"):
            deploy.wallet_plan(setup.read(), seats + ["beta/m"])
        self.assign("relay", self.other, None)
        with self.assertRaisesRegex(ValueError, "own wallet"):
            deploy.wallet_plan(setup.read(), seats)
        self.assign("relay", None, None)
        self.assign("m", None, None)
        with self.assertRaisesRegex(ValueError, "assignments changed"):
            deploy.next_round_upgrade(stage.name)
        self.assertEqual(self.submissions, [])
        self.assign("m", self.other, None)
        with patch.object(Deployer, "receipt", return_value={"state": "committed", "value": new}), \
                patch.object(ObserverClient, "finalized_block", return_value={"timestamp": 360000000}), \
                patch("deploy.time.time", return_value=360000):
            deploy.next_round_upgrade(stage.name)
            deploy.next_round_upgrade(stage.name)
        [(_, signed)] = self.submissions
        self.assertEqual(signed["deployer"], self.owner)
        self.assertEqual(signed["data"]["term"], setup.contract_source({"m": self.other}))
        self.assertEqual((program.contract_uri(100), program.contract_uri(101)), (old, new))
        self.assertIn("required by this contract", self.act(self.mind, "register", {"round": 100})["message"])
        for action, args in [("register", {}), ("stake", {"asset": "STBL", "amount": "10"}),
                             ("buy", {"auction": 0, "quantity": 1, "max_payment": "2"}),
                             ("sell", {"quantity": 1, "start_price": "1", "floor_price": "1", "seconds": 1})]:
            self.assertEqual(self.act(self.mind, action, {"round": 101, **args})["status"], "started")
            _, transaction = self.submissions[-1]
            self.assertEqual(transaction["deployer"], self.other)
            self.assertIn(new, transaction["data"]["term"])
        self.assign("m", None, None)
        with patch.object(Wallet, "sign_digest", side_effect=AssertionError("signed using a changed assignment")):
            self.assertEqual(self.act(self.mind, "claim", {"round": 101})["status"], "refused")
        self.assertEqual(len(self.submissions), 5)

        # A competition with historical signer-bound seats can upgrade without a seat plan.
        open_uri = "rho:id:" + "c" * 54
        with patch.object(Deployer, "receipt", return_value={"state": "committed", "value": open_uri}), \
                patch.object(ObserverClient, "finalized_block", return_value={"timestamp": 363600000}), \
                patch("deploy.time.time", return_value=363600):
            deploy.next_round_upgrade()
        self.assertEqual(program.contract_uri(101), new)
        self.assertEqual(program.round_contract(102)[1]["registration"], "wallet-v1")
        self.assign("m", self.other, None)
        self.assertEqual(self.act(self.mind, "register", {"round": 102})["status"], "started")
        self.assertIn('"walletExecute"', self.submissions[-1][1]["data"]["term"])

    def test_independent_hive_registers_with_personal_signer_using_only_uri(self):
        uri = "rho:id:" + "c" * 54
        self.enterContext(patch.dict(os.environ, {"DEFI_BENCHMARK_URI": uri, "CHAIN_DEPLOY_PUBLIC_KEY": self.owner}))
        info = {"expr": [{"ExprMap": {"data": {"registration": {"ExprString": {"data": "wallet-v1"}},
                                              "players": {"ExprMap": {"data": {}}}}}}]}
        query = self.enterContext(patch.object(ObserverClient, "query", return_value=info))
        self.assertEqual(self.act(self.mind, "register", {"round": 100})["status"], "refused")
        self.assertEqual(self.submissions, [])
        self.mind.swarm = {"owner": "user:visitor"}
        own = Wallet.from_env(principal="user:visitor")
        key = own.generate("Visiting mind")
        own.assign("alpha", "m", key, revision=own.assignments("alpha").revision)
        for action, args in [("register", {}), ("stake", {"asset":"STBL", "amount":"10"})]:
            response = self.act(self.mind, action, {"round": 100, **args})
            self.assertEqual(response["status"], "started", response)
            tx = self.submissions[-1][1]
            self.assertEqual(tx["deployer"], key)
            self.assertIn(uri, tx["data"]["term"])
            self.assertIn('api!("walletExecute", *auth, 100, "m",', tx["data"]["term"])
            self.assertIn(uri, query.call_args.args[0])
        self.assertEqual(program.installation.read(), {})
        from omega_chain_wallet.balances import native_address
        seat = native_address(key)
        p = {"mind":"m", "name":"Same name", "cash":100000, "staked":0, "lockedLots":0, "lots":0,
             "remainder":0, "pending":0, "updated":360000}
        auction = {"seller":"", "start":360000, "end":363600, "high":1000, "low":600, "quantity":160}
        book = {"registration":"wallet-v1", "players":{seat:p, "other-wallet":dict(p, cash=50000)},
                "auctions":{"0":auction}}
        with patch.object(program, "fetch_round", return_value=(100, 100, 360000, {"blockNumber":42}, book)):
            self.mind.read_only = True
            quote = self.act(self.mind, "quote", {})["detail"]
            self.assertEqual((quote["seat_id"], quote["me"]["id"], quote["me"]["cash"]), (seat, seat, "100.000"))
            p["mind"] = "different"
            self.assertIn("another mind", self.act(self.mind, "quote", {})["message"])
            self.mind.read_only = False
        self.mind.swarm = {"owner": "user:another"}
        self.assertEqual(self.act(self.mind, "register", {"round": 100})["status"], "refused")
        self.assertEqual(len(self.submissions), 2)

    def test_sfi_confirm_uses_selected_network_and_assigned_signer(self):
        sfi = self.profile("SFI devnet", chain="sfi-testnet", shard="root",
                           observer="http://3.68.98.65:83", validator="http://3.68.98.65:80/validator")
        self.assign(None, self.owner, "host")
        revision = self.wallet.assignments("alpha").revision
        focus = "network:" + sfi + "|setup:"
        item = program.view(self.operator, focus, "unfold")["items"][0]
        self.assertEqual(item["setup"]["selected"], self.owner)
        params = dict(self.confirm, network=sfi, network_scope=item["walletNetworks"]["scope"])
        self.assertEqual(self.act(self.mind, "deploy-benchmark", params)["status"], "refused")
        self.assertEqual(self.act(self.operator, "deploy-benchmark", dict(params, signer=self.other))["status"], "refused")
        result = self.act(self.operator, "deploy-benchmark", params)
        self.assertEqual(result["status"], "started", result)
        [(endpoint, signed)] = self.submissions
        self.assertEqual((endpoint, signed["data"]["shardId"], signed["deployer"]),
                         ("http://3.68.98.65:80", "root", self.owner))
        self.assertEqual(self.wallet.assignments("alpha").revision, revision)
        self.assertEqual(program.installation.read(), {})
        self.assertEqual(self.wallet.selection_for_context(self.mind)[1], self.wallet.networks()["host"])
        self.assertIs(type(signed["data"]["phloPrice"]), int)
        self.assertNotIn(r"/\ BigInt", signed["data"]["term"])
        self.assertIn('"amountType": "Int"', signed["data"]["term"])
        self.assign(None, self.owner, sfi)
        with patch.object(Deployer, "receipt", return_value={"state": "committed", "value": "rho:id:" + "c"*54}):
            for action, args, expected in [
                ("stake", {"asset":"STBL", "amount":"10"}, '("STBL", 10000)'),
                ("buy", {"auction":0, "quantity":1, "max_payment":"1"}, '("0", 1, 1000)'),
                ("sell", {"quantity":1, "start_price":"2", "floor_price":"1", "seconds":60}, '(1, 2000, 1000, 60)'),
            ]:
                result = self.act(self.mind, action, {"round": 100, **args})
                self.assertEqual(result["status"], "started", result)
                self.assertIn(expected, self.submissions[-1][1]["data"]["term"])

    def test_operator_picker_scopes_views_deployment_and_recovery(self):
        profile = self.profile("Second network", shard="elsewhere", validator="http://127.0.0.1:41413")
        focus = "network:" + profile + "|round:current:1"
        def view(focus):
            return program.view(self.operator, focus, "unfold")["items"][0]

        host = view(None)
        selected = view(focus)
        self.assertEqual((host["setup"]["shard"], selected["setup"]["shard"]), ("test", "elsewhere"))
        choices = selected["walletNetworks"]
        self.assertEqual((choices["default"], choices["selected"]), ("host", profile))
        self.assertNotEqual(choices["scope"], host["walletNetworks"]["scope"])
        params = dict(self.confirm, network=profile, network_scope=choices["scope"])
        with patch.dict(os.environ, {"DEFI_BENCHMARK_URI": "rho:id:" + "a" * 54}):
            self.assertIn("setup", view(focus))  # environment override applies only on its own connection
        with patch.object(Deployer, "submit", side_effect=OSError("lost response")):
            saved = self.act(self.operator, "deploy-benchmark", params)
        self.assertIn("receipt", saved, saved)
        self.assertEqual(program.installation.read(), {})
        self.assign(None, self.owner, profile)
        with patch.object(Deployer, "receipt", return_value={"state": "pending"}):
            self.assertEqual(view(None)["walletNetworks"]["scope"], choices["scope"])
        self.assertIn("network changed", self.act(self.operator, "deploy-benchmark",
            dict(self.confirm, network="auto", network_scope=host["walletNetworks"]["scope"]))["message"])
        self.assertIn("network changed", self.act(self.mind, "claim", {"round": 1, "genesis": "a" * 64})["message"])
        with patch.object(Deployer, "receipt", return_value={"state": "pending"}):
            self.assertEqual(view(focus)["setup"]["id"], saved["receipt"]["id"])
        resumed = self.act(self.operator, "resume-deployment", {"network": profile, "network_scope": choices["scope"]})
        self.assertEqual(resumed["receipt"]["id"], saved["receipt"]["id"])
        [(endpoint, signed)] = self.submissions
        self.assertEqual((endpoint, signed["data"]["shardId"]), ("http://127.0.0.1:41413", "elsewhere"))

    def test_deployments_on_custom_wallet_networks_coexist(self):
        setup = program.installation
        self.assign(None, self.owner, "host")
        revision = self.wallet.assignments("alpha").revision
        profiles = {}
        for chain, letter in (("luna", "c"), ("nova", "d")):
            base = f"https://rpc.example.org/{chain}"
            key = self.profile(chain, chain=chain, shard="root", observer=base + "/read/api", validator=base + "/write")
            profiles[key] = (base, "rho:id:" + letter * 54)

        # Clones may share genesis and shard while advertising different network IDs.
        with patch.object(setup, "genesis_header", return_value="b" * 64):
            params = {}
            for key, (base, _) in profiles.items():
                item = program.view(self.operator, "network:" + key + "|setup:", "unfold")["items"][0]
                params[key] = dict(self.confirm, network=key, network_scope=item["walletNetworks"]["scope"])
                result = self.act(self.operator, "deploy-benchmark", params[key])
                self.assertEqual(result["status"], "started", result)
                self.assertEqual(self.submissions[-1][0], base + "/write")
            receipts = {tx["signature"]: uri for (_, tx), (_, uri) in zip(self.submissions, profiles.values(), strict=True)}
            for key, (base, uri) in profiles.items():
                with setup.on_network(self.wallet.networks()[key]):
                    self.assertEqual(setup.observer().observer, base + "/read")
                    with patch.object(Deployer, "receipt", side_effect=lambda tx: {"state": "committed", "value": receipts[tx]}):
                        self.assertEqual(setup.reconcile()["uri"], uri)
                self.assertEqual(self.act(self.operator, "deploy-benchmark", params[key])["status"], "done")
        self.assertEqual(len(self.submissions), 2)
        self.assertEqual(self.wallet.assignments("alpha").revision, revision)
        self.assertEqual(setup.read(), {})

    def test_picker_does_not_accept_endpoints_or_disclose_the_catalog_to_minds(self):
        unknown = program.view(self.operator, "network:https://bad.invalid|orbit:current", "unfold")["items"][0]
        self.assertIn("unavailable", unknown["summary"])
        self.assertEqual(unknown["walletNetworks"]["default"], "host")
        result = program.view(self.mind, "network:host|round:current:1", "unfold")
        self.assertNotIn("walletNetworks", result["items"][0])
        self.assertEqual(self.act(self.mind, "deploy-benchmark", dict(self.confirm, network="host", network_scope="a"*64))["status"], "refused")

    def test_existing_genesis_journal_is_reused_only_by_its_original_chain(self):
        setup = program.installation
        one = self.profile("First", chain="first", shard="root")
        two = self.profile("Second", chain="second", shard="root")
        with setup.on_network(self.wallet.networks()[one]):
            legacy = setup.directory().parent
            with setup.exclusive(legacy):
                setup.save({"phase": "ready", "chain": setup.identity(), "uri": "rho:id:" + "c" * 54}, legacy)
            self.assertEqual(setup.directory(), legacy)
            self.assertEqual(setup.read()["phase"], "ready")
        with setup.on_network(self.wallet.networks()[two]):
            self.assertEqual(setup.directory().parent, legacy)
            self.assertEqual(setup.read(), {})

    def test_profile_edit_changes_scope_while_another_view_keeps_its_connection(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        profile = self.profile("Other shard", shard="another")
        meet = Barrier(2)
        def resolve(key):
            with program.installation.on_network(self.wallet.networks()[key]):
                meet.wait(timeout=4)
                return program.installation.identity(), program.installation.network_scope()
        with ThreadPoolExecutor(max_workers=2) as pool:
            host, other = pool.map(resolve, ("host", profile))
        self.assertEqual((host[0]["shard"], other[0]["shard"]), ("test", "another"))
        self.wallet.save_network(profile, self.fields | {"name": "Edited", "shard": "updated"},
                                 revision=network_revision(self.wallet.networks()))
        changed = self.act(self.operator, "deploy-benchmark", dict(self.confirm, network=profile, network_scope=other[1]))
        self.assertIn("network changed", changed["message"])
        self.assertEqual(self.submissions, [])
