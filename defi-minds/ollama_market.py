"""Loopback model provider for explicitly assigned native DeFi minds. All writes return to Hive as skill calls."""
import argparse
import hmac
import json
import logging
import os
import re
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sqlite3
import sys
import threading
import time
from functools import lru_cache
from types import SimpleNamespace
from urllib.request import build_opener, ProxyHandler, Request

from register import LocalOnly
from typed_market import BUY_TERMS, MODEL, ROUTE, TRANSPORT, action_from, command_for, market_request, native_reply

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "defi-benchmark"))
import program

LOG = logging.getLogger("defi-tools")
MARKER = "[DeFi benchmark market review]"
WRITE_ACTIONS = "'register','buy','sell','stake','unstake','claim','cancel','fill-demand'"
DIRECT_TOOL = re.compile(r"^(?:(?:please|can you|could you)\s+)?(quote|register|buy|sell)\b", re.I)


def direct_request(text):
    # Native channel envelopes contain a text= field; direct gateway clients may supply the text itself.
    content = text.split("text=", 1)[-1].strip()
    match = DIRECT_TOOL.match(content)
    return (match[1].lower(), content[:800]) if match else (None, None)


def pending(db, agent_id, quote, settled):
    start = datetime.fromtimestamp(quote["round"] * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    rows = db.execute(f"SELECT action,status,result FROM program_actions WHERE principal=? AND program='defi-benchmark' "
                      f"AND created_at>=? AND action IN ({WRITE_ACTIONS}) ORDER BY rowid DESC", ("agent:" + agent_id, start))
    node = program.installation.deployer()
    for action, status, value in rows:
        if action == "register" and quote["me"]:
            continue
        if status in ("running", "pending", "approval_required"):
            return True
        result = json.loads(value or "{}")
        if result.get("status") != "started":
            continue
        deploy = (result.get("receipt") or {}).get("id")
        if not deploy:
            return True
        if deploy in settled:
            continue
        proof = node.request("deploy-finalization-status/" + deploy)
        if proof["state"] in ("Failed", "Expired", "Rejected"):
            settled.add(deploy)
            continue
        if proof["state"] != "Finalized":
            return True
        detail = node.request("deploy/" + deploy)
        if (detail.get("blockHash") != proof.get("latest_block_hash") or
                int(detail["blockNumber"]) > int(quote["block"])):
            return True
        settled.add(deploy)
    return False


class Market:
    def __init__(self, data, actors, ollama_port):
        self.data = data
        self.locks = {actor: threading.Lock() for actor in actors}
        self.settled = {}
        self.book_lock = threading.Lock()
        self.read_book = lru_cache(maxsize=8)(program.snapshot)
        self.upstream = f"http://127.0.0.1:{ollama_port}/v1/chat/completions"
        self.state = data / "defi-typed-reviews.sqlite3"
        with sqlite3.connect(self.state) as db:
            db.execute("CREATE TABLE IF NOT EXISTS decisions (mind TEXT, genesis TEXT, round INTEGER, block INTEGER,"
                       " PRIMARY KEY(mind,genesis,round,block))")

    def snapshot(self, uri, hour, block_hash):
        # A finalized hash identifies immutable state. Concurrent minds share the book, never the wallet projection.
        with self.book_lock:
            return self.read_book(uri, hour, block_hash)

    def infer(self, body):
        req = Request(self.upstream, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with build_opener(ProxyHandler({}), LocalOnly()).open(req, timeout=520) as response:
            return json.load(response)

    def complete(self, actor, body):
        if actor not in self.locks or body.get("model") != MODEL:
            raise PermissionError("unassigned mind or model")
        messages = body.get("messages") or []
        last_input = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
        native = any(t.get("function", {}).get("name") == TRANSPORT for t in (body.get("tools") or []))
        if not native or not isinstance(last_input, str):
            return self.infer(body)
        operation, instruction = direct_request(last_input)
        if "NO NEW USER INPUT" in last_input:
            previous = next((m["content"] for m in reversed(messages) if m.get("role") == "user"
                             and isinstance(m.get("content"), str) and "NO NEW USER INPUT" not in m["content"]), "")
            if not previous or MARKER in previous or direct_request(previous)[0]:
                return native_reply(None)
        if MARKER not in last_input and not operation:
            return self.infer(body)  # Ordinary conversations keep the native Hive skills.
        with self.locks[actor]:
            return self.review(actor, operation, instruction)

    def review(self, actor, operation, instruction):
        with sqlite3.connect((self.data / "hive.db").resolve().as_uri() + "?mode=ro", uri=True) as db:
            row = db.execute("SELECT persona,swarm_id,status FROM agents WHERE id=? AND deleted=0", (actor,)).fetchone()
            if not row or row[2] != "awake":
                return native_reply(None)
            marker = row[0].splitlines()[0].split(" / ")
            if len(marker) != 3 or marker[0] != "DeFi benchmark roster" or marker[1] not in BUY_TERMS:
                raise PermissionError("not a benchmark participant")
            role, swarm = marker[1], row[1]
            ctx = SimpleNamespace(swarm_id=swarm, actor={"kind": "mind", "id": actor, "swarm_id": swarm, "route": "agent"})
            profiles, selected = program.installation.wallet_networks(swarm)
            if selected and selected not in profiles:
                raise ValueError("unavailable wallet network")
            with program.installation.on_network(profiles.get(selected)):
                q = program.standings(trader=actor, ctx=ctx, read_snapshot=self.snapshot)
                scope = (swarm, q.get("genesis"), q["round"], q.get("seat_id"))
                if self.settled.get(actor, (None,))[0] != scope:
                    self.settled[actor] = (scope, set())
                outstanding = pending(db, actor, q, self.settled[actor][1])
                # The high-frequency trader may have delegated this round to the existing maker executor.
                if role == "high_frequency_trader":
                    from maker import active_order
                    db.row_factory = sqlite3.Row
                    order = active_order(db, "agent:" + actor, "maker-order", q["round"], q.get("genesis"))
                    if order and json.loads(order["result"])["detail"]["limit"]:
                        outstanding = True
        expired = time.time() >= q["end"]
        request = market_request(role, q, pending=outstanding, expired=expired, instruction=instruction)
        usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        for attempt in range(2):
            reply = self.infer(request)
            for k in usage:
                usage[k] += int((reply.get("usage") or {}).get(k) or 0)
            try:
                name, params = action_from(reply, role, q)
                if operation and name not in ("quote", operation):
                    raise ValueError("tool does not match the requested action")
                if outstanding and name != "quote":
                    raise ValueError("a transaction is pending; only quote is available")
                if expired and name != "quote":
                    raise ValueError("the last finalized round has ended; only quote is available")
                break
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                LOG.info("mind=%s invalid tool reply (%s)", actor, type(exc).__name__)
                if attempt:
                    return native_reply(None, usage)
                request["messages"].append({"role": "user", "content": "The last call was invalid. " + str(exc)[:100] +
                                            ". Use one listed tool with exact numeric arguments from the snapshot."})
        if name != "quote":
            # Multiple native retries may see the same finalized book. Emit at most one write for that mind and snapshot.
            if int(time.time()) // 3600 != q["round"]:
                return native_reply(None, usage)
            # A maker or registration can submit while Ollama is thinking. Check the actor, assignment and journal
            # again before handing a write to the native runtime. The app binds it to the quoted round and genesis.
            with sqlite3.connect((self.data / "hive.db").resolve().as_uri() + "?mode=ro", uri=True) as db:
                active = db.execute("SELECT 1 FROM agents WHERE id=? AND swarm_id=? AND model=? AND "
                                    "status='awake' AND deleted=0", (actor, swarm, ROUTE)).fetchone()
                profiles, current = program.installation.wallet_networks(swarm)
                if not active or selected != current or (current and current not in profiles):
                    return native_reply(None, usage)
                with program.installation.on_network(profiles.get(current)):
                    fresh = program.standings(trader=actor, ctx=ctx, read_snapshot=self.snapshot)
                    if (fresh.get("genesis") != q.get("genesis") or fresh.get("seat_id") != q.get("seat_id") or
                            fresh["round"] != q["round"] or pending(db, actor, fresh, self.settled[actor][1])):
                        return native_reply(None, usage)
                    try:
                        name, params = action_from(reply, role, fresh, recheck=True)
                    except ValueError:
                        return native_reply(None, usage)
            with sqlite3.connect(self.state) as state:
                inserted = state.execute("INSERT OR IGNORE INTO decisions VALUES (?,?,?,?)",
                                         (actor, q.get("genesis", ""), q["round"], fresh["block"])).rowcount
                if not inserted:
                    return native_reply(None, usage)
        LOG.info("mind=%s round=%s block=%s model=%s tool=%s tokens=%s/%s",
                 actor, q["round"], q["block"], MODEL, name, usage["prompt_tokens"], usage["completion_tokens"])
        return native_reply(command_for(name, params), usage)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        if not hmac.compare_digest(self.headers.get("Authorization", ""), self.server.auth):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4 * 1024 * 1024:
                return self.send_error(413)
            actor = self.headers.get("X-Hive-Agent-ID", "")
            payload = self.server.market.complete(actor, json.loads(self.rfile.read(length)))
            data = json.dumps(payload).encode()
        except PermissionError:
            return self.send_error(403)
        except Exception as exc:
            LOG.warning("local review failed: %s", type(exc).__name__, exc_info=True)
            return self.send_error(502, "DeFi model review unavailable")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("HIVE_DATA_DIR"), required="HIVE_DATA_DIR" not in os.environ)
    parser.add_argument("--port", type=int, default=11436)
    parser.add_argument("--ollama-port", type=int, default=11434)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    token = os.environ["DEFI_MODEL_ADAPTER_KEY"]
    if not token:
        parser.error("DEFI_MODEL_ADAPTER_KEY is empty")
    market = Market(args.data_dir, os.environ["DEFI_TOOL_MINDS"].split(","), args.ollama_port)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.market = market
        server.auth = "Bearer " + token
        server.serve_forever()


if __name__ == "__main__":
    main()
