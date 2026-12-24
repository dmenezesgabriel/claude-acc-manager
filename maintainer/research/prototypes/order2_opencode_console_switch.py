#!/usr/bin/env python3
"""Order-2 prototype: `opencode auth switch opencode <cred_id>` roundtrip.

R2-001 showed `opencode-go/*` model calls authenticate with the ACTIVE
`opencode` (Console OAuth) credential — the Console document supplies the Go
provider and binds it to the `opencode` integration — so flipping the Go key
(OQ-003) does not move whose Go quota opencode consumes. This script proves the
Console side of the mechanism: it snapshots the host's `opencode` credentials,
measures the Console-path usage GET (`Bearer <access|key>` +
`x-opencode-org-id`, per opencode `usage-limits.ts readGo`) for each stored
credential, switches the `opencode` integration's active credential to each
inactive one in turn with no TTY, re-reads `provider.get` (integrationID,
x-opencode-org-id prefix, baseURL) plus `auth export` and a fresh
`api credential.list` after each flip, then restores the original credential in
`finally` and compares the after-snapshot. Prints ids, labels, active flags,
value types, field-equality booleans, org-id prefixes, exit codes, wall-ms,
HTTP statuses, error codes, server headers and usage percents only — credential
values, emails and account names stay inside this process.

Usage: python3 -I maintainer/research/prototypes/order2_opencode_console_switch.py
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from email.message import Message

TARGET = "opencode"
GO_PROVIDER = "opencode-go"
USAGE_URL = "https://opencode.ai/zen/go/v1/usage"


def short_sha() -> str:
    """Return the repo's short HEAD sha for the prototype's User-Agent."""
    return subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


# opencode.ai sits behind Cloudflare, which answers HTTP 403 error 1010 to
# urllib's default User-Agent before auth runs (PV-018) — every request here
# must name the tool.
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


def provider_get() -> dict:
    """Return provider.get for opencode-go: integrationID, org prefix, baseURL.

    The CLI occasionally answers an error envelope instead of the doc (observed
    once this session); retry briefly before failing.
    """
    last = ""
    for _ in range(3):
        proc = run(["api", "provider.get", "--param", f"providerID={GO_PROVIDER}"])
        if proc.returncode == 0:
            try:
                data = json.loads(proc.stdout).get("data") or {}
            except json.JSONDecodeError:
                data = {}
            if data:
                org = (data.get("headers") or {}).get("x-opencode-org-id") or ""
                return {
                    "integrationID": data.get("integrationID"),
                    "org": org[:8] + "…" if org else None,
                    "org_full": org,
                    "baseURL": (data.get("settings") or {}).get("baseURL"),
                }
            last = proc.stdout.strip()[:200]
        else:
            last = proc.stderr.strip()[:200]
        time.sleep(0.5)
    raise RuntimeError(f"provider.get failed: {last}")


def public_provider(info: dict) -> dict:
    """Project a provider.get result to printable fields (org prefix only)."""
    return {k: v for k, v in info.items() if k != "org_full"}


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


def metadata_same(a: dict, b: dict) -> dict:
    """Compare the account fields of two oauth credentials — booleans only."""
    ma, mb = a["value"].get("metadata") or {}, b["value"].get("metadata") or {}
    keys = ("accountID", "orgID", "orgName", "server")
    result = {f"same.{k}": ma.get(k) == mb.get(k) for k in keys}
    org = mb.get("orgID") or ma.get("orgID") or ""
    result["orgID.prefix"] = org[:8] + "…" if org else None
    result["same.email"] = ma.get("email") == mb.get("email")
    return result


def active_id(credentials: list[dict], integration: str) -> str | None:
    """Return the active credential id for one integration, or None."""
    entry = next(
        (c for c in credentials if c["integrationID"] == integration and c["active"]), None
    )
    return entry["id"] if entry else None


def bearer(credential: dict) -> tuple[str, str]:
    """Return (field, secret) used as the Bearer token for one credential."""
    value = credential["value"]
    if value.get("type") == "oauth":
        return "access", value["access"]
    return "key", value.get("key", "")


def usage_status(token: str, org: str) -> dict:
    """GET the Go usage endpoint Console-path; printable fields only."""
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if org:
        headers["x-opencode-org-id"] = org
    request = urllib.request.Request(USAGE_URL, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return usage_payload(response.status, response.headers, response.read())
    except urllib.error.HTTPError as error:
        return usage_payload(error.code, error.headers, error.read())


def usage_payload(status: int, headers: Message | None, body: bytes) -> dict:
    """Project a usage response to status, server header, error code, percents."""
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


def verify_flip(scratch: dict, steps: list[tuple[str, bool, str]], baseline_doc: dict) -> dict:
    """Re-read export, api list and provider.get after a flip; return the doc."""
    mid = export(TARGET)
    print("mid export:", json.dumps([public(c) for c in mid]))
    mid_active = next((c for c in mid if c["active"]), None)
    steps.append(
        (
            "background service export shows the switched credential active immediately",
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

    doc = provider_get()
    print(f"  provider.get now: {public_provider(doc)}  baseline: {public_provider(baseline_doc)}")
    steps.append(("provider.get still answers after the switch", bool(doc), ""))
    steps.append(
        (
            "provider.get binding moved with the active credential",
            public_provider(doc) != public_provider(baseline_doc),
            f"now={public_provider(doc)}",
        )
    )

    go_active = active_id(export(GO_PROVIDER), GO_PROVIDER)
    print(f"  {GO_PROVIDER} active credential still: {go_active}")
    return doc


def main() -> int:
    """Run the Console-side switch roundtrip; print one PASS/FAIL line per check."""
    steps: list[tuple[str, bool, str]] = []

    before = export(TARGET)
    print("before:", json.dumps([public(c) for c in before]))
    original = next(c for c in before if c["active"])
    others = [c for c in before if not c["active"]]
    steps.append(("inactive opencode credentials exist to switch to", len(others) > 0, ""))
    if not others:
        return finish(steps)

    baseline_doc = provider_get()
    print(f"provider.get baseline: {public_provider(baseline_doc)}")

    go_before = active_id(export(GO_PROVIDER), GO_PROVIDER)
    print(f"{GO_PROVIDER} active credential before: {go_before}")

    print("per-credential Console-path usage GET (baseline org):")
    for cred in before:
        field, token = bearer(cred)
        result = usage_status(token, baseline_doc["org_full"])
        print(f"  {cred['id']} ({cred['value']['type']}, via {field}): {result}")

    for other in others:
        if other["value"]["type"] == "oauth":
            print(f"metadata equal fields vs {other['id']}:", metadata_same(original, other))

    docs: dict[str, dict] = {}
    restored = False
    try:
        for scratch in others:
            proc, ms = switch(scratch["id"])
            print(
                f"switch to {scratch['id']} ({scratch['value']['type']}): "
                f"rc={proc.returncode} ms={ms} err={proc.stderr.strip()}"
            )
            steps.append(
                (
                    f"auth switch to {scratch['value']['type']} exits 0 without a TTY",
                    proc.returncode == 0,
                    f"ms={ms}",
                )
            )
            if proc.returncode != 0:
                continue
            docs[scratch["id"]] = verify_flip(scratch, steps, baseline_doc)
            field, token = bearer(scratch)
            during = usage_status(token, docs[scratch["id"]]["org_full"])
            print(f"  usage of now-active {scratch['id']}: {during}")
            steps.append(
                (
                    "Console-path GET on the now-active credential returns its verdict",
                    during["status"] in (200, 401, 403),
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

    final_doc = provider_get()
    steps.append(
        (
            "provider.get restored to baseline",
            public_provider(final_doc) == public_provider(baseline_doc),
            f"now={public_provider(final_doc)}",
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
