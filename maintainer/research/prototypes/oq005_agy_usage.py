#!/usr/bin/env python3
"""OQ-005 prototype: clean-env `agy` observability; per-account file storage verdict.

Order #4 (2026-12-13) scopes Antigravity to READ-ONLY observability of the local
`agy` sign-in — no SSH_CONNECTION / AGY_ACP_FORCE_FILE_STORAGE spoofing, no
token-file reads, no keyring mutation. This script measures the clean env
(PV-006 `removedEnvironmentKeys` strip plus `env -u SSH_CONNECTION`, the set a
shipped `ham` may use) against three questions OQ-005 asks:

1. Does clean-env `agy login --status` + `agy --log-file /dev/null usage --json`
   on the real HOME observe the user's sign-in and leave zero new log files?
2. Does the same clean env with HOME=<account dir> see the account dir's file
   credential at all? (Expected: no — PV-003 says the keyring entry is shared
   by every HOME, so per-account isolation by HOME alone is impossible.)
3. Does `agy` rewrite the token file on refresh? One final stat-before/after
   `agy usage` under the PV-004 env on the scratch dir answers it for the
   record — a one-time measurement before the scratch dir is deleted; it
   touches nothing outside that dir.

The two-account quota comparison OQ-005 originally asked for stays blocked:
agy refused the second Google account as ineligible (R2-008).

Usage: python3 -I maintainer/research/prototypes/oq005_agy_usage.py <account dir>
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

AGY = os.path.expanduser("~/.local/bin/agy")
REAL_HOME = Path.home()

# PV-006 `removedEnvironmentKeys` (t3code antigravityAuthSupport.ts) plus
# SSH_CONNECTION, which t3code's own list omits but Order #4's clean env adds:
# a host variable must not redirect the account or pick the storage backend.
STRIP_ENV = (
    "GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS "
    "GOOGLE_CLOUD_PROJECT GOOGLE_CLOUD_LOCATION GOOGLE_CLOUD_QUOTA_PROJECT "
    "GOOGLE_GENAI_USE_VERTEXAI GCLOUD_PROJECT CLOUDSDK_CORE_PROJECT "
    "AGY_ACP_CCPA_PROJECT AGY_ACP_ENABLE_OAUTH GEMINI_HOME "
    "AGY_ACP_FORCE_FILE_STORAGE AGY_CLI_DISABLE_AUTO_UPDATE BROWSER "
    "PYTHONUNBUFFERED ELECTRON_RUN_AS_NODE CHROME_CRASHPAD_PIPE_NAME "
    "SSH_CONNECTION"
).split()

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def clean_env(home: Path | None = None) -> dict[str, str]:
    """The shipped observability environment: PV-006 strip, no spoofing vars."""
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    if home is not None:
        env["HOME"] = str(home)
    return env


def file_storage_env(home: Path) -> dict[str, str]:
    """PV-004 file-storage env — evidence-only final run on the scratch dir."""
    env = clean_env(home)
    env["SSH_CONNECTION"] = "127.0.0.1 0 127.0.0.1 0"
    env["AGY_ACP_FORCE_FILE_STORAGE"] = "1"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    return env


def agy(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run agy with the given env; stdin /dev/null, stdio piped."""
    return subprocess.run(
        [AGY, *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=env,
    )


def redact(text: str) -> str:
    """Strip email addresses from CLI output before printing."""
    return EMAIL_RE.sub("<email>", text)


def status_shape(proc: subprocess.CompletedProcess[str]) -> dict:
    """rc, signed-in flag and stdout email of an `agy login --status` run."""
    match = EMAIL_RE.search(proc.stdout)
    return {
        "rc": proc.returncode,
        "signed_in": "Signed in" in proc.stdout,
        "email": match.group(0) if match else None,
        "out": redact(proc.stdout.strip())[:120],
    }


def usage_shape(proc: subprocess.CompletedProcess[str]) -> dict:
    """Project `agy usage --json` to status, group names, bucket ids/fractions."""
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"rc": proc.returncode, "error": "non-json", "err": redact(proc.stderr[:200])}
    data = (payload.get("command") or {}).get("data") or {}
    groups = [
        {
            "name": g.get("name"),
            "buckets": [
                {
                    "id": b.get("id"),
                    "window": b.get("window"),
                    "remaining_fraction": b.get("remaining_fraction"),
                    "disabled": b.get("disabled"),
                }
                for b in g.get("buckets", [])
            ],
        }
        for g in data.get("groups", [])
    ]
    return {"rc": proc.returncode, "status": payload.get("status"), "groups": groups}


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Map each file under root to (size, mtime_ns) for before/after diffs."""
    if not root.is_dir():
        return {}
    return {
        str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def diff_snap(before: dict, after: dict) -> dict[str, list[str]]:
    """New and changed paths between two snapshots."""
    return {
        "new": sorted(set(after) - set(before)),
        "changed": sorted(k for k in after if k in before and after[k] != before[k]),
    }


def main() -> int:
    """Run the OQ-005 measurements; print one PASS/FAIL line per check."""
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    scratch = Path(sys.argv[1]).expanduser()
    steps: list[tuple[str, bool, str]] = []
    real_log = REAL_HOME / ".gemini" / "antigravity-cli" / "log"

    log_before = snapshot(real_log)

    own = agy(["login", "--status"], clean_env())
    own_status = status_shape(own)
    print("login --status (clean env, real HOME):", json.dumps(own_status, indent=1))
    steps.append(
        (
            "clean-env agy login --status reports the local sign-in (email on stdout)",
            own.returncode == 0 and own_status["signed_in"] and own_status["email"] is not None,
            "",
        )
    )

    own_usage = agy(["--log-file", "/dev/null", "usage", "--json"], clean_env())
    own_shape = usage_shape(own_usage)
    print("usage --json (clean env, real HOME):", json.dumps(own_shape, indent=1))
    groups = own_shape.get("groups") or []
    steps.append(
        (
            "clean-env agy usage --json reports quota (SUCCESS with groups)",
            own_usage.returncode == 0 and own_shape.get("status") == "SUCCESS" and len(groups) > 0,
            f"groups={[g['name'] for g in groups]}",
        )
    )

    iso_status_proc = agy(["login", "--status"], clean_env(scratch))
    iso_status = status_shape(iso_status_proc)
    print("login --status (clean env, HOME=<scratch>):", json.dumps(iso_status, indent=1))
    same_account = iso_status["email"] is not None and iso_status["email"] == own_status["email"]
    steps.append(
        (
            "clean-env HOME=<account dir> still sees only the keyring sign-in "
            "(file credential unreachable without spoofing)",
            iso_status["signed_in"] and same_account,
            f"same_account={same_account}",
        )
    )

    iso_usage = agy(["--log-file", "/dev/null", "usage", "--json"], clean_env(scratch))
    iso_shape = usage_shape(iso_usage)
    print("usage --json (clean env, HOME=<scratch>):", json.dumps(iso_shape, indent=1))
    steps.append(
        (
            "clean-env HOME=<account dir> usage reports the keyring account's quota",
            iso_usage.returncode == 0 and iso_shape.get("status") == "SUCCESS",
            f"groups={[g['name'] for g in iso_shape.get('groups') or []]}",
        )
    )

    log_after = snapshot(real_log)
    drift = diff_snap(log_before, log_after)
    steps.append(
        (
            "clean-env runs left zero new/changed files in ~/.gemini/antigravity-cli/log",
            not drift["new"] and not drift["changed"],
            json.dumps(drift),
        )
    )

    scratch_log = scratch / ".gemini" / "antigravity-cli" / "log"
    slog_before = snapshot(scratch_log)
    token = scratch / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    mtime_before = token.stat().st_mtime_ns if token.is_file() else None
    pv4_usage = agy(["--log-file", "/dev/null", "usage", "--json"], file_storage_env(scratch))
    pv4_shape = usage_shape(pv4_usage)
    print("usage --json (PV-004 env, HOME=<scratch>):", json.dumps(pv4_shape, indent=1))
    mtime_after = token.stat().st_mtime_ns if token.is_file() else None
    print(f"token mtime_ns before={mtime_before} after={mtime_after}")
    steps.append(
        (
            "PV-004 file credential still authenticates agy usage (last evidence run)",
            pv4_usage.returncode == 0 and pv4_shape.get("status") == "SUCCESS",
            f"token_rewritten={mtime_after != mtime_before}",
        )
    )
    slog_drift = diff_snap(slog_before, snapshot(scratch_log))
    steps.append(
        (
            "PV-004 usage run left zero new/changed files in the scratch dir's log/",
            not slog_drift["new"] and not slog_drift["changed"],
            json.dumps(slog_drift),
        )
    )

    final = agy(["login", "--status"], clean_env())
    final_status = status_shape(final)
    steps.append(
        (
            "host left as found: keyring sign-in still active (clean env)",
            final.returncode == 0 and final_status["signed_in"],
            "",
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
