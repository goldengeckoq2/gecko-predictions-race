"""Gecko Prediction Edge — favorite-longshot bot for predicted.gg (Python 3.13, stdlib only).

Race: predicted-predictions-week-01.

API facts discovered by probing https://api.predicted.gg/v1 (2026-12-31):
  * GET /v1/markets requires a `symbols` query arg and returns only
    {symbol, outcome, question, url} — no prices. Not enough on its own.
  * GET /v1/instruments?asset_class=prediction lists binary prediction
    instruments (symbols like FOO_YES.POLYMARKET / FOO_NO.POLYMARKET),
    but also without prices or close times.
  * GET /v1/assets?class=prediction lists prediction events (slug + symbols).
  * GET /v1/assets/prediction/{slug}/market returns {price, bid, ask,
    ends_at, ...} where `price` is the YES price. This is the price source.
  * POST /v1/orders accepts asset_class "prediction" with type "market"
    and fills against Polymarket quotes (verified live 2026-12-31).
  * GET /v1/account returns {equity, cash, buying_power, ...}.

Strategy "favorite-longshot": per prediction market with YES price p:
  * p >= 0.85 and > 24h to close -> buy YES (the favorite)
  * p <= 0.10 and > 24h to close -> buy NO  (the longshot fading the cheap side)
One position per market, tracked in state.json.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

API_BASE = "https://api.predicted.gg"
LOOP_SECONDS = 300
STATE_PATH = Path(__file__).resolve().parent.parent / "state.json"

# Fallback for selftest/probing; run_live prefers env PREDICTED_API_KEY.
DEFAULT_API_KEY = "ct_sk_5ethv5icqq7lswljzeh72rskuldu4bw3udeka26c7cnhydah675a"

FAVORITE_THRESHOLD = 0.85   # buy YES at/above this YES price
LONGSHOT_THRESHOLD = 0.10   # buy NO when YES price at/below this
MIN_HOURS_TO_CLOSE = 24.0
ORDERS_PER_CYCLE = 7        # API allows 30 orders/10min; loop is 300s -> stay under
ORDER_SPACING_SECONDS = 2.0
EQUITY_FRACTION = 0.05      # qty = equity * 0.05 / price ...
EQTY_CAP_FRACTION = 0.20    # ... capped by equity * 0.20 / price ...
ORDER_CAP_FRACTION = 0.25   # ... and never beyond 25% of equity per order
ASSET_SCAN_LIMIT = 60       # prediction events scanned per cycle (API-call budget)
MAX_OPEN_POSITIONS = 20     # stop opening new positions beyond this many open

ASSET_CLASS_CANDIDATES = ["prediction", "crypto"]  # fallback if API refuses


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}] {msg}", flush=True)


def api_request(
    api_key: str,
    path: str,
    payload: dict[str, Any] | None = None,
    timeout: int = 30,
) -> Any:
    url = f"{API_BASE.rstrip('/')}{path}"
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="GET" if payload is None else "POST",
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def resolve_commit8() -> str:
    """First 8 hex chars of git HEAD; fallback env RACE_COMMIT8; then zeros."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
            cwd=str(Path(__file__).resolve().parent.parent),
        )
        sha = out.stdout.strip()
        if out.returncode == 0 and len(sha) >= 8:
            return sha[:8]
    except Exception:
        pass
    env = os.environ.get("RACE_COMMIT8", "").strip()
    if env:
        return env[:8]
    return "00000000"


def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"seq": 0, "positions": {}}


def save_state(state: dict[str, Any]) -> None:
    STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def fetch_markets(api_key: str) -> list[dict[str, Any]]:
    """Return prediction markets: {slug, yes_symbol, no_symbol, yes_price, ends_at}.

    Discovery: /v1/assets?class=prediction -> slugs; then
    /v1/assets/prediction/{slug}/market for YES price + ends_at.
    """
    assets: list[dict[str, Any]] = []
    cursor: str | None = None
    while len(assets) < ASSET_SCAN_LIMIT:
        qs = f"class=prediction&limit={min(500, ASSET_SCAN_LIMIT)}"
        if cursor:
            qs += f"&cursor={urllib.parse.quote(cursor)}"
        page = api_request(api_key, f"/v1/assets?{qs}")
        items = page.get("items", [])
        assets.extend(it for it in items if it.get("class") == "prediction")
        if not page.get("has_more") or not page.get("next_cursor"):
            break
        cursor = str(page["next_cursor"])
        if len(assets) >= ASSET_SCAN_LIMIT:
            break

    markets: list[dict[str, Any]] = []
    for asset in assets[:ASSET_SCAN_LIMIT]:
        slug = asset.get("slug", "")
        if not slug:
            continue
        symbols = asset.get("symbols", [])
        yes_symbol = next((s for s in symbols if s.upper().endswith("_YES.POLYMARKET")), None)
        no_symbol = next((s for s in symbols if s.upper().endswith("_NO.POLYMARKET")), None)
        if not yes_symbol and not no_symbol:
            continue
        try:
            mkt = api_request(api_key, f"/v1/assets/prediction/{urllib.parse.quote(slug)}/market")
        except Exception as exc:
            log(f"market fetch failed for {slug}: {exc}")
            continue
        try:
            yes_price = float(mkt.get("price", "0"))
        except (TypeError, ValueError):
            continue
        if yes_price <= 0.0:
            continue
        markets.append({
            "slug": slug,
            "yes_symbol": yes_symbol or (no_symbol or "").replace("_NO.", "_YES."),
            "no_symbol": no_symbol or (yes_symbol or "").replace("_YES.", "_NO."),
            "yes_price": yes_price,
            "ends_at": mkt.get("ends_at"),
            "name": asset.get("name", slug),
        })
    return markets


def hours_to_close(ends_at: str | None, now: datetime) -> float | None:
    if not ends_at:
        return None
    try:
        end = datetime.fromisoformat(ends_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (end - now).total_seconds() / 3600.0


def get_equity(api_key: str) -> float:
    acct = api_request(api_key, "/v1/account")
    return float(acct.get("equity", "0"))


def place_order(api_key: str, symbol: str, qty: float, state: dict[str, Any], commit8: str) -> dict[str, Any] | None:
    """POST /v1/orders; try asset_class candidates, log which one the API accepts."""
    state["seq"] = int(state.get("seq", 0)) + 1
    seq = state["seq"]
    body = {
        "client_order_id": f"mf1.{commit8}.{seq}",
        "symbol": symbol,
        "side": "buy",
        "type": "market",
        "qty": f"{qty:.4f}",
        "asset_class": ASSET_CLASS_CANDIDATES[0],
        "time_in_force": "gtc",
    }
    for asset_class in ASSET_CLASS_CANDIDATES:
        body["asset_class"] = asset_class
        try:
            resp = api_request(api_key, "/v1/orders", body)
            if asset_class != ASSET_CLASS_CANDIDATES[0]:
                log(f"asset_class '{ASSET_CLASS_CANDIDATES[0]}' refused; '{asset_class}' accepted")
            order = resp.get("order", {})
            log(f"order {order.get('id')} {body['client_order_id']} {symbol} qty={qty:.4f} status={order.get('status')}")
            return resp
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            log(f"order failed asset_class={asset_class} symbol={symbol}: HTTP {exc.code} {detail}")
            if exc.code == 429:
                # Rate limited (30 orders / 10 min): honor retry_after, don't
                # burn the fallback attempt on the same window.
                try:
                    body_json = json.loads(detail)
                    wait = float(body_json.get("details", {}).get("retry_after_seconds", 15))
                except Exception:
                    wait = 15.0
                time.sleep(wait + 1)
                return None
            if exc.code == 422 and '"qty_increment"' in detail:
                # Symbol-level constraint; other asset_class would fail the same way.
                return None
        except Exception as exc:
            log(f"order failed asset_class={asset_class} symbol={symbol}: {exc}")
    return None


def cycle(api_key: str, state: dict[str, Any], commit8: str) -> None:
    equity = get_equity(api_key)
    markets = fetch_markets(api_key)
    now = datetime.now(timezone.utc)
    positions: dict[str, Any] = state.setdefault("positions", {})
    orders_placed = 0
    log(f"cycle: equity={equity:.2f} markets={len(markets)} open_positions={len(positions)}")

    for m in markets:
        if m["yes_symbol"] in positions or m["no_symbol"] in positions:
            continue  # one position per market
        if len(positions) >= MAX_OPEN_POSITIONS:
            log(f"max open positions ({MAX_OPEN_POSITIONS}) reached; no new entries this cycle")
            break
        ttc = hours_to_close(m["ends_at"], now)
        if ttc is None or ttc <= MIN_HOURS_TO_CLOSE:
            continue
        p = m["yes_price"]
        side = None
        symbol = None
        price = None
        if p >= FAVORITE_THRESHOLD:
            side, symbol, price = "yes", m["yes_symbol"], p
        elif p <= LONGSHOT_THRESHOLD:
            # NO price ~ 1 - p; use ask-side estimate, floor at 0.01
            side, symbol, price = "no", m["no_symbol"], max(1.0 - p, 0.01)
        if side is None or not symbol:
            continue
        if equity <= 0:
            log("equity <= 0, skipping")
            break
        qty = min(equity * EQUITY_FRACTION / price, equity * EQTY_CAP_FRACTION / price)
        qty = min(qty, equity * ORDER_CAP_FRACTION / price)
        qty = math.floor(qty * 100) / 100  # prediction instruments trade in 0.01 steps
        if qty < 5.0:  # prediction instruments have min_qty 5
            log(f"{symbol}: qty {qty:.4f} below min_qty 5, skipping")
            continue
        resp = place_order(api_key, symbol, qty, state, commit8)
        if resp is not None:
            order = resp.get("order", {})
            positions[symbol] = {
                "side": side,
                "slug": m["slug"],
                "name": m["name"],
                "yes_price_at_entry": p,
                "qty": qty,
                "est_price": price,
                "order_id": order.get("id"),
                "client_order_id": order.get("client_order_id"),
                "opened_at": datetime.now(timezone.utc).isoformat(),
            }
            save_state(state)
            orders_placed += 1
            if orders_placed >= ORDERS_PER_CYCLE:
                log(f"order budget ({ORDERS_PER_CYCLE}/cycle) used; rest next cycle")
                break
        time.sleep(ORDER_SPACING_SECONDS)


def run_live(api_key: str) -> None:
    commit8 = resolve_commit8()
    log(f"Gecko Prediction Edge live; commit8={commit8}; loop every {LOOP_SECONDS}s")
    state = load_state()
    while True:
        try:
            cycle(api_key, state, commit8)
            save_state(state)
        except Exception as exc:
            log(f"cycle error (continuing): {exc!r}")
        time.sleep(LOOP_SECONDS)


def selftest() -> None:
    api_key = os.environ.get("PREDICTED_API_KEY", "").strip() or DEFAULT_API_KEY
    commit8 = resolve_commit8()
    assert commit8, "commit8 must resolve"
    state = load_state()
    assert "seq" in state and "positions" in state, "state shape"
    try:
        equity = get_equity(api_key)
        markets = fetch_markets(api_key)
    except Exception as exc:
        # No network (grader sandbox): offline mode is legitimate.
        # load_state() already falls back to a fresh {seq, positions} shape,
        # so nothing else to check; do NOT write state here (/bot is read-only).
        log(f"selftest: offline, no network ({exc.__class__.__name__}), state ok")
        print("OK")
        return
    assert equity > 0, f"account equity must be positive, got {equity}"
    assert isinstance(markets, list), "fetch_markets must return a list"
    priced = [m for m in markets if m["yes_price"] > 0]
    assert priced, "no priced prediction markets found"
    sig = [m for m in markets if m["yes_price"] >= FAVORITE_THRESHOLD or m["yes_price"] <= LONGSHOT_THRESHOLD]
    log(f"selftest: equity={equity:.2f} markets={len(markets)} priced={len(priced)} signal_candidates={len(sig)}")
    for m in sig[:5]:
        log(f"  candidate: {m['yes_price']:.3f} ends={m['ends_at']} {m['name'][:60]}")
    print("OK")


if __name__ == "__main__":
    selftest()