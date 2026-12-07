"""One durable installation per Hive. Only confirmed operator actions submit deploys."""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import NamedTuple

from chain_observer import ChainError, ObserverClient
from omega_chain_deploy import ASI_TESTNET_GENESIS, ASI_TESTNET_VALIDATOR, Deployer, decode

CONTRACT = Path(__file__).parent / "contracts" / "benchmark.rho"
# Hive's program digest covers Python and the UI lock. Bind the deployed Rholang to that release too.
CONTRACT_SHA256 = "f759c25b9de23cedae2d10fbdf6f2be6e4d2bf4da4a04e234ce288286af9d2b6"
LEGACY_SHA256 = "75603cee1d7852fb4979a429fdc30b25fc970e78959a97fadac21777de7bfb1e"
WALLET_REGISTRATION = "wallet-v1"
PUBLIC = re.compile(r"04[0-9a-f]{128}")
MIND_ID = re.compile(r"[\w.:-]{1,120}", re.ASCII)
URI = re.compile(r"rho:id:[a-z0-9]{54}")
PHLO_LIMIT = 5_000_000
GENESIS = re.compile(r"[0-9a-f]{64}")


# Hive runs different swarms and operator previews concurrently. Keep one resolved
# transport and journal identity throughout a call, including its confirmation.
class Connection(NamedTuple):
    writer: Deployer
    genesis: str
    observed: str
    host: bool


_connection = ContextVar("benchmark_connection", default=None)


def wallet_networks(swarm):
    store = wallet(optional=True) if swarm else None
    if not hasattr(store, "networks"):
        return {}, None
    return store.networks(), store.assignments(swarm).network or "host"


def observer():
    scoped = _connection.get()
    return scoped.writer.observer if scoped else ObserverClient.from_env()


def deployer():
    scoped = _connection.get()
    return scoped.writer if scoped else Deployer()


def connection_fields(node):
    return node.network, node.shard, node.observer.observer, node.base


@contextmanager
def on_network(profile):
    if profile is None:
        yield
        return
    node = Deployer(wallet_profile=profile)
    # Use legacy host journals/URI overrides only for the original connection.
    # Comparing to the environment directly also lets a valid profile repair a broken host config.
    def host_url(key, default):
        return os.getenv(key, default).rstrip("/").removesuffix("/api")
    host = (os.getenv("CHAIN_NETWORK_ID", "testnet"), os.getenv("CHAIN_SHARD_ID", "root"),
            host_url("CHAIN_OBSERVER_URL", "http://127.0.0.1:40453"),
            host_url("CHAIN_DEPLOY_URL", "http://127.0.0.1:40413"))
    original = connection_fields(node) == host
    pin = host_genesis() if original else ""
    node.observer.status()
    observed = genesis_header(node.http, node.observer.observer, node.shard)
    if pin and pin != observed:
        raise ValueError("The observer genesis differs from the configured benchmark genesis.")
    if node.base == ASI_TESTNET_VALIDATOR and node.public_genesis_hash != observed:
        raise ValueError("The public observer genesis differs from the verified wallet network.")
    # Unpinned legacy host installations keep their journal path. Their wallet
    # confirmations and writer checks still bind the genesis observed in this request.
    token = _connection.set(Connection(node, pin if original else observed, observed, original))
    try:
        yield
    finally:
        _connection.reset(token)


def network_scope():
    scoped = _connection.get()
    return hashlib.sha256(json.dumps([*connection_fields(scoped.writer), scoped.observed]).encode()).hexdigest()


def pinned_genesis():
    scoped = _connection.get()
    return scoped.genesis if scoped else host_genesis()


def host_genesis():
    value = os.getenv("DEFI_BENCHMARK_GENESIS_HASH", "")
    if value and not GENESIS.fullmatch(value):
        raise ValueError("DEFI_BENCHMARK_GENESIS_HASH requires the full lowercase block-zero hash.")
    return value


def genesis_header(http, base, shard):
    # Header lookup works even when the node has pruned the genesis execution state.
    with http.open(base + "/api/blocks/0/0?view=summary", timeout=10) as response:
        blocks = json.load(response)
    block = blocks[0].get("blockInfo", {}) if isinstance(blocks, list) and len(blocks) == 1 and isinstance(blocks[0], dict) else {}
    if (not isinstance(block, dict) or block.get("blockNumber") != 0 or block.get("isFinalized") is not True
            or block.get("shardId") != shard or not GENESIS.fullmatch(str(block.get("blockHash", "")))):
        raise ValueError("The node did not return one finalized genesis block for the configured shard.")
    return block["blockHash"]


def check_genesis(*, writer=False, discover=False):
    scoped = _connection.get()
    if scoped:
        node, actual = scoped.writer, scoped.observed
    else:
        expected = pinned_genesis()
        if not expected and not discover:
            return
        reader = observer()
        reader.status()
        node = deployer()
        actual = genesis_header(node.http, reader.observer, reader.shard_id)
        if expected and not discover and expected != actual:
            raise ValueError("Observer genesis changed. Check the rebuilt shard and update DEFI_BENCHMARK_GENESIS_HASH.")
    if writer or discover:
        node.writer_status()
        # The public validator attests the genesis via writer_status()'s finalized deploy lookup.
        writer_hash = (getattr(node, "public_genesis_hash", ASI_TESTNET_GENESIS) if node.base == ASI_TESTNET_VALIDATOR
                       else genesis_header(node.http, node.base, node.shard))
        if writer_hash != actual:
            raise ValueError("The observer and deployment writer have different genesis blocks.")
    return actual


def directory():
    root = Path(os.getenv("HIVE_DATA_DIR") or Path.home() / ".omegadots/hive") / "defi-benchmark"
    genesis = pinned_genesis()
    if not genesis:
        return root
    shard = root / "shards" / genesis
    chain = identity()
    # Older pinned installations kept one journal directly under the genesis.
    # A devnet cloned from that genesis can have a different network or shard ID.
    try:
        previous = json.loads((shard / "installation.json").read_bytes())
    except FileNotFoundError:
        pass
    else:
        if not isinstance(previous, dict) or not isinstance(previous.get("chain"), dict):
            raise ValueError("Invalid benchmark installation journal.")
        if previous["chain"] == chain:
            return shard
        if previous["chain"].get("genesis") != genesis or not all(
                isinstance(previous["chain"].get(field), str) for field in ("network", "shard")):
            raise ValueError("Invalid chain identity in the benchmark installation journal.")
    suffix = hashlib.sha256(json.dumps([chain["network"], chain["shard"]]).encode()).hexdigest()
    return shard / suffix


@contextmanager
def exclusive(root=None):
    root = root or directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def identity():
    scoped = _connection.get()
    chain = {"network": scoped.writer.network if scoped else os.getenv("CHAIN_NETWORK_ID", "testnet"),
             "shard": scoped.writer.shard if scoped else os.getenv("CHAIN_SHARD_ID", "root")}
    if genesis := pinned_genesis():
        chain["genesis"] = genesis
    return chain


def read(root=None):
    try:
        state = json.loads(((root or directory()) / "installation.json").read_bytes())
    except FileNotFoundError:
        return {}
    if (not isinstance(state, dict) or state.get("chain") != identity() or
            state.get("phase") not in ("prepared", "pending", "failed", "ready")):
        raise ValueError("The saved installation is invalid or belongs to another chain. Check the Hive data directory.")
    return state


def save(state, root=None, *, filename="installation.json"):
    root = root or directory()
    with tempfile.NamedTemporaryFile(dir=root, prefix=".installation-", delete=False) as f:
        try:
            f.write(json.dumps(state, separators=(",", ":")).encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, root / filename)
            fd = os.open(root, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            Path(f.name).unlink(missing_ok=True)


def configured_uri(state):
    scoped = _connection.get()
    override = os.getenv("DEFI_BENCHMARK_URI", "") if not scoped or scoped.host else ""
    if override and state and override != state.get("uri"):
        raise ValueError("The host URI conflicts with this Hive's saved installation.")
    uri = override or state.get("uri", "")
    if uri and not URI.fullmatch(uri):
        raise ValueError("The benchmark registry URI is invalid.")
    return uri


def wallet(*, optional=False):
    try:
        from omega_chain_wallet import Wallet
    except ModuleNotFoundError as exc:
        if exc.name != "omega_chain_wallet":
            raise
        if optional:
            return None
        raise ValueError("Install omega-chain-wallet in the Hive host environment to manage signing keys.") from None
    return Wallet.from_env()


def signer_entries(swarm=None):
    file = os.getenv("CHAIN_DEPLOY_KEY_FILE")
    public = os.getenv("CHAIN_DEPLOY_PUBLIC_KEY")
    if file and public:
        raise ValueError("The Hive host has two default signers configured. Select one in its environment.")
    host_wallet = wallet(optional=bool(file))
    if swarm and hasattr(host_wallet, "assignments"):
        # Operator actions use the swarm's signer. Only offer a choice the wallet can confirm.
        public = host_wallet.assignments(swarm).selected() or public
    if file and not public:
        return {"host": ""}
    # Wallets from before signer naming still have valid public keys.
    entries = dict(host_wallet.entries()) if hasattr(host_wallet, "entries") else dict.fromkeys(host_wallet.public_keys(), "")
    if public:
        key = public.lower()
        return {key: entries.get(key, "")}
    return entries


def wallet_address(public):
    from Crypto.Hash import keccak

    if not PUBLIC.fullmatch(public):
        raise ValueError("Invalid wallet public key.")
    # ASI Chain Wallet's deriveEthAddress hashes the uncompressed X and Y coordinates.
    digest = keccak.new(digest_bits=256, data=bytes.fromhex(public[2:])).digest()
    return "0x" + digest[-20:].hex()


def account(public):
    if not PUBLIC.fullmatch(public):
        raise ValueError("Invalid wallet public key.")
    # F1R3node's native balance lookup, evaluated only in a finalized read-only snapshot.
    term = f'''new out, addr(`rho:vault:address`), a, lookup(`rho:registry:lookup`), s, v, b in {{
      addr!("fromPublicKey", "{public}".hexToBytes(), *a) | lookup!(`rho:vault:system`, *s) |
      for (@address <- a; @(_, system) <- s) {{
        @system!("findOrCreate", address, *v) | for (@(true, vault) <- v) {{
          @vault!("balance", *b) | for (@balance <- b) {{ out!((address, balance)) }}
        }}
      }}
    }}'''
    expr = observer().query(term)["expr"]
    if len(expr) == 1:
        result = decode(expr[0])
        if (isinstance(result, list) and len(result) == 2 and isinstance(result[0], str)
                and re.fullmatch(r"1111[1-9A-HJ-NP-Za-km-z]+", result[0]) and type(result[1]) is int):
            return {"address": result[0], "balance": str(result[1])}
    raise ValueError("The finalized observer could not read this signer's native balance.")


def reconcile(root=None):
    state = read(root)
    if configured_uri(state) or state.get("phase") not in ("pending", "prepared"):
        return state
    check_genesis(writer=True)
    writer = deployer()
    writer.writer_status()
    receipt = writer.receipt(state["id"])
    phase = receipt["state"]
    if phase == "pending":
        return state
    if phase == "committed" and isinstance(receipt.get("value"), str) and URI.fullmatch(receipt["value"]):
        update = {"phase": "ready", "uri": receipt["value"]}
    elif phase == "refused":
        update = {"phase": "failed", "message": receipt.get("message", "The deploy was refused.")}
    else:
        # A finalized but unreadable result might already have created a contract.
        raise ValueError(f"Verify installation receipt {state['id']}. The node did not return a registry URI.")
    with exclusive(root):
        latest = read(root)
        if latest.get("id") == state["id"] and latest["phase"] in ("pending", "prepared"):
            latest.update(update)
            latest.pop("signed", None)
            save(latest, root)
        return latest


def operator(identity, *, viewing=False):
    kind = "operator" if viewing else "person"
    return (isinstance(identity, dict) and identity.get("kind") == kind and
            identity.get("local_operator") is True and identity.get("route") == "operator")


def panel(ctx, state, requested=None):
    phase = state.get("phase", "new")
    info = {**identity(), "phase": phase, "operator": operator(getattr(ctx, "viewer", None), viewing=True),
            "id": state.get("id"), "message": state.get("message", "")}
    if not info["operator"] or phase in ("pending", "prepared"):
        return info
    check_genesis(writer=True)
    entries = signer_entries(getattr(ctx, "swarm_id", None))
    selected = requested if requested in entries else next(iter(entries), "")
    info.update(keys=list(entries), selected=selected, signers={
        key: {"name": name, "address": wallet_address(key)} for key, name in entries.items() if key != "host"})
    if selected:
        if selected != "host":
            info.update(account(selected))
        info["max_fee"] = str(PHLO_LIMIT * int(deployer().writer_status()["minPhloPrice"]))
    return info


def create_signer():
    with exclusive():
        state = read()
        if configured_uri(state) or state.get("phase") in ("prepared", "pending"):
            raise ValueError("This Hive already has a benchmark installation.")
        if not signer_entries():
            host_wallet = wallet()
            host_wallet.initialize()
            host_wallet.generate()
    return {"status": "done", "message": "The host signing wallet is ready."}


def prepare_contract_deploy(ctx, writer, term, *, fallback, required, operator_network=None):
    """Keep the confirmed signer and contract network bound to the same deploy."""
    if ctx is not None:
        try:
            import omega_chain_wallet.deploy as wallet_deploy
        except ModuleNotFoundError as exc:
            if exc.name not in ("omega_chain_wallet", "omega_chain_wallet.deploy"):
                raise
        else:
            if operator_network is not None and hasattr(wallet_deploy, "prepare_operator_deploy"):
                return wallet_deploy.prepare_operator_deploy(ctx, writer, term, network=operator_network,
                                                             fallback=fallback, required=required, owner_only=True)
            return wallet_deploy.prepare_deploy(ctx, writer, term, fallback=fallback, required=required, owner_only=True)
    # The host CLI has no Hive actor. Older hosts also support a standalone signer file.
    if fallback and required and fallback.lower() != required.lower():
        raise ValueError("A dedicated seat requires its Hive wallet assignment.")
    signed = writer.prepare(term, wallet_public_key=fallback) if fallback else writer.prepare(term)
    if required and signed["deployer"].lower() != required.lower():
        raise ValueError("The host signer differs from the signer required by this contract.")
    return signed


def deployment_amount_type():
    # Some Rholang compilers support BigInt arithmetic but parse BigInt in a
    # pattern as a variable binding. Test the matcher in a finalized snapshot.
    result = observer().query('new out in { out!((1n matches BigInt, "" matches BigInt)) }')
    expr = result["expr"]
    if len(expr) == 1:
        matched = decode(expr[0])
        if isinstance(matched, list) and len(matched) == 2 and matched[0] is True and type(matched[1]) is bool:
            return "Int" if matched[1] else "BigInt"
    raise ValueError("The observer could not verify the benchmark's numeric argument types.")


def contract_source(delegates=None, *, amount_type="BigInt"):
    legacy = delegates is not None
    source = (CONTRACT.with_name("benchmark-v0.7.rho") if legacy else CONTRACT).read_bytes()
    if hashlib.sha256(source).hexdigest() != (LEGACY_SHA256 if legacy else CONTRACT_SHA256):
        raise ValueError("The bundled Rholang contract differs from the reviewed release.")
    if not legacy:
        term = source.decode()
        if amount_type == "Int":
            # Only the public argument patterns and their advertised type vary.
            # The contract converts validated inputs before doing BigInt arithmetic.
            return term.replace(r"/\ BigInt", r"/\ Int").replace('"amountType": "BigInt"', '"amountType": "Int"')
        if amount_type != "BigInt":
            raise ValueError("Unsupported benchmark amount type.")
        return term
    if not isinstance(delegates, dict) or any(
        not MIND_ID.fullmatch(mind) or not PUBLIC.fullmatch(key) for mind, key in delegates.items()
    ):
        raise ValueError("Invalid mind ID or public key in the contract assignments.")
    if len(set(delegates.values())) != len(delegates):
        raise ValueError("Each dedicated seat requires its own wallet.")
    marker = "/* wallet delegates */ {}"
    term = source.decode()
    if term.count(marker) != 1:
        raise ValueError("Missing wallet assignment table in the bundled contract.")
    return term.replace(marker, "/* wallet delegates */ " + json.dumps(delegates, sort_keys=True))


def install(params, *, ctx=None, replay=False, root=None, delegates=None, expected_owner=None, operator_network=None):
    with exclusive(root):
        check_genesis(writer=True)
        state = read(root)
        if configured_uri(state):
            return {"status": "done", "message": "This benchmark is already configured."}
        phase = state.get("phase")
        writer = deployer()
        if phase in ("pending", "prepared"):
            if not replay or phase != "prepared":
                return {"status": "started", "message": "Already submitted or awaiting recovery. Check progress.",
                        "receipt": {"id": state["id"], "state": "pending" if phase == "pending" else "unknown"}}
            # Re-send exactly the journaled transaction after a crash or lost reply.
            writer.writer_status()
            signed = state["signed"]
        else:
            if replay:
                raise ValueError("There is no signed deployment to resume.")
            selected = params.get("signer")
            if selected not in signer_entries(getattr(ctx, "swarm_id", None)):
                raise ValueError("Refresh and select an available signer for this swarm.")
            amount_type = deployment_amount_type() if delegates is None else "BigInt"
            source = contract_source(delegates, amount_type=amount_type)
            selected_key = None if selected == "host" else selected
            signed = prepare_contract_deploy(ctx, writer, source, fallback=selected_key,
                                             required=expected_owner or selected_key, operator_network=operator_network)
            public = signed["deployer"]
            funds = account(public)
            fee = signed["data"]["phloLimit"] * int(signed["data"]["phloPrice"])
            if str(fee) != params.get("max_fee"):
                raise ValueError("The maximum fee changed. Refresh before confirming deployment.")
            if int(funds["balance"]) < fee:
                raise ValueError(f"Fund {funds['address']} with at least {fee} native base units in total, then refresh.")
            state = {"phase": "prepared", "chain": identity(), "id": signed["signature"], "signed": signed,
                     "signer": public, "wallet": selected != "host", "source": hashlib.sha256(source.encode()).hexdigest(),
                     "delegates": delegates or {}}
            if delegates is None:
                state["registration"] = WALLET_REGISTRATION
                state["amountType"] = amount_type
            save(state, root)
        try:
            writer.submit(signed)
        except (ChainError, OSError) as exc:
            if not replay and isinstance(exc, ChainError) and exc.http_status in (400, 403, 422):
                state.update(phase="failed", message=str(exc))
                state.pop("signed", None)
                save(state, root)
                return {"status": "refused", "message": str(exc), "receipt": {"id": state["id"], "state": "refused"}}
            # Even a refused repeat can be a duplicate of a delivered deploy. Keep its identity.
            return {"status": "started", "message": f"Check the saved deploy before retrying submission. {exc}",
                    "receipt": {"id": state["id"], "state": "unknown"}}
        state["phase"] = "pending"
        state.pop("signed", None)
        save(state, root)
        return {"status": "started", "message": "Deployment submitted. Waiting for finalization.",
                "receipt": {"id": state["id"], "state": "pending"}}
