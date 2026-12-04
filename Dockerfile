FROM python:3.12-slim-trixie AS omega_core
WORKDIR /src
COPY --from=hive_src /core-dependency.json ./
COPY --from=hive_src /hive/runtime ./hive/runtime
ENV OMEGACLAW_RUNTIME_CACHE=/opt/omega-cache
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && python -c 'from hive.runtime.core import initialize, specification; initialize(source=specification()["repository"])' \
    && rm -rf third_party/Omega/.git

FROM omega_core AS memory_lib
RUN git init -q /opt/petta_lib_chromadb \
    && git -C /opt/petta_lib_chromadb fetch -q --depth 1 https://github.com/patham9/petta_lib_chromadb.git 218484875d5d1bfb217a9a03d3983dc1ed9d406c \
    && git -C /opt/petta_lib_chromadb checkout -q --detach FETCH_HEAD \
    && rm -rf /opt/petta_lib_chromadb/.git

FROM node:24-trixie-slim AS ui
WORKDIR /src/hive/ui
COPY --from=hive_src /hive/ui/package*.json ./
RUN npm ci --no-audit --no-fund
COPY --from=hive_src /hive/config.json ../config.json
COPY --from=hive_src /hive/ui/index.html /hive/ui/tsconfig*.json /hive/ui/vite.config.ts ./
COPY --from=hive_src /hive/ui/src ./src
COPY --from=hive_src /hive/ui/public ./public
COPY --from=hive_src /hive/ui/scripts ./scripts
COPY --from=omega_core /src/third_party/Omega/lib_nal.metta /src/third_party/Omega/lib_pln.metta /src/third_party/Omega/
RUN npm run build

FROM python:3.12-slim-trixie AS prolog
# Hive's shared spaces require SWI-Prolog and its Janus bridge built for the same Python.
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential cmake ninja-build pkg-config curl libarchive-dev libedit-dev libgmp-dev \
      libpcre2-dev libssl-dev libutf8proc-dev libyaml-dev zlib1g-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /tmp/native
RUN curl -fsSL --retry 3 https://www.swi-prolog.org/download/devel/src/swipl-10.1.14.tar.gz -o swipl.tar.gz \
    && echo '1a078f18b03d04a2869bc225f62b7a276c8ee7b03351c59a4f30727d2c8fbfab  swipl.tar.gz' | sha256sum -c - \
    && tar -xzf swipl.tar.gz \
    && cmake -S swipl-10.1.14 -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/opt/swipl \
         -DPython_EXECUTABLE=/usr/local/bin/python3.12 -DPython_ROOT_DIR=/usr/local \
         -DSWIPL_PACKAGES_X=OFF -DSWIPL_PACKAGES_JAVA=OFF -DSWIPL_PACKAGES_ODBC=OFF \
         -DSWIPL_PACKAGES_QT=OFF -DINSTALL_DOCUMENTATION=OFF -DBUILD_TESTING=OFF \
    && cmake --build build --parallel 4 && cmake --install build
ENV PATH=/opt/swipl/bin:${PATH}
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels janus-swi==1.5.3 \
    && curl -fsSL --retry 3 https://codeload.github.com/trueagi-io/PeTTa/tar.gz/ae66fa8e41dcd5539d614706bd4e5cfb34f9608d -o petta.tar.gz \
    && echo 'de1e2474b902895f5373fc833ed45341f16e0d283ae957ccb323df42200ce397  petta.tar.gz' | sha256sum -c - \
    && mkdir /opt/petta && tar -xzf petta.tar.gz -C /opt/petta --strip-components=1

FROM python:3.12-slim-trixie
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /opt/omegahive
COPY --from=hive_src /hive/requirements.txt /hive/google-constraints.txt /hive/ci-constraints.txt ./hive/
COPY --from=chain_tools /pyproject.toml /tmp/tools/
COPY --from=chain_tools /modules/chain_observer/src/chain_observer.py /tmp/tools/modules/chain_observer/src/
COPY --from=chain_tools /host/omega_chain_deploy /tmp/tools/host/omega_chain_deploy
COPY --from=chain_tools /host/omega_shard_telemetry /tmp/tools/host/omega_shard_telemetry
COPY --from=chain_wallet /pyproject.toml /tmp/wallet/
COPY --from=chain_wallet /omega_chain_wallet/*.py /tmp/wallet/omega_chain_wallet/
COPY defi-benchmark/requirements.txt /tmp/benchmark-requirements.txt
RUN pip install --no-cache-dir -c hive/ci-constraints.txt -r hive/requirements.txt -r /tmp/benchmark-requirements.txt '/tmp/tools[deploy]' /tmp/wallet \
    && rm -rf /tmp/tools /tmp/wallet

COPY --from=hive_src /hive/*.py /hive/config.json ./hive/
COPY --from=hive_src /hive/core ./hive/core
COPY --from=hive_src /hive/bench ./hive/bench
COPY --from=hive_src /hive/runtime ./hive/runtime
COPY --from=hive_src /hive/supervisor ./hive/supervisor
COPY --from=hive_src /hive/plugins ./hive/plugins
COPY --from=hive_src /hive/templates ./hive/templates
COPY --from=hive_src /hive/flow_ir ./hive/flow_ir
COPY --from=hive_src /hive/flow_studio ./hive/flow_studio
COPY --from=hive_src /hive/spaces ./hive/spaces
COPY --from=hive_src /hive/tools ./hive/tools
COPY --from=hive_src /core-dependency.json ./
COPY --from=hive_src /src ./src
COPY --from=hive_src /modules ./modules
COPY --from=hive_src /metta ./metta
COPY --from=omega_core /src/third_party/Omega ./third_party/Omega
COPY --from=memory_lib /opt/petta_lib_chromadb /opt/petta_lib_chromadb
COPY --from=ui /src/hive/ui/dist ./hive/ui/dist
COPY --from=ui /src/hive/ui/src/theme/theme.rules.json ./hive/ui/src/theme/
COPY defi-benchmark /opt/apps/defi-benchmark
COPY --from=chain_wallet /app/*.py /app/plugin.json /opt/apps/omega-chain-wallet/
COPY --from=chain_wallet /app/ui /opt/apps/omega-chain-wallet/ui
RUN apt-get update && apt-get install -y --no-install-recommends \
      libarchive13t64 libedit2 libgmp10 libpcre2-8-0 libssl3t64 libutf8proc3 libyaml-0-2 zlib1g \
    && rm -rf /var/lib/apt/lists/*
COPY --from=prolog /opt/swipl /opt/swipl
COPY --from=prolog /opt/petta /opt/petta
COPY --from=prolog /wheels /tmp/wheels
ENV PETTA_PATH=/opt/petta PATH=/opt/swipl/bin:${PATH} \
    HIVE_CHROMADB_LIB=/opt/petta_lib_chromadb \
    OMEGACLAW_RUNTIME_CACHE=/home/hive/.cache/omega-runtime
RUN pip install --no-cache-dir --no-index /tmp/wheels/*.whl && rm -rf /tmp/wheels \
    && python -c 'import janus_swi; assert janus_swi.query_once("X is 20+22")["X"] == 42' \
    && swipl -q -g 'use_module(library(janus)), py_call(operator:add(20,22),42), halt'

ENV HIVE_PLUGIN_DIRS=/opt/apps/defi-benchmark:/opt/apps/omega-chain-wallet \
    HIVE_APP_PINS_REQUIRED=1 \
    HIVE_HOST=127.0.0.1 HIVE_PORT=8701 \
    HIVE_DATA_DIR=/var/lib/omega/hive \
    OMEGA_CHAIN_WALLET_DIR=/var/lib/omega/wallet \
    OMEGA_CHAIN_WALLET_CONFIG_DIR=/var/lib/omega-keys/wallet
RUN python -c 'from hive.core.app import create_app' \
    && python -c 'import json, os; from pathlib import Path; from hive.core.programs import Programs; apps = map(Path, os.environ["HIVE_PLUGIN_DIRS"].split(os.pathsep)); print(json.dumps({p.name: {"release": str(p), "digest": Programs.source_digest(p)} for p in apps}))' > app-pins.json \
    && useradd --create-home --uid 10001 hive \
    && install -d -o hive -g hive -m 0700 /var/lib/omega /var/lib/omega-keys
COPY --chown=hive:hive --from=omega_core /opt/omega-cache/ /home/hive/.cache/omega-runtime/
USER hive
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD python -c 'import os, urllib.request; urllib.request.urlopen("http://127.0.0.1:" + os.environ["HIVE_PORT"] + "/api/auth/methods", timeout=3).close()'
CMD ["sh", "-ec", "umask 077; omega-chain-wallet init; HIVE_APP_PINS=$(cat app-pins.json); export HIVE_APP_PINS; exec python -m hive"]
