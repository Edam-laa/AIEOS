"""Exercise the real MXC sandbox and account metadata without starting a turn."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from agent_cases import CASES, materialize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aieos_codex import scoped_preflight, scoped_windows_flags
from aieos_codex_binary import resolve_codex
from aieos_coding import source_files, test_run
from aieos_graph import admission
from codex_quota import read_quota


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", action="store_true", help="Read ChatGPT login status and quota metadata")
    parser.add_argument("--estimate", type=float, default=1.0, help="Manual quota hypothesis for admission")
    args = parser.parse_args()
    if not 0 < args.estimate <= 100:
        parser.error("estimate must be between 0 and 100 percent")
    exe = resolve_codex()
    if not exe or os.name != "nt":
        parser.exit(1, "Verified Windows Codex binary required\n")
    jobs = ROOT / "coding_jobs"
    jobs.mkdir(exist_ok=True)
    if jobs.resolve() != jobs or jobs.is_junction():
        parser.exit(1, "Unexpected coding_jobs location\n")
    edits, tests = ["pricing.py"], ["test_pricing.py"]
    with tempfile.TemporaryDirectory(prefix="mxc-preflight-", dir=jobs) as directory:
        original, stage = (Path(directory)/name for name in ("original", "stage"))
        materialize(original)
        original_tree = {p.name:p.read_bytes() for p in original.iterdir()}
        expected = source_files(original, edits, tests, [])
        stage.mkdir()
        for name in expected:
            shutil.copyfile(original/name, stage/name)
        flags = scoped_windows_flags("mxc", stage, write=True)
        scope = scoped_preflight(exe, stage, edits[0], subprocess.run, flags)
        result = {"prompt":CASES["correction"][0], "edit":edits, "tests":tests,
                  "source_sha256":{name:sha256(raw).hexdigest() for name,raw in expected.items()},
                  "future_turn_limit":1,
                  "backend":"mxc", "scope":scope, "cloud_turns":0, "account_checked":False}
        if scope["status"] == "passed":
            probe = (
                "from pathlib import Path\nimport sys\n"
                "inside = Path('write-probe.tmp')\ninside.write_text('test')\ninside.unlink()\n"
                "try:\n Path(sys.argv[1]).touch(exist_ok=False)\n"
                "except PermissionError:\n print('AIEOS_WRITE_SCOPE_OK')\n"
                "else:\n sys.exit(3)\n"
            )
            command = [exe,*flags,"sandbox","--permission-profile","aieos_mission","--include-managed-config",
                       "--",sys.executable,"-I","-B","-c",probe,str(original/"outside-probe.tmp")]
            run = subprocess.run(command,cwd=stage,capture_output=True,text=True,timeout=30)
            result["write_scope_passed"] = run.returncode == 0 and run.stdout.strip() == "AIEOS_WRITE_SCOPE_OK"
            baseline = test_run(exe,"mxc",stage,tests,subprocess.run,flags)
            report = {"ran":baseline["test_count"], "known_bug_reproduced":
                      baseline["test_count"] == 2 and not baseline["passed"] and not baseline["infrastructure_error"]
                      and "FAILED (failures=2)" in baseline["output"]}
            (stage/edits[0]).write_bytes(expected[edits[0]].replace(b"unit_price + count",b"unit_price * count"))
            control = test_run(exe,"mxc",stage,tests,subprocess.run,flags)
            result["independent_tests"] = {**report, "reference_passed":control["passed"] and control["test_count"] == 2}
        result["originals_unchanged"] = (
            all(p.is_file() and not p.is_symlink() and original_tree.get(p.name) == p.read_bytes()
                for p in original.iterdir()) and set(p.name for p in original.iterdir()) == set(original_tree))
    if args.account:
        try:
            status = subprocess.run([exe,"login","status"], capture_output=True, text=True, timeout=15)
            result["account_checked"] = True
            result["chatgpt_login"] = (status.returncode == 0 and "chatgpt" in (status.stdout+status.stderr).lower()
                                       and not any(os.getenv(k) for k in ("OPENAI_API_KEY","CODEX_API_KEY")))
            if result["chatgpt_login"]:
                snapshot = read_quota(timeout=15)
                result["quota"] = admission(snapshot,args.estimate)
                result["quota_timestamp"] = snapshot["checked_at_utc"]
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            result["account_error"] = type(exc).__name__
    print(json.dumps(result,ensure_ascii=True,indent=2))
    independent = result.get("independent_tests", {})
    return int(not (result.get("write_scope_passed") and result["originals_unchanged"]
                    and independent.get("known_bug_reproduced") and independent.get("reference_passed")
                    and (not args.account or result.get("quota", {}).get("status") == "candidate_only")))


if __name__ == "__main__":
    raise SystemExit(main())
