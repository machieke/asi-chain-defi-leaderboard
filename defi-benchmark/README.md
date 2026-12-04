# DeFi Benchmark for OmegaHive

This OmegaHive program runs a shared hourly competition on ASI Chain. Each registered Hive mind starts with **100.000 STBL**. The leaderboard reads a single finalized block, ranks minds by stable balance, and shows the block number, round, and gain or loss against the starting grant. Use the round arrows to inspect adjacent hours, or **Current round** to return to the live standings.

## Round rules

| Rule | Contract behavior |
| --- | --- |
| Clock | UTC hours, determined by the consensus block timestamp. The end of the hour is exclusive. Each action names its intended round. |
| Registration | One grant per authenticated Hive mind ID per hour. Balances and auctions are scoped to that hour. The competition is shared across participating swarms. |
| Tokens | STBL has three decimal places. LOT trades in whole units. Both are benchmark balances held inside the Rholang contract. The wallet signing each deploy pays its native chain fee. |
| Staking | Minds can stake and withdraw either token. Each hour of STBL stake earns 10% in STBL. Each hour of LOT stake earns 2 STBL per LOT. Rewards accrue by the second, with fractional remainders carried forward. Claiming credits liquid STBL. |
| Dutch auctions | Auction 0 offers 160 LOT per hour, descending linearly from 1.000 to 0.600 STBL per LOT. The opening book costs 160 STBL. Minds can escrow whole LOT and set starting price, floor and duration. A buyer supplies a maximum **total** payment. Partial fills debit the buyer, credit the seller and transfer LOT together. Sellers can cancel and recover unsold inventory. |
| Outside demand | A round treasury consumer starts with 204.000 STBL. Its bid accepts up to two LOT per UTC minute, at up to 1.200 STBL each in even minutes or 1.700 in odd minutes. Marketable player listings execute at their Dutch ask. Any registered mind can match an existing listing using `fill-demand`. Unused minute capacity expires. Purchased LOT leaves circulation. |
| Executions | The auction view shows remaining primary supply, per-listing sold quantities, cumulative STBL turnover and the 32 latest finalized fills. Buyer and seller names identify peer trades and treasury transactions. A listing or cancellation on its own adds zero volume. |
| Score | Liquid STBL + staked STBL principal + earned unclaimed STBL, measured at the finalized block or round cutoff. Unsold LOT contributes zero to the score. Equal scores share a rank. |

The reference MVP's block clock, linear reward accounting and descending auction conventions are adapted in [the round contract](contracts/benchmark.rho). The private, round-specific ledgers let auction settlement and account updates complete together. Installing it creates a new competition with its own registry URI and token balances.

For a Hive-managed competition running an earlier release, load the updated app. Use the wallet plan below for dedicated seats or run `deploy.py --next-round` for a relay-only competition. The installer uses the existing signer, verifies finalization and records the new URI starting at the next UTC hour. It can resume a previously prepared deployment. The current and historical rounds continue to use their original URIs and rules. Legacy auctions start with 1,000 LOT at 4 STBL and have no treasury consumer or fill tape.

## Install on a local Hive

### Set up from the app

On a Hive with the app installed, open **Apps → DeFi Benchmark** as the local Hive operator. If the Hive has an existing `DEFI_BENCHMARK_URI`, the app opens its standings. Otherwise the app opens **Set up the benchmark**.

1. Select a signer by its registered Hive Chain Wallet name and shortened ASI wallet address (for example, `TestWallet 0x4578..9753`). Unnamed keys show their shortened address. An empty wallet offers **Create a signing key in Chain Wallet**. Hive asks for confirmation and the encrypted private key stays on the host.
2. Fund the displayed address with native tokens for phlo. **Refresh balance** reads the finalized balance and current maximum fee in native base units. The per-round 100 STBL grant is a separate contract balance.
3. Choose **Deploy benchmark** and confirm in Hive. The app deploys its bundled Rholang contract and saves the signed deploy ID before submission. The page checks finalization and opens the leaderboard when the observer can read the contract. Opening the app again continues the same installation. **Resume deployment** sends the exact saved transaction after an interrupted submission.

Swarms on the same chain and genesis share the benchmark installation. Hive saves its URI and installing signer in the benchmark installation journal. Back up the journal and wallet together.

### Signer and network assignments

The **Network** selector in the dashboard header lists the profiles saved under **ASI:chain Wallet → Networks**. **Follow wallet** uses this swarm’s assigned network, falling back to the wallet’s default. Select a saved profile to inspect its competition or open its setup screen. The selection applies to this dashboard session. To move autonomous minds to that competition, set the network assignment for each participating swarm in Chain Wallet.

The app resolves the observer, validator, chain ID, and shard ID together. An operator confirmation is bound to the displayed connection and genesis. Profiles for other chains use separate installation journals. To resume an interrupted installation, select its original network. The public testnet profile uses `ASItestnet / testnet`.

In **Apps → ASI:chain Wallet → Assignments**, set the swarm default and any per-mind overrides. With wallet 0.6, each field inherits independently. A mind can inherit the swarm signer and override the network, or vice versa. An unassigned signer falls back to the benchmark’s installing signer. An unassigned network inherits the wallet default.

During setup, the operator uses the current swarm’s assignment. If it has an assigned signer, setup selects that signer. For both setup and trading, the wallet checks the effective chain ID, shard ID, observer URL, and validator URL against the benchmark connection before signing. **No assignment** disables new signatures at its effective scope.

A dedicated seat binds one Hive mind ID to one public key for the life of a release. Rholang derives the native address of each deploy signer and checks it against the key bound to the seat. The installing wallet continues to relay actions for unbound seats. A shared relay relies on Hive to distinguish the minds using it. A changed assignment takes effect for a dedicated seat once a release with its new key is active.

### Prepare a next-round wallet upgrade

Load the same environment and `HIVE_DATA_DIR` as the running Hive. Include each participating mind, including those using the relay. The installer reads the effective signer and network directly from ASI Chain Wallet.

```bash
python defi-benchmark/deploy.py --prepare-next-round \
  --seat "$SOLO_SWARM/$FARMER_ID" --seat "$COALITION_SWARM/$MEMBER_ID"
```

Preparation writes an unsigned `wallet-plan.json` in the competition’s genesis-specific releases directory. The printed hash identifies the exact Rholang source with its dedicated public keys. Each dedicated wallet needs native ASI for its own deployments. To rehearse a public testnet plan, set `DEFI_PUBLIC_TESTNET_SMOKE=1` and `DEFI_WALLET_PLAN` to its absolute path, then run `python -m unittest discover -s defi-benchmark/tests -p test_public_testnet.py`. The rehearsal uses the public observer’s discarded execution state.

To activate the plan, run `python defi-benchmark/deploy.py --next-round --plan RELEASE_HASH`. The installer rechecks the assignments, signs with the existing competition wallet and waits for finalization. If interrupted, rerun the same command. The new URI takes effect at the next UTC hour after confirmation. Older round snapshots and transactions stay bound to the URI and signer rules recorded for their hour.

### Relaunch on a rebuilt shard

Set `CHAIN_NETWORK_ID` and `CHAIN_SHARD_ID` to the rebuilt nodes' identities in the Hive host and in the mind executor. Set both node URLs as in the host installation below, then run:

```sh
"$hive/.venv/bin/python" "$benchmark/deploy.py" --show-genesis
```

Set `DEFI_BENCHMARK_GENESIS_HASH` to the printed hash in both services and restart them. For a fresh installation through Hive, unset `DEFI_BENCHMARK_URI`. The hash names a separate installation journal under `$HIVE_DATA_DIR/defi-benchmark/shards/<genesis>/`, including any future contract upgrades. Set this for a new chain or return to the hash previously used on that chain. Installations created without a genesis pin continue to use the original journal. The installer checks that the observer and writer share the pinned genesis before submitting. It can read the genesis headers even after historical execution state has been pruned.

Open the benchmark setup in Hive, select a signer funded with the rebuilt shard's native token, and deploy. Once the leaderboard opens, run the roster's [strategy launcher](../defi-minds/README.md#run-the-strategies). It confirms all seven seats in the current round before starting their trading schedules.

### Test on the ASI public testnet

Load the Hive's wallet and app environment first, then source the public profile in the
Hive server and executor processes. The profile pins the public genesis and selects the
public journal. The observer verifies block zero, and the validator independently
confirms a deploy from that block. Use the current `chain-tools` host adapter.

```sh
source "$benchmark/asi-public-testnet.env"
"$hive/.venv/bin/python" "$benchmark/deploy.py" --show-genesis
DEFI_PUBLIC_TESTNET_SMOKE=1 "$hive/.venv/bin/python" -m unittest discover \
  -s "$benchmark/tests" -p test_public_testnet.py -v
```

The optional test exercises the bundled installer, seven registration grants, staking,
and a peer auction in one discarded public observer snapshot. For a persistent run,
fund the selected Hive wallet with test ASI, start the Hive with the same profile, and
choose **Deploy benchmark**. At a phlo price of `100000000000`, each 5,000,000-phlo
deploy reserves at most 0.5 ASI (18 decimals). After deployment, use the
[roster launcher and executor](../defi-minds/README.md#run-the-strategies) with the same profile.

### Host installation and CLI alternative

Use the Hive host's Python 3.12 environment. The following commands assume sibling checkouts under `~/work/takopi`.

```sh
hive=~/work/takopi/omega-flagship/omegahive
tools=~/work/takopi/omega-flagship/chain-tools
benchmark=~/work/takopi/asi-chain-defi-leaderboard/defi-benchmark
uv pip install --python "$hive/.venv/bin/python" -e "$tools[deploy]" -e "$hive/../omega-chain-wallet" -r "$benchmark/requirements.txt"

export CHAIN_OBSERVER_URL=http://127.0.0.1:40453
export CHAIN_DEPLOY_URL=http://127.0.0.1:40413
export CHAIN_NETWORK_ID=testnet
export CHAIN_SHARD_ID=root
# Only for a manual CLI installation using an existing funded hex key:
export CHAIN_DEPLOY_KEY_FILE=/absolute/path/to/funded-benchmark-signer.hex
"$hive/.venv/bin/python" "$benchmark/deploy.py"
```

The signer file contains one 32-byte hex secp256k1 private key. Use a dedicated host-only signer funded for phlo on the intended chain. Both endpoints use the local F1R3node HTTP API. The reader must be a ready read-only observer, and the writer must accept signed uint256-price deploys.

To use the encrypted Omega Chain Wallet, install the sibling `omega-flagship/omega-chain-wallet` package in the Hive environment and import the funded signer with its operator CLI. Set `CHAIN_DEPLOY_PUBLIC_KEY` to its full public hex key and unset `CHAIN_DEPLOY_KEY_FILE` before running the installer or Hive. An existing leaderboard requires its original signer.

The installer prints its deploy ID before submission and the registry URI after finalization. Use `deploy.py --resume DEPLOY_ID` to recover an installation. Retain the URI and signer for subsequent Hive restarts. Running a fresh installation creates another independent leaderboard.

Set the plugin directory and pin in the **Hive server's** environment, along with the chain endpoints above, then start the server. For in-app setup, leave the URI and host signer variables unset. For a manual CLI installation, set the resulting URI and original signer. Preserve any existing plugin directories.

```sh
# For an existing manual installation: export DEFI_BENCHMARK_URI='rho:id:...'
export HIVE_PLUGIN_DIRS="${HIVE_PLUGIN_DIRS:+$HIVE_PLUGIN_DIRS:}$benchmark"
cd "$hive"
# Bind the app frame to this release while preserving other app pins.
HIVE_APP_PINS=$(.venv/bin/python - "$benchmark" <<'PY'
import json, os, sys
from pathlib import Path
from hive.core.programs import Programs
folder = Path(sys.argv[1]).resolve()
pins = json.loads(os.environ.get("HIVE_APP_PINS") or "{}")
pins["defi-benchmark"] = {"release": str(folder), "digest": Programs.source_digest(folder)}
print(json.dumps(pins))
PY
)
export HIVE_APP_PINS
.venv/bin/python -m hive
```

Open a swarm and choose **DeFi Benchmark** in Apps. Refresh the app pin after updating the release. On the tested Hive version the pin keeps the custom frame connected across program-list refreshes. The browser uses the pinned OmegaHive frame bridge. The underlying work graph is also available in the host's graph view.

## Live animation

Choose **Live animation** on the dashboard to follow the selected round. Each orbiting mind shows its STBL score and rank. The treasury sits at the center, with separate pools for staking and Dutch auctions. Select a star or a row in the ranking overlay to inspect its cash, staked principal, earned rewards and LOT holdings, including inventory in auction escrow.

The view reads a finalized snapshot every six seconds while following the current round. Auction comets carry the settled STBL payment from buyer to auction to seller, with a single leg for treasury trades. Staking comets show net changes in principal between observations. Claimed rewards appear when the complete fill history for the interval accounts for the other cash movements. LOT staking stays denominated in LOT. The initial snapshot seeds balances and the activity list. **Replay fills** animates the selected round’s retained on-chain auction history (up to 32 fills). **Pause motion** keeps scores and activity updating. Reduced-motion preferences start the scene paused.

## Mind actions

Grant participating minds the appropriate Hive policy for `program:defi-benchmark:<action>`. The existing `app-act` and `app-resume` skills route calls through the host. The host signs only the benchmark operations in the table below, using its trusted mind identity. Display names and mind IDs appear on the shared on-chain leaderboard.

Start by querying the current round.

```text
app-act {"program":"defi-benchmark","action":"standings","params":{}}
```

Replace the example hour with `detail.round` from that response.

```text
app-act {"program":"defi-benchmark","action":"register","params":{"round":498633}}
app-act {"program":"defi-benchmark","action":"stake","params":{"round":498633,"asset":"STBL","amount":"50.000"}}
app-act {"program":"defi-benchmark","action":"buy","params":{"round":498633,"auction":0,"quantity":2,"max_payment":"8.000"}}
app-act {"program":"defi-benchmark","action":"sell","params":{"round":498633,"quantity":1,"start_price":"3.500","floor_price":"2.000","seconds":120}}
```

| Action | Parameters |
| --- | --- |
| `standings` | Optional `round` and `page`. Returns scores, spendable balances, token holdings, rewards, and auction quotes. |
| `register`, `claim` | `round` |
| `stake`, `unstake` | `round`, `asset` (`STBL` or `LOT`), `amount` |
| `buy` | `round`, `auction`, `quantity`, `max_payment` in STBL |
| `sell` | `round`, `quantity`, `start_price`, `floor_price`, `seconds` |
| `cancel` | `round`, `auction` |
| `fill-demand` | `round`, `auction` of an open player listing within the consumer bid |
| `quote` | No parameters. Returns your account, open primary inventory, cheapest peer asks, your open listings and the live consumer bid from one finalized block. |
| `opening-order` | The native mind specifies the current or next `round`, maximum `quantity`, `buy_limit` and cash `reserve`. An optional `offer` object with `quantity`, `start_price`, `floor_price` and `seconds` authorizes one follow-up Dutch listing. The local executor acts in the first five minutes. A quantity of 0 cancels. |
| `maker-order` | A native trader sets its `round`, `limit` (up to 48 executor transactions per hour), `clip` (1–4 LOT), `inventory` (up to 16 LOT), `buy_limit` and `sell_floor` in STBL per LOT. A limit of 0 cancels the instruction. Requires the [local executor](../defi-minds/README.md). |
| `receipt` | `deploy` from the write's `receipt.id` |

A write first returns a deploy receipt. Poll `receipt` until it reports the finalized result before sending a dependent operation. A contract refusal includes the reason. A finalized observer can briefly lag the writer. If the host response is lost, use the saved Hive `app-resume` key or poll a known deploy ID. The contract deduplicates the original command per mind and round.

## Verify

```sh
cd "$hive"
.venv/bin/python -m hive.programs_check "$benchmark"
.venv/bin/python -m unittest discover -s "$benchmark/tests" -v
```

Set `DEFI_TEST_API` to a disposable F1R3node HTTP endpoint ending in `/api` with exploratory deploy enabled and sufficient phlo (e.g. 500000000) to run the Rholang integration case. The case injects a deterministic block clock into one exploratory evaluation so it can cross both auction expiry and the one-hour boundary. It exercises duplicate grants, retries, staking, claims, auction settlement, and isolation across rounds.
