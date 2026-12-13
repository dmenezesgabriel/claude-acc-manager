#!/usr/bin/env python3
"""OQ-004 prototype: verify the file-storage `agy` sign-in under an isolated HOME.

The user ran `agy login --no-browser` for their main (eligible) Google account
with HOME=<account dir>, SSH_CONNECTION and AGY_ACP_FORCE_FILE_STORAGE=1 (the
PV-004 environment — a second Google account was refused by agy as ineligible
for Antigravity, so the single-account proof stands in for it). This script
verifies what that sign-in produced, never reading token contents: file names
and modes under the account dir, the token JSON's top-level field NAMES only,
`agy login --status` under the same isolated environment, a live
`agy --log-file /dev/null usage --json` (proves the file alone authenticates —
under this env agy cannot see the keyring sign-in, PV-004), that no new log
files appear, and that the user's real keyring sign-in is still intact
afterwards (clean env). The agy environment strips the same variable set
t3code strips (PV-006 `removedEnvironmentKeys`).

Usage: python3 -I maintainer/research/prototypes/oq004_agy_login.py <account dir>
"""

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

AGY = os.path.expanduser("~/.local/bin/agy")

# t3code `removedEnvironmentKeys` (antigravityAuthSupport.ts, PV-006): a host
# variable must not redirect the account or the storage backend.
STRIP_ENV = (
    "GEMINI_API_KEY GOOGLE_API_KEY GOOGLE_APPLICATION_CREDENTIALS "
    "GOOGLE_CLOUD_PROJECT GOOGLE_CLOUD_LOCATION GOOGLE_CLOUD_QUOTA_PROJECT "
    "GOOGLE_GENAI_USE_VERTEXAI GCLOUD_PROJECT CLOUDSDK_CORE_PROJECT "
    "AGY_ACP_CCPA_PROJECT AGY_ACP_ENABLE_OAUTH GEMINI_HOME "
    "AGY_ACP_FORCE_FILE_STORAGE AGY_CLI_DISABLE_AUTO_UPDATE BROWSER "
    "PYTHONUNBUFFERED ELECTRON_RUN_AS_NODE CHROME_CRASHPAD_PIPE_NAME"
).split()

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def account_env(home: Path) -> dict[str, str]:
    """Build the PV-004 file-storage environment for one account dir."""
    env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
    env["HOME"] = str(home)
    env["SSH_CONNECTION"] = "127.0.0.1 0 127.0.0.1 0"
    env["AGY_ACP_FORCE_FILE_STORAGE"] = "1"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    return env


def clean_env() -> dict[str, str]:
    """The unmodified user environment — reads the real keyring sign-in."""
    return dict(os.environ)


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


def list_files(root: Path) -> list[dict]:
    """Return path, octal mode and size for every file under the account dir."""
    return [
        {
            "path": str(p.relative_to(root)),
            "mode": oct(p.stat().st_mode & 0o777),
            "bytes": p.stat().st_size,
        }
        for p in sorted(root.rglob("*"))
        if p.is_file()
    ]


def nested_names(value: object) -> list[str]:
    """Return field names inside a JSON string or JWT payload — never values."""
    if not isinstance(value, str):
        return []
    try:
        nested = json.loads(value)
        if isinstance(nested, dict):
            return sorted(nested.keys())
    except json.JSONDecodeError:
        pass
    parts = value.split(".")
    if len(parts) == 3:  # compact JWT: header.payload.signature
        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded))
            if isinstance(payload, dict):
                return [f"jwt:{k}" for k in sorted(payload.keys())]
        except (ValueError, json.JSONDecodeError):
            pass
    return []


def token_field_names(root: Path) -> dict[str, list[str]]:
    """Map each *.gemini* JSON file to its top-level key names — never values."""
    result = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or "token" not in p.name:
            continue
        try:
            data = json.loads(p.read_text())
        except (json.JSONDecodeError, UnicodeDecodeError):
            result[p.name] = ["<not-json>"]
            continue
        if not isinstance(data, dict):
            result[p.name] = ["<non-dict>"]
            continue
        names = sorted(data.keys())
        for key, value in data.items():
            names += [f"{key}.{n}" for n in nested_names(value)]
        result[p.name] = names
    return result


def status_shape(proc: subprocess.CompletedProcess[str]) -> str:
    """One-line redacted summary of an `agy login --status` run."""
    out, err = redact(proc.stdout.strip()), redact(proc.stderr.strip())
    return f"rc={proc.returncode} out={out} err={err}"


def usage_shape(proc: subprocess.CompletedProcess[str]) -> dict:
    """Project `agy usage --json` to status, group names, bucket ids and fractions."""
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


def main() -> int:
    """Verify the isolated-HOME sign-in; print one PASS/FAIL line per check."""
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    home = Path(sys.argv[1]).expanduser()
    env = account_env(home)
    steps: list[tuple[str, bool, str]] = []

    files = list_files(home)
    print("account dir files:", json.dumps(files, indent=1))
    names = {f["path"] for f in files}
    steps.append(
        (
            "account dir holds token file(s) under .gemini/",
            any("token" in n for n in names),
            "",
        )
    )

    fields = token_field_names(home)
    print("token file field names:", json.dumps(fields, indent=1))
    flat = {k for keys in fields.values() for k in keys if "<" not in k}
    steps.append(
        (
            "token JSON carries id_token_email (the identity field t3code reads, PV-005)",
            "id_token_email" in flat,
            f"fields={sorted(flat)}",
        )
    )
    # No *refresh*-named field is visible at top level or inside `token` — the
    # file's refresh material is opaque to us (agy-managed). Whether agy
    # rewrites this file on refresh is OQ-005's measurement, not provable here.
    print("refresh fields visible:", [k for k in sorted(flat) if "refresh" in k])
    modes = {f["mode"] for f in files if "token" in f["path"]}
    steps.append(("token file(s) are mode 600", modes == {"0o600"}, f"modes={sorted(modes)}"))

    iso = agy(["login", "--status"], env)
    print("login --status (isolated):", status_shape(iso))
    steps.append(("agy login --status exits 0 under the isolated HOME", iso.returncode == 0, ""))

    log_dir = home / ".gemini" / "antigravity-cli" / "log"
    before_logs = {p.name for p in log_dir.glob("*")} if log_dir.is_dir() else set()
    usage = agy(["--log-file", "/dev/null", "usage", "--json"], env)
    shape = usage_shape(usage)
    print("usage --json (isolated):", json.dumps(shape, indent=1))
    groups = shape.get("groups") or []
    steps.append(
        (
            "agy usage --json reports quota under the isolated HOME (file alone authenticates)",
            usage.returncode == 0 and shape.get("status") == "SUCCESS" and len(groups) > 0,
            f"groups={[g['name'] for g in groups]}",
        )
    )
    after_logs = {p.name for p in log_dir.glob("*")} if log_dir.is_dir() else set()
    steps.append(
        (
            "--log-file /dev/null left no new files in the account dir's log/",
            after_logs == before_logs,
            f"new={sorted(after_logs - before_logs)}",
        )
    )

    real = agy(["login", "--status"], clean_env())
    print("login --status (clean env):", status_shape(real))
    steps.append(
        (
            "real keyring sign-in still reports signed in (host left as found)",
            real.returncode == 0 and "Signed in" in real.stdout,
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
