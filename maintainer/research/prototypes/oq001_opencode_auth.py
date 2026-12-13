#!/usr/bin/env python3
"""OQ-001(b) prototype: opencode `auth import`/`auth logout` roundtrip.

Imports the host's already-expired opencode-go key under a scratch credential
id/label, proves the previously active credential keeps `active: true`, then
removes only the scratch credential via `auth logout` and proves the host is
back to its original credential set. Prints ids, labels, active flags, HTTP
status/error codes, response server headers and usage percentages only —
credential values stay inside this process.

Usage: python3 -I maintainer/research/prototypes/oq001_opencode_auth.py
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request
from email.message import Message

TARGET = "opencode-go"
SCRATCH_ID = "cred_r2oq001"
SCRATCH_LABEL = "r2-oq001-scratch"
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


def run(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    """Run one `opencode` CLI command, capturing stdout/stderr without raising."""
    return subprocess.run(
        ["opencode", *args], input=stdin, capture_output=True, text=True, timeout=60, check=False
    )


def export(target: str) -> list[dict]:
    """Return `opencode auth export <target>` parsed as credential entries."""
    proc = run(["auth", "export", target])
    if proc.returncode != 0:
        raise RuntimeError(f"auth export {target} exited {proc.returncode}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def public(credential: dict) -> dict:
    """Project a credential entry to its printable fields — never the secret value."""
    value = credential.get("value") or {}
    return {
        "id": credential.get("id"),
        "label": credential.get("label"),
        "active": credential.get("active"),
        "value.type": value.get("type"),
    }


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


def main() -> int:
    """Run the import/logout roundtrip and print one PASS/FAIL line per check."""
    steps: list[tuple[str, bool, str]] = []

    before = export(TARGET)
    print("before:", json.dumps([public(c) for c in before]))
    for credential in before:
        result = usage_status(credential["value"]["key"])
        print(f"  usage {credential['id']}: {result}")
        credential["_status"] = result["status"]
    # The R1 session measured the inactive key as 401 api_key_expired; reuse the
    # real stored inactive key whatever its status, so the import roundtrip
    # exercises a vendor-shaped value, never a fabricated one.
    inactive = next((c for c in before if not c["active"]), None)
    steps.append(
        (
            "an inactive opencode-go credential exists to clone",
            inactive is not None,
            "statuses: " + ",".join(str(c["_status"]) for c in before),
        )
    )

    original_active = next(c for c in before if c["active"])
    # active:true exercises the "preserves destination selection" branch of import.ts.
    payload = [
        {
            "id": SCRATCH_ID,
            "integrationID": TARGET,
            "label": SCRATCH_LABEL,
            "active": True,
            "value": inactive["value"],
        }
    ]
    proc = run(["auth", "import"], stdin=json.dumps(payload))
    print("import:", proc.returncode, proc.stderr.strip())
    steps.append(
        ("auth import accepted the stdin payload", proc.returncode == 0, proc.stderr.strip())
    )

    mid = export(TARGET)
    print("after import:", json.dumps([public(c) for c in mid]))
    scratch = next((c for c in mid if c["id"] == SCRATCH_ID), None)
    active_now = next((c for c in mid if c["active"]), None)
    steps.append(
        ("scratch credential imported", scratch is not None, "present" if scratch else "absent")
    )
    steps.append(
        (
            "original credential still active",
            active_now is not None and active_now["id"] == original_active["id"],
            f"active={active_now['id'] if active_now else None}",
        )
    )
    if scratch:
        steps.append(
            ("scratch imported inactive", scratch["active"] is False, f"active={scratch['active']}")
        )

    proc = run(["auth", "logout", TARGET, SCRATCH_ID])
    print("logout:", proc.returncode, proc.stderr.strip())

    after = export(TARGET)
    print("after logout:", json.dumps([public(c) for c in after]))
    restored = next((c for c in after if c["active"]), None)
    steps.append(
        (
            "scratch credential removed",
            all(c["id"] != SCRATCH_ID for c in after),
            f"ids={[c['id'] for c in after]}",
        )
    )
    steps.append(
        (
            "credential set restored to original",
            sorted(c["id"] for c in after) == sorted(c["id"] for c in before)
            and restored is not None
            and restored["id"] == original_active["id"],
            f"active={restored['id'] if restored else None}",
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
