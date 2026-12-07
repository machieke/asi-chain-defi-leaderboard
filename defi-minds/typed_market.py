"""Translate a compact Ollama decision into one normal, policy-checked native Hive command."""
import json
import re
from decimal import Decimal
from uuid import uuid4

MODEL = "qwen2.5:1.5b"
ROUTE = "defi-cpu/" + MODEL
PROGRAM = "defi-benchmark"
TRANSPORT = "hive-run-response"

# Quantities and reserves from the roster's opening and execution strategies.
# The book supplies actual affordable sizes and total prices so the model needn't do decimal arithmetic.
BUY_TERMS = {
    "monopolist": (60, 85, 15, "1.000"),
    "oligarchy_member": (30, 30, 20, "1.000"),
    "high_frequency_trader": (2, 8, 20, "1.420"),
    "farmer": (None, None, 0, None),
    "sniper": (None, None, 0, None),
}


def tool(name, description, fields):
    properties = {key: {"type": kind, "description": meaning} for key, kind, meaning in fields}
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(properties),
                           "additionalProperties": False}}}


ROUND = ("round", "integer", "The round in this quote.")
QUANTITY = ("quantity", "integer", "Whole LOT units.")
TOOLS = [
    tool("quote", "Read the finalized market without placing an order.", []),
    tool("register", "Enter this round when your account is missing.", [ROUND]),
    tool("buy", "Buy an available auction lot at or below your total STBL cap.",
         [ROUND, ("auction", "integer", "Auction number."), QUANTITY,
          ("max_payment", "string", "Total STBL cap for all units, as a decimal string.")]),
    tool("sell", "List LOT you own in a Dutch auction.",
         [ROUND, QUANTITY, ("start_price", "string", "Starting STBL price per LOT."),
          ("floor_price", "string", "Lowest STBL price per LOT."),
          ("seconds", "integer", "Listing duration in seconds.")]),
]


def buy_options(role, q):
    me = q["me"]
    if not me:
        return []
    clip, target, reserve, ceiling = BUY_TERMS[role]
    held = me["lots"] + me["staked_lots"] + q["escrow_lots"]
    cash = max(Decimal(0), Decimal(me["cash"]) - reserve)
    offers = []
    for ask in [q["primary"], *q["peer_asks"]]:
        price = Decimal(ask["price"])
        if price <= 0 or ask["end"] <= q["as_of"] or (ceiling and price > Decimal(ceiling)):
            continue
        qty = min(ask["remaining"], int(cash / price))
        if target is not None:
            qty = min(qty, clip, max(0, target - held))
        if qty:
            offers.append({"auction": int(ask["id"]), "quantity": qty, "unit_price": str(price),
                           "max_payment": f"{qty * price:.3f}"})
    return sorted(offers, key=lambda a: Decimal(a["unit_price"]))


def market_request(role, q, *, pending=False, expired=False, instruction=None):
    options = buy_options(role, q)
    me = q["me"]
    guidance = {
        "monopolist": "Acquire scarce opening supply at up to 1.000 per LOT, preserve 15 STBL, then list a small portion.",
        "oligarchy_member": "Build an early 25–30 LOT position at up to 1.000 each, then offer modest outside listings at your coalition's agreed price.",
        "high_frequency_trader": "Trade small clips when the consumer bid covers resale, preserve 20 STBL and limit inventory to 8 lots.",
        "farmer": "Compare the remaining LOT staking yield (2 STBL per LOT per full hour) against acquisition cost and direct STBL yield.",
        "sniper": "Buy only when the executable bid or remaining staking yield offers an edge; keep cash for a later opportunity.",
    }[role]
    system = ("You trade in an hourly DeFi market. Choose a single tool. Use numeric constants for arguments. "
              "Prices are STBL. A buy cap is the total, not the unit price.")
    if expired:
        task = f"The last finalized quote is for round {q['round']}, which has ended. Fetch a fresh quote. Call quote with no arguments."
    elif pending:
        task = "There is an outstanding transaction. Fetch a read-only quote. Call quote with no arguments."
    elif instruction:
        task = ("Carry out this market request only within the finalized quote. For a read or a request that "
                "does not ask for a write, use quote. Request: " + instruction + "\nFinalized quote: " +
                json.dumps({"round": q["round"], "registered": me is not None, "lots": me["lots"] if me else 0,
                            "buy_options": options}, separators=(",", ":")))
    elif me is None:
        task = f"Finalized round {q['round']}. You are not registered. Register now using round {q['round']}."
    else:
        snapshot = {"round": q["round"], "seconds_left": q["end"] - q["as_of"],
                    "cash": me["cash"], "lots": me["lots"], "staked_lots": me["staked_lots"],
                    "my_listings": q["my_listings"], "consumer_bid": q["demand"], "buy_options": options}
        task = (guidance + " Finalized quote: " + json.dumps(snapshot, separators=(",", ":")) +
                ". For a suitable purchase, copy the round, auction, quantity and max_payment into buy. "
                "To list owned LOT, call sell with round, quantity, start_price, floor_price and seconds. "
                "If neither trade fits, call quote with no arguments.")
    return {"model": MODEL, "messages": [{"role": "system", "content": system},
            {"role": "user", "content": task}], "tools": TOOLS, "tool_choice": "auto",
            "temperature": 0, "max_tokens": 160, "stream": False}


def action_from(reply, role, q, *, recheck=False):
    """Treat model output as untrusted. Only construct a command from a complete, validated call."""
    choice = reply["choices"][0]
    calls = choice["message"].get("tool_calls") or []
    if len(calls) != 1 or choice["finish_reason"] not in ("stop", "tool_calls"):
        raise ValueError("expected one complete tool call")
    fn = calls[0]["function"]
    name = fn["name"]
    params = json.loads(fn["arguments"])
    if not isinstance(params, dict):
        raise ValueError("expected object arguments")
    if name == "quote":
        return name, {}  # parameterless read; discard hallucinated arguments
    schema = next((t["function"]["parameters"] for t in TOOLS if t["function"]["name"] == name), None)
    if not schema or set(params) != set(schema["required"]):
        raise ValueError("unknown tool or unexpected arguments")
    for field, info in schema["properties"].items():
        value = params[field]
        if info["type"] == "integer":
            if type(value) is not int:
                raise ValueError("expected whole number")
        elif not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,3})?", value) or Decimal(value) <= 0:
            raise ValueError("expected a positive STBL amount")
    if params["round"] != q["round"] or (name == "register") != (q["me"] is None):
        raise ValueError("round or registration changed")
    if name == "buy":
        offer = next((o for o in buy_options(role, q) if o["auction"] == params["auction"]), None)
        if not offer or not 1 <= params["quantity"] <= offer["quantity"]:
            raise ValueError("buy exceeds the quoted size")
        total = Decimal(offer["unit_price"]) * params["quantity"]
        cap = Decimal(params["max_payment"])
        if total > cap or (not recheck and total != cap):
            raise ValueError("incorrect total payment cap")
        params["max_payment"] = f"{total:.3f}"
    if name == "sell":
        if (not 1 <= params["quantity"] <= q["me"]["lots"] or
                not 1 <= params["seconds"] <= min(3600, q["end"] - q["as_of"]) or
                Decimal(params["floor_price"]) > Decimal(params["start_price"])):
            raise ValueError("invalid inventory, price range or duration")
    return name, {**params, "genesis": q["genesis"]} if q.get("genesis") else params


def native_reply(command, usage=None):
    text = command or "wait Next DeFi market review"
    if command:
        text += "\nwait Next DeFi market review"
    call = {"id": "call_" + uuid4().hex, "type": "function", "function": {
        "name": TRANSPORT, "arguments": json.dumps({"text": text})}}
    return {"object": "chat.completion", "id": "chatcmpl-" + uuid4().hex, "model": MODEL,
            "choices": [{"index": 0, "finish_reason": "tool_calls", "message": {
                "role": "assistant", "content": None, "tool_calls": [call]}}],
            "usage": usage or {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


def command_for(name, params):
    return "app-act " + json.dumps({"program": PROGRAM, "action": name, "params": params}, separators=(",", ":"))
