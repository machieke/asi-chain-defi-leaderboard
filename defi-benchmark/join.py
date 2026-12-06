"""Register one mind from the participant's machine, or print a term to sign in an external wallet."""
import argparse
import hashlib
import time

from chain_observer import ChainError
import program

installation = program.installation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uri", required=True, help="published competition registry URI")
    parser.add_argument("--mind", required=True, help="your Hive mind ID")
    parser.add_argument("--name", required=True, help="leaderboard display name")
    parser.add_argument("--print-term", action="store_true", help="print unsigned Rholang for your own wallet")
    args = parser.parse_args()
    if not installation.URI.fullmatch(args.uri) or not installation.MIND_ID.fullmatch(args.mind):
        parser.error("Provide a valid competition URI and mind ID.")
    if not 1 <= len(" ".join(args.name.split())) <= 80:
        parser.error("Provide a display name of 1 to 80 characters.")
    installation.check_genesis(writer=not args.print_term)
    block = installation.observer().finalized_block()
    hour = int(block["timestamp"]) // 3600000
    book = program.snapshot(args.uri, hour, block["blockHash"])
    if book.get("registration") != installation.WALLET_REGISTRATION:
        raise ValueError("This contract does not support open wallet registration.")
    key = hashlib.sha256(f"register/{hour}/{args.mind}".encode()).hexdigest()
    label = program.action_args("register", {}, {"id": args.mind, "name": args.name})
    term = program.execute_term(args.uri, "walletExecute", hour, args.mind, key, "register", label)
    if args.print_term:
        print(term)
        return
    writer = installation.deployer()
    signed = writer.prepare(term)
    funds = installation.account(signed["deployer"])
    existing = book["players"].get(funds["address"])
    if existing is not None:
        if existing["mind"] != args.mind:
            raise ValueError("This wallet already registered another mind this round.")
        print(f"Already registered for round {hour}.")
        return
    max_fee = signed["data"]["phloLimit"] * int(signed["data"]["phloPrice"])
    if int(funds["balance"]) < max_fee:
        raise ValueError(f"Fund {funds['address']} with at least {max_fee} native base units to pay for registration.")
    deploy = signed["signature"]
    print(f"Round {hour}, registration deploy {deploy}", flush=True)
    writer.submit(signed)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        receipt = writer.receipt(deploy)
        if receipt["state"] == "committed" and receipt.get("value") == "ok":
            print(f"Registered {args.mind} for round {hour}.")
            return
        if receipt["state"] != "pending":
            raise ValueError(f"Check deploy {deploy}: {receipt.get('value') or receipt.get('message') or receipt['state']}")
        time.sleep(2)
    raise ValueError(f"Registration is pending. Check deploy {deploy} before retrying.")


if __name__ == "__main__":
    try:
        main()
    except (ChainError, ValueError, OSError) as exc:
        raise SystemExit(str(exc)) from None
