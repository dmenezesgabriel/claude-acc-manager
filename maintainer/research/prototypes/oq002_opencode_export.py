#!/usr/bin/env python3
"""OQ-002 prototype: `opencode auth export` operational contract.

Times `opencode auth export <target>` against the running background service
versus `--standalone`, records the error shape when no service answers (a dead
`--server` URL — the real background service is never stopped), and tests
whether the active `opencode` Console OAuth access token is accepted by
`GET /zen/go/v1/usage` the way `usage-limits.ts readGo` sends it
(`Authorization: Bearer <access>` + `x-opencode-org-id` from provider.get).
Prints ids, labels, value field names, exit codes, wall-ms, HTTP statuses,
response server headers and usage percentages only — tokens and keys never
leave this process.

Usage: python3 -I maintainer/research/prototypes/oq002_opencode_export.py
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from email.message import Message

TARGETS = ("opencode-go", "opencode")
DEAD_SERVER = "http://127.0.0.1:9"
USAGE_URL = "https://opencode.ai/zen/go/v1/usage"
RUNS = 3


def short_sha() -> str:
    """Return the repo's short HEAD sha for the prototype's User-Agent."""
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


# opencode.ai sits behind Cloudflare, which answers HTTP 403 error 1010 to
# urllib's default User-Agent before auth runs (orchestrator order 1,
# 2026-12-13) — every request here must name the tool.
USER_AGENT = f"harness-acc-manager-prototype/{short_sha()}"


def run(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run one `opencode` CLI command, capturing stdout/stderr without raising."""
    return subprocess.run(
        ["opencode", *args], input=stdin, capture_output=True, text=True, timeout=90, check=False
    )


def timed_export(args: list[str]) -> tuple[subprocess.CompletedProcess[str], list[int]]:
    """Run `auth export <args>` RUNS times; return the last proc and wall-ms per run."""
    proc, millis = None, []
    for _ in range(RUNS):
        start = time.monotonic()
        proc = run(["auth", "export", *args])
        millis.append(round((time.monotonic() - start) * 1000))
    assert proc is not None
    return proc, millis


def public(credential: dict) -> dict:
    """Project a credential entry to printable fields — never the secret value."""
    value = credential.get("value") or {}
    return {
        "id": credential.get("id"),
        "label": credential.get("label"),
        "active": credential.get("active"),
        "value.type": value.get("type"),
    }


def usage_status(headers: dict[str, str]) -> dict:
    """GET the Go usage endpoint; returns printable fields — never secrets."""
    request = urllib.request.Request(
        USAGE_URL,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return usage_payload(response.status, response.headers, response.read())
    except urllib.error.HTTPError as error:
        return usage_payload(error.code, error.headers, error.read())


def usage_payload(status: int, headers: Message | None, body: bytes) -> dict:
    """Project a usage response to status, server header, error code and percents.

    A Cloudflare block (e.g. error 1010) carries `{"type": ".../error-1010/"}`
    and `server: cloudflare`; opencode's own errors carry `error.code` — the
    caller distinguishes them from these fields.
    """
    try:
        payload = json.loads(body)
    except json.JSONDecodeError:
        payload = {}
    result = {"status": status, "server": headers.get("server") if headers else None}
    error_code = (payload.get("error") or {}).get("code")
    usage = payload.get("usage") or {}
    if error_code:
        result["code"] = error_code
    elif not usage and isinstance(payload.get("type"), str):
        result["code"] = payload["type"].rstrip("/").rsplit("/", 1)[-1]
    if usage:
        result["percent"] = {w: v.get("percent") for w, v in usage.items()}
    return result


def workspace_id() -> str:
    """Return the workspace id the Console-bound Go provider carries (not a secret)."""
    proc = run(["api", "provider.get", "--param", "providerID=opencode-go"])
    return json.loads(proc.stdout)["data"]["headers"]["x-opencode-org-id"]


def main() -> int:
    """Measure export latency and probe the Console OAuth usage path; print PASS/FAIL."""
    steps: list[tuple[str, bool, str]] = []

    service: dict[str, list[dict]] = {}
    for target in TARGETS:
        proc, ms = timed_export([target])
        creds = json.loads(proc.stdout) if proc.returncode == 0 else []
        service[target] = creds
        print(f"service  export {target}: rc={proc.returncode} ms={ms}")
        print("  ", json.dumps([public(c) for c in creds]))
        steps.append(
            (f"auth export {target} via background service", proc.returncode == 0, f"ms={ms}")
        )

    for target in TARGETS:
        proc, ms = timed_export(["--standalone", target])
        creds = json.loads(proc.stdout) if proc.returncode == 0 else []
        same = sorted(c["id"] for c in creds) == sorted(c["id"] for c in service[target])
        print(f"standalone export {target}: rc={proc.returncode} ms={ms}")
        steps.append(
            (
                f"auth export {target} --standalone reads the same store",
                proc.returncode == 0 and same,
                f"ms={ms} same_ids={same}",
            )
        )

    proc = run(["--server", DEAD_SERVER, "auth", "export", "opencode-go"])
    err = (proc.stderr or proc.stdout).strip().splitlines()
    print(f"dead-server export: rc={proc.returncode} err={err[:2]}")
    steps.append(
        (
            "export against a dead server fails cleanly (no hang, no credentials)",
            proc.returncode != 0 and "key" not in proc.stdout and "access" not in proc.stdout,
            f"rc={proc.returncode}",
        )
    )

    org = workspace_id()
    print(f"workspace id from provider.get: {org[:8]}…")
    for c in service["opencode-go"]:
        result = usage_status({"Authorization": f"Bearer {c['value']['key']}"})
        print(f"  go key {c['id']}: {result}")

    oauth = next((c for c in service["opencode"] if c["active"] and c["value"].get("access")), None)
    steps.append(("an active opencode OAuth credential exists", oauth is not None, ""))
    if oauth:
        headers = {
            "Authorization": f"Bearer {oauth['value']['access']}",
            "x-opencode-org-id": org,
        }
        result = usage_status(headers)
        print(f"  console oauth {oauth['id']}: {result}")
        steps.append(
            (
                "console OAuth access token returns usage meters",
                result["status"] == 200 and "percent" in result,
                f"HTTP {result['status']} code={result.get('code')}",
            )
        )

    print()
    ok = True
    for name, passed, detail in steps:
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'}  {name}  ({detail})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
