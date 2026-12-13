#!/usr/bin/env python3
"""OQ-001(b) prototype: opencode `auth import`/`auth logout` roundtrip.

Imports the host's already-expired opencode-go key under a scratch credential
id/label, proves the previously active credential keeps `active: true`, then
removes only the scratch credential via `auth logout` and proves the host is
back to its original credential set. Prints ids, labels, active flags and HTTP
status/error codes only — credential values stay inside this process.

Usage: python3 -I maintainer/research/prototypes/oq001_opencode_auth.py
"""

import json
import subprocess
import sys
import urllib.error
import urllib.request

TARGET = "opencode-go"
SCRATCH_ID = "cred_r2oq001"
SCRATCH_LABEL = "r2-oq001-scratch"
USAGE_URL = "https://opencode.ai/zen/go/v1/usage"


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


def usage_status(key: str) -> tuple[int, str | None]:
    """GET the Go usage endpoint; returns (HTTP status, error.code) — never the body."""
    request = urllib.request.Request(
        USAGE_URL, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            code = json.loads(body).get("error", {}).get("code")
        except json.JSONDecodeError:
            code = None
        return error.code, code


def main() -> int:
    """Run the import/logout roundtrip and print one PASS/FAIL line per check."""
    steps: list[tuple[str, bool, str]] = []

    before = export(TARGET)
    print("before:", json.dumps([public(c) for c in before]))
    for credential in before:
        status, code = usage_status(credential["value"]["key"])
        print(f"  usage {credential['id']}: HTTP {status} code={code}")
        credential["_status"] = status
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
