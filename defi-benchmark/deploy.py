"""Install the benchmark once, or recover its registry URI from a deploy ID."""
import argparse
import hashlib
import json
import os
from types import SimpleNamespace
import time

from omega_chain_deploy import Deployer
from chain_observer import ObserverClient
import installation


def current_installation():
    if os.environ.get("DEFI_BENCHMARK_URI"):
        raise ValueError("Choose the Hive-managed installation for an upgrade (unset DEFI_BENCHMARK_URI).")
    active = installation.read()
    if active.get("phase") != "ready":
        raise ValueError("Install the benchmark in the Hive first.")
    return active


def wallet_plan(active, seats):
    store = installation.wallet()
    writer = installation.deployer()
    delegates = {}
    seen = set()
    for seat in sorted(seats):
        swarm, sep, mind = seat.partition("/")
        if not sep or not installation.MIND_ID.fullmatch(swarm) or not installation.MIND_ID.fullmatch(mind):
            raise ValueError("Each seat must be a swarm ID and mind ID separated by a slash.")
        if mind in seen:
            raise ValueError(f"Duplicate mind in the wallet plan: {mind}")
        seen.add(mind)
        ctx = SimpleNamespace(swarm_id=swarm, actor={"kind": "mind", "route": "agent", "swarm_id": swarm, "id": mind})
        signer, profile = store.selection_for_context(ctx)
        if profile and (profile.chain, profile.shard, profile.observer, profile.validator) != installation.connection_fields(writer):
            raise ValueError(f"The wallet network for {mind} differs from the competition.")
        if signer and signer != active["signer"]:
            delegates[mind] = signer
    term = installation.contract_source(delegates)
    return {"chain": installation.identity(), "owner": active["signer"], "base": active["uri"],
            "seats": sorted(seats), "delegates": delegates, "source": hashlib.sha256(term.encode()).hexdigest()}


def prepare_next_round(seats):
    if not seats:
        raise ValueError("Supply the participating wallets with --seat SWARM_ID/MIND_ID.")
    active = current_installation()
    plan = wallet_plan(active, seats)
    stage = installation.directory() / "releases" / plan["source"]
    with installation.exclusive(stage):
        installation.save(plan, stage, filename="wallet-plan.json")
    print(f"Prepared {len(seats)} seats, including {len(plan['delegates'])} dedicated wallets.")
    print(stage / "wallet-plan.json")
    print(f"Activate with deploy.py --next-round --plan {plan['source']}")


def next_round_upgrade(plan_id=None):
    active = current_installation()
    source = plan_id or hashlib.sha256(installation.contract_source(
        amount_type=installation.deployment_amount_type()).encode()).hexdigest()
    if not installation.GENESIS.fullmatch(source):
        raise ValueError("Use the full release hash printed during preparation.")
    stage = installation.directory() / "releases" / source
    delegates = {}
    if plan_id:
        plan = json.loads((stage / "wallet-plan.json").read_bytes())
        if plan["source"] != source or wallet_plan(active, plan["seats"]) != plan:
            raise ValueError("The competition or wallet assignments changed. Prepare a new wallet plan.")
        delegates = plan["delegates"]
    markets = active.get("upgrades", [])
    previous = markets[-1] if markets else active
    if previous.get("source") == source:
        print("This contract release is already installed.")
        return
    if plan_id and previous.get("registration") == installation.WALLET_REGISTRATION:
        raise ValueError("This competition already uses open wallet registration.")
    prior = installation.reconcile(stage)
    if prior and (prior.get("signer") != active["signer"] or prior.get("source") != source
                  or prior.get("delegates", {}) != delegates):
        raise ValueError("The journaled deployment differs from this release or its installing wallet.")
    if prior.get("phase") != "ready":
        signer = active["signer"] if active["wallet"] else "host"
        fee = installation.PHLO_LIMIT * int(Deployer().writer_status()["minPhloPrice"])
        result = installation.install({"signer": signer, "max_fee": str(fee)}, root=stage,
                                      replay=prior.get("phase") == "prepared", delegates=delegates if plan_id else None,
                                      expected_owner=active["signer"])
        if result["status"] not in ("started", "done"):
            raise SystemExit(result["message"])
        print("Installation deploy", installation.read(stage)["id"], flush=True)
    deadline = time.monotonic() + 180
    while True:
        new = installation.reconcile(stage)
        if new["phase"] == "ready":
            break
        if new["phase"] == "failed" or time.monotonic() >= deadline:
            raise SystemExit(f"Deployment {new['id']} is {new['phase']}. Rerun --next-round to resume.")
        time.sleep(2)
    if new.get("source") != source or new.get("delegates", {}) != delegates:
        raise ValueError("The finalized release does not match the prepared wallet plan.")
    if new["signer"] != active["signer"]:
        raise SystemExit("The new release must use the existing competition signer.")
    with installation.exclusive():
        state = installation.read()
        if state.get("uri") != active["uri"] or state.get("signer") != new["signer"]:
            raise SystemExit("The active competition changed during deployment.")
        markets = state.setdefault("upgrades", [])
        if markets and markets[-1]["source"] == source:
            return
        if markets != active.get("upgrades", []):
            raise ValueError("Another release was scheduled during deployment. Check its cutover first.")
        block = ObserverClient.from_env().finalized_block()
        hour = max(int(block["timestamp"]) // 1000, int(time.time())) // 3600 + 1
        if markets and markets[-1]["from_round"] >= hour:
            raise SystemExit(f"Another release is already scheduled for round {hour}.")
        market = {"from_round": hour, "uri": new["uri"], "id": new["id"], "source": source, "delegates": delegates}
        if "registration" in new:
            market["registration"] = new["registration"]
        if "amountType" in new:
            market["amountType"] = new["amountType"]
        markets.append(market)
        installation.save(state)
    print(f"Round {hour} and later use {new['uri']}. Previous rounds keep their original contract.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", metavar="DEPLOY_ID", help="follow an existing installation")
    mode.add_argument("--next-round", action="store_true", help="upgrade a Hive-managed competition at the next UTC hour")
    mode.add_argument("--show-genesis", action="store_true",
                      help="print the shared finalized genesis hash of the configured reader and writer")
    mode.add_argument("--prepare-next-round", action="store_true", help="stage a legacy v0.7 signer-list release")
    parser.add_argument("--seat", action="append", default=[], metavar="SWARM_ID/MIND_ID", help="repeat for each participating mind")
    parser.add_argument("--plan", metavar="RELEASE_HASH", help="use a staged wallet plan with --next-round")
    args = parser.parse_args()
    if (args.seat and not args.prepare_next_round) or (args.plan and not args.next_round):
        parser.error("--seat belongs to --prepare-next-round and --plan belongs to --next-round")
    if args.prepare_next_round:
        installation.check_genesis(writer=True)
        return prepare_next_round(args.seat)
    if args.show_genesis:
        print(installation.check_genesis(discover=True))
        return
    installation.check_genesis(writer=True)
    if args.next_round:
        return next_round_upgrade(args.plan)
    client = Deployer()
    deploy_id = args.resume
    if not deploy_id:
        signed = client.prepare(installation.contract_source(amount_type=installation.deployment_amount_type()))
        deploy_id = signed["signature"]
        print(f"Installation deploy {deploy_id}", flush=True)
        client.submit(signed)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        receipt = client.receipt(deploy_id)
        if receipt["state"] == "committed":
            uri = receipt["value"]
            if not isinstance(uri, str) or not uri.startswith("rho:id:"):
                raise SystemExit("Deploy did not return a registry URI")
            print(f"export DEFI_BENCHMARK_URI={uri}")
            return
        if receipt["state"] != "pending":
            raise SystemExit(receipt["message"])
        time.sleep(2)
    raise SystemExit(f"Still pending. Resume with deploy.py --resume {deploy_id}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
