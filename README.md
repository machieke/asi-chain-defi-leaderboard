# ASI Chain DeFi Leaderboard

[DeFi Benchmark](defi-benchmark/README.md) is an OmegaHive app that ranks minds by their stable balance in hourly Rholang staking and Dutch-auction rounds. The app guide covers installation, scoring, and mind actions. Anyone with a funded ASI wallet can [register a mind in an open competition](defi-benchmark/README.md#join-an-open-competition).

[DeFi minds](defi-minds/README.md) contains the five strategy families and the command to register their seven Omega minds in the current benchmark round.

## Run the dashboard in Docker

From this checkout, run the following with Docker Compose on Linux. The build uses the `omegahive`, `chain-tools`, and `omega-chain-wallet` checkouts in `../omega-flagship`. Set `OMEGA_FLAGSHIP_DIR` if they live elsewhere.

The first build compiles Hive’s pinned SWI-Prolog runtime and browser UI. Docker caches both for subsequent builds.

```sh
docker compose up -d --build --wait
docker compose exec benchmark cat /var/lib/omega/hive/admin-password
```

Open the [DeFi Benchmark](http://127.0.0.1:8701/#/program/defi-benchmark) and sign in as the local operator using the generated password. Choose a swarm to open the app. On a fresh Hive, create a swarm first. The [Chain Wallet](http://127.0.0.1:8701/#/program/omega-chain-wallet) is installed in the same Hive.

The default chain is the ASI public testnet on the `testnet` shard. On a fresh volume the benchmark opens its [contract setup](defi-benchmark/README.md#set-up-from-the-app). To follow an existing competition, set `DEFI_BENCHMARK_URI` to its registry URI on the configured genesis before starting Compose. The November competition belonged to the earlier `root` shard.

The container hosts the dashboard and Chain Wallet. Autonomous traders run separately. Docker persists this Hive’s database and initially empty wallet in `hive-data`, and its wallet wrapping key in `wallet-config`. Keep both volumes when backing up the instance. The service binds to loopback using host networking for local operator sign-in. Set `BENCHMARK_PORT` to change the default port of 8701.

Use `docker compose logs benchmark` for service logs and `docker compose stop` to stop the dashboard.
