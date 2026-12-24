#!/usr/bin/env python3
"""OQ-003 prototype: `opencode auth switch <target> <cred_id>` roundtrip.

Snapshots the host's opencode-go credentials, switches the integration's active
credential to the stored expired key and back — both `auth switch` calls run
with stdin at /dev/null and piped stdio (no TTY) — and verifies each phase
through `auth export` (background service, R2-004), a second read path
(`opencode api credential.list`, a fresh process = a new session), and a
per-key GET on the Go usage endpoint (PV-012). Prints ids, labels, active
flags, exit codes, wall-ms, HTTP statuses, error codes, server headers and
usage percentages only — credential values stay inside this process.

Usage: python3 -I maintainer/research/prototypes/oq003_opencode_switch.py
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from email.message import Message

TARGET = "opencode-go"
USAGE_URL = "https://opencode.ai/zen/go/v1/usage"


def short_sha() -> str:
    """Return the repo's short HEAD sha for the prototype's User-Agent."""
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


# opencode.ai sits behind Cloudflare, which answers HTTP 403 error 1010 to
# urllib's default User-Agent before auth runs (orchestrator order 1,
# 2026-12-13) — every request here must name the tool.
USER_AGENT = f"harness-acc-manager-prototype/{short_sha()}"


def run(args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one `opencode` CLI command with no TTY: stdin /dev/null, stdio piped."""
    return subprocess.run(
        ["opencode", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def export(target: str) -> list[dict]:
    """Return `opencode auth export <target>` parsed as credential entries."""
    proc = run(["auth", "export", target])
    if proc.returncode != 0:
        raise RuntimeError(f"auth export {target} exited {proc.returncode}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def api_credential_list() -> list[dict]:
    """Return `opencode api credential.list` — a second read path, fresh session."""
    proc = run(["api", "credential.list"])
    if proc.returncode != 0:
        raise RuntimeError(f"api credential.list exited {proc.returncode}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)["data"]


def switch(credential_id: str) -> tuple[subprocess.CompletedProcess[str], int]:
    """Run `auth switch <target> <credential_id>`; return the proc and wall-ms."""
    start = time.monotonic()
    proc = run(["auth", "switch", TARGET, credential_id])
    return proc, round((time.monotonic() - start) * 1000)


def public(credential: dict) -> dict:
    """Project a credential entry to printable fields — never the secret value."""
    value = credential.get("value") or {}
    return {
        "id": credential.get("id"),
        "label": credential.get("label"),
        "active": credential.get("active"),
        "value.type": value.get("type"),
    }


def active_id(credentials: list[dict], integration: str) -> str | None:
    """Return the active credential id for one integration, or None."""
    entry = next(
        (c for c in credentials if c["integrationID"] == integration and c["active"]), None
    )
    return entry["id"] if entry else None


def usage_status(key: str) -> dict:
    """GET the Go usage endpoint; returns printable fields — never key or body."""
    request = urllib.request.Request(
        USAGE_URL,
        headers={
            "Authorization": f"Bearer {key}",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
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


def active_usage(target: str) -> dict:
    """GET usage with whichever credential is currently active for <target>."""
    active = next(c for c in export(target) if c["active"])
    return usage_status(active["value"]["key"])


def main() -> int:
    """Run the switch roundtrip and print one PASS/FAIL line per check."""
    steps: list[tuple[str, bool, str]] = []

    before = export(TARGET)
    print("before:", json.dumps([public(c) for c in before]))
    original = next(c for c in before if c["active"])
    scratch = next((c for c in before if not c["active"]), None)
    steps.append(
        ("an inactive opencode-go credential exists to switch to", scratch is not None, "")
    )
    if scratch is None:
        return finish(steps)

    baseline = usage_status(original["value"]["key"])
    print(f"  usage active {original['id']}: {baseline}")

    restored = False
    try:
        proc, ms = switch(scratch["id"])
        print(f"switch to {scratch['id']}: rc={proc.returncode} ms={ms} err={proc.stderr.strip()}")
        steps.append(("auth switch exits 0 without a TTY", proc.returncode == 0, f"ms={ms}"))

        mid = export(TARGET)
        print("mid export:", json.dumps([public(c) for c in mid]))
        mid_active = next((c for c in mid if c["active"]), None)
        steps.append(
            (
                "background service export shows scratch active immediately",
                mid_active is not None and mid_active["id"] == scratch["id"],
                f"active={mid_active['id'] if mid_active else None}",
            )
        )

        api_active = active_id(api_credential_list(), TARGET)
        print(f"  api credential.list active for {TARGET}: {api_active}")
        steps.append(
            (
                "api credential.list (fresh session) agrees",
                api_active == scratch["id"],
                f"active={api_active}",
            )
        )

        during = active_usage(TARGET)
        print(f"  usage active {scratch['id']}: {during}")
        steps.append(
            (
                "PV-012 GET on the now-active key returns its own verdict",
                during["status"] == baseline["status"] or during["status"] in (401, 403),
                f"HTTP {during['status']} code={during.get('code')}",
            )
        )
    finally:
        proc, ms = switch(original["id"])
        restored = proc.returncode == 0
        print(
            f"switch back to {original['id']}: rc={proc.returncode} ms={ms} "
            f"err={proc.stderr.strip()}"
        )

    steps.append(("auth switch back exits 0", restored, ""))

    after = export(TARGET)
    print("after:", json.dumps([public(c) for c in after]))
    restored_active = next((c for c in after if c["active"]), None)
    steps.append(
        (
            "credential set and active restored to the before-snapshot",
            sorted(c["id"] for c in after) == sorted(c["id"] for c in before)
            and restored_active is not None
            and restored_active["id"] == original["id"],
            f"active={restored_active['id'] if restored_active else None}",
        )
    )

    final = usage_status(original["value"]["key"])
    print(f"  usage active {original['id']}: {final}")
    steps.append(
        (
            "PV-012 GET on the restored active key matches baseline",
            final["status"] == baseline["status"],
            f"HTTP {final['status']} (baseline {baseline['status']})",
        )
    )

    return finish(steps)


def finish(steps: list[tuple[str, bool, str]]) -> int:
    """Print the PASS/FAIL ledger and return the process exit code."""
    print()
    ok = True
    for name, passed, detail in steps:
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'}  {name}  ({detail})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
