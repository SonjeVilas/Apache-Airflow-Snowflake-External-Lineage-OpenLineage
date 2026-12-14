"""AG-13 Physical POC & L&D Test Harness: Cortex AI Gateway Quotas & Cost Attribution.

Pure Python 3 stdlib (no external packages required, mirroring test_external_lineage.py).
Routes requests through Snowflake's governed Cortex AI Gateway endpoint and measures:
  - smoke:      Single request validation (latency, tokens, request metadata)
  - quota-burst: Controlled traffic loop for User 1 until Per-User Quota enforcement blocks it
  - dual-user:  Proves blast-radius isolation (User 1 blocked while User 2 succeeds)
  - recovery:   Polls User 1 until an admin override / cycle reset lifts the quota block
"""

import argparse
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

DEFAULT_GATEWAY_NAME = "SNOWFLAKE"
DEFAULT_MODEL = "openai-gpt-5"
DEFAULT_API_STYLE = "chat"


def resolve_account_id(cli_account: str) -> str:
    """Resolve Snowflake account identifier from CLI flag, SNOWFLAKE_ACCOUNT env, or prompt."""
    account = (cli_account or os.environ.get("SNOWFLAKE_ACCOUNT", "")).strip()
    if account:
        return account
    account = input("Enter your Snowflake account identifier (e.g. ORG-ACCOUNT): ").strip()
    if not account:
        raise SystemExit("No Snowflake account identifier provided. Pass --account or set SNOWFLAKE_ACCOUNT.")
    return account


def utc_now() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    """Format a UTC datetime in compact ISO-8601 form."""
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def get_token(env_var: str, label: str) -> str:
    """Read a Snowflake PAT from an environment variable or prompt securely."""
    token = os.environ.get(env_var, "").strip()
    if token:
        return token
    token = getpass.getpass(f"Enter Snowflake PAT for {label} ({env_var}): ").strip()
    if not token:
        raise SystemExit(f"No PAT provided for {label}. Exiting.")
    return token


def build_gateway_request(
    account_id: str,
    gateway_name: str,
    api_style: str,
    model: str,
    prompt: str,
    max_tokens: int,
) -> tuple[str, dict[str, Any]]:
    """Build target Cortex AI Gateway URL and JSON payload for chat or messages APIs."""
    base = f"https://{account_id}.snowflakecomputing.com/api/v2/aigateways/{gateway_name}/v1"
    if api_style == "messages":
        url = f"{base}/messages"
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        return url, payload

    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": "You are a concise FinOps assistant."},
            {"role": "user", "content": prompt},
        ],
    }
    return url, payload


def send_gateway_call(
    url: str,
    token: str,
    payload: dict[str, Any],
    timeout_sec: int = 60,
) -> dict[str, Any]:
    """Execute one HTTP POST request to Cortex AI Gateway and normalize response metadata."""
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN",
            "User-Agent": "horizon-ag13-finops-poc/1.0",
        },
    )
    started = time.monotonic()
    sent_at = utc_now()
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw_body = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = int((time.monotonic() - started) * 1000)
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return {
                "ok": True,
                "status": resp.status,
                "sent_at": iso_utc(sent_at),
                "elapsed_ms": elapsed_ms,
                "request_id": headers.get("x-snowflake-request-id") or headers.get("x-request-id", ""),
                "body": raw_body,
            }
    except urllib.error.HTTPError as err:
        raw_body = err.read().decode("utf-8", errors="replace")
        elapsed_ms = int((time.monotonic() - started) * 1000)
        headers = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
        return {
            "ok": False,
            "status": err.code,
            "sent_at": iso_utc(sent_at),
            "elapsed_ms": elapsed_ms,
            "request_id": headers.get("x-snowflake-request-id") or headers.get("x-request-id", ""),
            "body": raw_body,
        }


def extract_usage_and_text(body_text: str) -> tuple[int, int, str]:
    """Extract (input_tokens, output_tokens, text_preview) from chat or messages JSON."""
    try:
        data = json.loads(body_text)
    except json.JSONDecodeError:
        return 0, 0, body_text[:200]

    usage = data.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)

    preview = ""
    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message") or {}
        preview = str(msg.get("content") or "")
    elif isinstance(data.get("content"), list) and data["content"]:
        preview = str(data["content"][0].get("text") or "")

    return in_tok, out_tok, preview.strip().replace("\n", " ")[:140]


def is_quota_block_response(status: int, body: str) -> bool:
    """Detect whether an HTTP error indicates Snowflake quota block enforcement."""
    lowered = body.lower()
    quota_markers = ("quota", "exhausted", "limit", "blocked", "exceeded")
    if status in (403, 429) and any(marker in lowered for marker in quota_markers):
        return True
    return "quota" in lowered and ("exhausted" in lowered or "exceeded" in lowered or "blocked" in lowered)


def print_result_line(label: str, result: dict[str, Any]) -> tuple[int, int]:
    """Print one concise diagnostic line for a gateway response and return token counts."""
    status = result["status"]
    elapsed = result["elapsed_ms"]
    req_id = result["request_id"] or "-"
    if result["ok"]:
        in_tok, out_tok, preview = extract_usage_and_text(result["body"])
        print(
            f"[{result['sent_at']}] {label} | HTTP {status} | {elapsed}ms | "
            f"tokens(in={in_tok}, out={out_tok}) | req_id={req_id} | {preview}"
        )
        return in_tok, out_tok

    print(
        f"[{result['sent_at']}] {label} | HTTP {status} ERROR | {elapsed}ms | "
        f"req_id={req_id} | {result['body'][:300]}"
    )
    return 0, 0


def run_smoke(args: argparse.Namespace) -> int:
    """Execute one governed Cortex AI Gateway inference request."""
    token = get_token("SNOWFLAKE_PAT", "AI_POC_USER_1")
    url, payload = build_gateway_request(
        args.account,
        args.gateway,
        args.api_style,
        args.model,
        args.prompt,
        args.max_tokens,
    )
    print(f"Sending smoke test to {url} (model={args.model}) ...")
    res = send_gateway_call(url, token, payload)
    print_result_line("SMOKE", res)
    return 0 if res["ok"] else 1


def run_quota_burst(args: argparse.Namespace) -> int:
    """Send controlled requests as User 1 until quota block enforcement triggers or max reached."""
    token = get_token("SNOWFLAKE_PAT", "AI_POC_USER_1")
    filler = "FinOps cost governance telemetry token padding. " * max(1, args.prompt_repeat)
    burst_prompt = f"{args.prompt}\n\nContext:\n{filler}"
    url, payload = build_gateway_request(
        args.account,
        args.gateway,
        args.api_style,
        args.model,
        burst_prompt,
        args.max_tokens,
    )

    print(
        f"Starting quota-burst against {url} (model={args.model}, "
        f"max_requests={args.max_requests}, delay={args.delay_seconds}s) ..."
    )
    first_ts = time.monotonic()
    first_iso = iso_utc(utc_now())
    total_in = 0
    total_out = 0
    success_count = 0

    for idx in range(1, args.max_requests + 1):
        res = send_gateway_call(url, token, payload)
        in_tok, out_tok = print_result_line(f"BURST #{idx:02d}", res)
        total_in += in_tok
        total_out += out_tok

        if res["ok"]:
            success_count += 1
        elif is_quota_block_response(res["status"], res["body"]):
            enforce_sec = round(time.monotonic() - first_ts, 2)
            print("\n=== QUOTA ENFORCEMENT MEASURED ===")
            print(f"First Request UTC     : {first_iso}")
            print(f"Blocked Request UTC   : {res['sent_at']}")
            print(f"Time-to-Enforce (sec) : {enforce_sec}")
            print(f"Successful Requests   : {success_count}")
            print(f"Cumulative Tokens     : in={total_in}, out={total_out}, total={total_in + total_out}")
            print(f"Observed Block HTTP   : {res['status']}")
            print(f"Observed Error Body   : {res['body']}")
            return 0
        else:
            print("\nNon-quota HTTP error encountered; stopping burst to inspect configuration.")
            return 1

        if idx < args.max_requests and args.delay_seconds > 0:
            time.sleep(args.delay_seconds)

    print(
        f"\nCompleted {args.max_requests} requests without hitting quota block "
        f"(total tokens={total_in + total_out}). Wait a few minutes for quota evaluation "
        "or increase --max-requests / --prompt-repeat if 1 AI credit has not yet been crossed."
    )
    return 0


def run_dual_user(args: argparse.Namespace) -> int:
    """Verify blast-radius isolation: User 1 (blocked) vs User 2 (unaffected)."""
    token_u1 = get_token("SNOWFLAKE_PAT", "AI_POC_USER_1")
    token_u2 = get_token("SNOWFLAKE_PAT_USER2", "AI_POC_USER_2")
    url, payload = build_gateway_request(
        args.account,
        args.gateway,
        args.api_style,
        args.model,
        args.prompt,
        args.max_tokens,
    )

    print(f"Testing user isolation on {url} (model={args.model}) ...")
    res_u1 = send_gateway_call(url, token_u1, payload)
    print_result_line("USER_1", res_u1)
    res_u2 = send_gateway_call(url, token_u2, payload)
    print_result_line("USER_2", res_u2)

    u1_blocked = (not res_u1["ok"]) and is_quota_block_response(res_u1["status"], res_u1["body"])
    print("\n=== ISOLATION SUMMARY ===")
    print(f"User 1 Blocked by Quota : {u1_blocked} (HTTP {res_u1['status']})")
    print(f"User 2 Allowed          : {res_u2['ok']} (HTTP {res_u2['status']})")
    return 0 if res_u2["ok"] else 1


def run_recovery(args: argparse.Namespace) -> int:
    """Poll User 1 until an admin override or enforcement disable lifts the block."""
    token = get_token("SNOWFLAKE_PAT", "AI_POC_USER_1")
    url, payload = build_gateway_request(
        args.account,
        args.gateway,
        args.api_style,
        args.model,
        args.prompt,
        args.max_tokens,
    )
    print(
        f"Polling User 1 recovery every {args.poll_interval}s "
        f"(timeout={args.timeout}s) after admin override/reset ..."
    )
    start_ts = time.monotonic()
    start_iso = iso_utc(utc_now())
    attempt = 0
    while (time.monotonic() - start_ts) <= args.timeout:
        attempt += 1
        res = send_gateway_call(url, token, payload)
        print_result_line(f"RECOVER #{attempt:02d}", res)
        if res["ok"]:
            elapsed = round(time.monotonic() - start_ts, 2)
            print("\n=== RECOVERY MEASURED ===")
            print(f"Poll Start UTC        : {start_iso}")
            print(f"Unblocked UTC         : {res['sent_at']}")
            print(f"Time-to-Unblock (sec) : {elapsed}")
            return 0
        time.sleep(args.poll_interval)

    print(f"\nTimed out after {args.timeout}s while waiting for quota unblock.")
    return 1


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse CLI arguments for the AG-13 Cortex AI Gateway POC harness."""
    parser = argparse.ArgumentParser(description="AG-13 Cortex AI Gateway Budgets & Quotas Test Harness")
    parser.add_argument(
        "--mode",
        choices=["smoke", "quota-burst", "dual-user", "recovery"],
        default="smoke",
        help="Execution mode to run.",
    )
    parser.add_argument(
        "--account",
        default="",
        help="Snowflake account identifier (ORG-ACCOUNT). Defaults to SNOWFLAKE_ACCOUNT env var.",
    )
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY_NAME)
    parser.add_argument("--api-style", choices=["chat", "messages"], default=DEFAULT_API_STYLE)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--prompt",
        default="Summarize in 2 bullets why AI Gateways need per-user quotas and shared budgets.",
    )
    parser.add_argument("--max-tokens", type=int, default=256)
    parser.add_argument("--max-requests", type=int, default=40)
    parser.add_argument("--delay-seconds", type=float, default=2.0)
    parser.add_argument("--prompt-repeat", type=int, default=40)
    parser.add_argument("--poll-interval", type=int, default=15)
    parser.add_argument("--timeout", type=int, default=720)
    return parser.parse_args(argv)


def main() -> int:
    """Dispatch CLI mode for AG-13 Cortex AI Gateway testing."""
    args = parse_args(sys.argv[1:])
    args.account = resolve_account_id(args.account)
    dispatch = {
        "smoke": run_smoke,
        "quota-burst": run_quota_burst,
        "dual-user": run_dual_user,
        "recovery": run_recovery,
    }
    return dispatch[args.mode](args)


if __name__ == "__main__":
    raise SystemExit(main())
