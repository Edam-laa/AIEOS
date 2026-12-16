"""Run the isolated AIEOS/OpenCode comparison. No cloud runner exists here."""
import argparse
from contextlib import contextmanager
from hashlib import file_digest
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from agent_cases import CASES, FILES, materialize, verify

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from aieos import MODELS, request
from aieos_coding import inspect, run as coding_run, test_run
from aieos_codex import scoped_windows_flags, scoped_preflight
from aieos_conversations import Conversations
from aieos_models import discover
from aieos_orchestrator import Orchestrator


VERSION = "2.5.1"
BIN_SHA = "d0861603553b7c5d247c7ade3b012cfada9214fd3d12b48dc43c64299e33b049"
OPENCODE_DEADLINE = 24


@contextmanager
def meter():
    """Measure GPU total VRAM and Ollama/OpenCode working sets; ignore missing samples."""
    gpu = shutil.which("nvidia-smi")
    stop, rows = threading.Event(), []
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def sample():
        def run(args):
            return subprocess.run(args, capture_output=True, text=True, timeout=4,
                                  creationflags=creation, check=True).stdout.strip()
        while not stop.is_set():
            try:
                vram, util = map(int, run([gpu, "--query-gpu=memory.used,utilization.gpu",
                                          "--format=csv,noheader,nounits"]).splitlines()[0].split(","))
                memory = run(["powershell.exe", "-NoProfile", "-Command",
                              "$p = Get-Process -ErrorAction SilentlyContinue; "
                              "$o = ($p | Where-Object ProcessName -Like '*ollama*' | Measure-Object WorkingSet64 -Sum).Sum; "
                              "$c = ($p | Where-Object ProcessName -Like '*opencode*' | Measure-Object WorkingSet64 -Sum).Sum; "
                              f"$b = (Get-Process -Id {os.getpid()}).WorkingSet64; "
                              "Write-Output ('{0},{1},{2}' -f [int64]$o,[int64]$c,[int64]$b)"])
                ollama, opencode, python = map(int, memory.split(","))
                rows.append((vram, util, ollama, opencode, python))
            except (OSError, TypeError, ValueError, IndexError, subprocess.SubprocessError):
                pass
            stop.wait(.25)
    start = time.perf_counter()
    worker = threading.Thread(target=sample)
    worker.start()
    result = {}
    try:
        yield result
    finally:
        result["seconds"] = round(time.perf_counter() - start, 3)
        stop.set()
        worker.join()
        result["samples"] = len(rows)
        if rows:
            vram, util, ollama, opencode, python = map(max, zip(*rows))
            result.update(gpu_peak_mib=vram, gpu_peak_util=util,
                          ollama_peak_ram_mib=round(ollama / 2**20, 1),
                          opencode_peak_ram_mib=round(opencode / 2**20, 1),
                          python_peak_ram_mib=round(python / 2**20, 1))


@contextmanager
def ollama_gate(model):
    """Single endpoint, single model, loopback, no generic proxy or model pulls."""
    usage = []
    class Relay(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if self.path != "/v1/chat/completions" or not 0 < n <= 512000:
                    self.send_error(403)
                    return
                data = json.loads(self.rfile.read(n))
                if data.get("model") != model:
                    self.send_error(403)
                    return
            except (ValueError, AttributeError):
                self.send_error(400)
                return
            entry = {"input_tokens":None, "output_tokens":None}
            usage.append(entry)
            if data.get("stream"):
                data["stream_options"] = {"include_usage":True}
            conn = HTTPConnection("127.0.0.1",11434,timeout=100)
            try:
                conn.request("POST",self.path,json.dumps(data),{"Content-Type":"application/json"})
                with conn.getresponse() as reply:
                    self.send_response(reply.status)
                    self.send_header("Content-Type",reply.getheader("Content-Type","application/json"))
                    self.end_headers()
                    entry["http_status"] = reply.status
                    for line in reply:
                        self.wfile.write(line)
                        self.wfile.flush()
                        raw = line[6:] if line.startswith(b"data: ") else line
                        try:
                            counters = json.loads(raw).get("usage") or {}
                        except (ValueError, AttributeError):
                            continue
                        for source, target in (("prompt_tokens","input_tokens"),("completion_tokens","output_tokens")):
                            if type(counters.get(source)) is int:
                                entry[target] = counters[source]
            except (OSError, TimeoutError):
                return
            finally:
                conn.close()
    with ThreadingHTTPServer(("127.0.0.1",0),Relay) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield server.server_port, usage
        finally:
            server.shutdown()
            worker.join()


def sandbox_flags(folder, exe):
    flags = scoped_windows_flags("mxc",folder,write=True)
    # Add only the verified executable as a readable path.
    flags[5] = flags[5][:-1] + "," + json.dumps(str(exe)) + '="read"}'
    return flags[:-2] + ["-c","features.network_proxy=true","-c",
                         'permissions.aieos_mission.network={enabled=true,mode="full",'
                         'domains={"127.0.0.1"="allow"}}']


def stop_isolated_opencode(exe):
    """Standalone mode may spawn a server outside the launcher tree."""
    env = {**os.environ,"AIEOS_BENCH_EXE":str(exe)}
    subprocess.run(["powershell.exe","-NoProfile","-Command",
                    "$items = @(Get-Process -Name opencode -ErrorAction SilentlyContinue | "
                    "Where-Object { $_.Path -eq $env:AIEOS_BENCH_EXE }); "
                    "foreach ($item in $items) { Stop-Process -InputObject $item -Force -ErrorAction SilentlyContinue; "
                    "if (-not $item.WaitForExit(3000)) { exit 1 } }; exit 0"],
                   env=env,capture_output=True,check=True,timeout=10)


def opencode_trial(root, exe, model, cases):
    with exe.open("rb") as source:
        if file_digest(source,"sha256").hexdigest() != BIN_SHA:
            raise ValueError("Expected the exact verified Windows x64 OpenCode 2.5.1 binary")
    isolated_exe = root / "opencode.exe"
    try:
        os.link(exe,isolated_exe)
    except OSError:
        shutil.copy2(exe,isolated_exe)
    exe = isolated_exe
    checkout = root / "fixture"
    materialize(checkout)
    original = {name:(checkout / name).read_bytes() for name in FILES}
    codex = shutil.which("codex.exe")
    if not codex:
        raise RuntimeError("MXC sandbox unavailable")
    env_keys = {"PATH","SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","OS","SYSTEMDRIVE","USERNAME",
                "USERDOMAIN","HOMEDRIVE","HOMEPATH","USERPROFILE","APPDATA","LOCALAPPDATA","PROGRAMDATA","PROGRAMFILES"}
    env = {k:v for k,v in os.environ.items() if k.upper() in env_keys}
    for name in ("STATE","CACHE","CONFIG","DATA"):
        folder = root / name.lower()
        folder.mkdir()
        env["XDG_"+name+"_HOME"] = str(folder)
    config = root / "config" / "opencode.json"
    env.update(OPENCODE_CONFIG=str(config), OPENCODE_CONFIG_DIR=str(config.parent),
               OPENCODE_DISABLE_AUTOUPDATE="true", OPENCODE_DISABLE_TELEMETRY="true",
               OPENCODE_DISABLE_MODELS_FETCH="true", OPENCODE_DISABLE_EXTERNAL_SKILLS="true",
               OPENCODE_DISABLE_CLAUDE_CODE="true",TEMP=str(root),TMP=str(root))
    rows = []
    session = None
    with ollama_gate(model) as (port, usage):
        flags = sandbox_flags(root,exe)
        preflight = scoped_preflight(codex,root,"fixture/pricing.py",subprocess.run,flags)
        if preflight["status"] != "passed":
            raise RuntimeError("MXC filesystem preflight failed")
        base = [codex,*flags,"sandbox","--include-managed-config","--permission-profile","aieos_mission","--"]
        gate_check = (
            "import os,urllib.request,urllib.error\n"
            "assert urllib.request.getproxies().get('http')\n"
            "try: urllib.request.urlopen('http://192.0.2.1/',timeout=3)\n"
            "except urllib.error.HTTPError as e: assert e.code==403 and e.headers.get('x-proxy-error')=='blocked-by-allowlist'\n"
            "else: raise RuntimeError('network policy did not reject the probe')\n"
        )
        subprocess.run([*base,sys.executable,"-I","-B","-c",gate_check],cwd=checkout,env=env,timeout=15,check=True)
        for case in cases:
            tools = [] if case in ("conversation","session_initiale","reprise") else ["read","glob","grep"]
            settings = {
                "model":f"bench/{model}", "enabled_providers":["bench"], "update":"disable", "share":"disabled",
                "formatter":False, "snapshots":False, "compaction":{"auto":False},
                "providers":{"bench":{"name":"Isolated Ollama","package":"@opencode/ai/providers/openai-compatible",
                    "settings":{"baseURL":f"http://127.0.0.1:{port}/v1"},
                    "models":{model:{"modelID":model,"capabilities":{"tools":True,"input":["text"],"output":["text"]},
                                     "limit":{"context":4096,"output":768}}}}},
                "policies":[{"action":action,"resource":"*","effect":"deny"} for action in
                            ("mcp.use","skill.use","plugin.use","integration.connect","integration.use","provider.use")]
                           + [{"action":"provider.use","resource":"bench","effect":"allow"},
                              {"action":"integration.use","resource":"bench","effect":"allow"}],
                "permissions":[{"action":"*","resource":"*","effect":"deny"}]
                              + [{"action":tool,"resource":"*","effect":"allow"} for tool in tools]
                              + ([{"action":"edit","resource":"pricing.py","effect":"allow"}] if case == "correction" else []),
            }
            config.write_text(json.dumps(settings),encoding="utf-8")
            command = [*base,str(exe),"--standalone","run","--format","json","--model",f"bench/{model}"]
            if case == "reprise" and session:
                command.extend(("--session",session))
            start = len(usage)
            launch_ms = time.time_ns() // 1000000
            output_file, error_file = root / f"{case}.stdout", root / f"{case}.stderr"
            with output_file.open("wb") as output, error_file.open("wb") as errors, meter() as resources:
                with subprocess.Popen([*command,CASES[case][0]],cwd=checkout,env=env,
                                      stdin=subprocess.DEVNULL,stdout=output,stderr=errors) as process:
                    try:
                        rc = process.wait(timeout=OPENCODE_DEADLINE)
                    except subprocess.TimeoutExpired:
                        rc = 124
                        try:
                            # Terminate only the benchmark process tree we just launched.
                            subprocess.run(["taskkill.exe","/PID",str(process.pid),"/T","/F"],
                                           capture_output=True,timeout=5,check=False)
                        finally:
                            if process.poll() is None:
                                process.kill()
                            process.wait(timeout=5)
                            stop_isolated_opencode(exe)
            stdout = output_file.read_text(encoding="utf-8",errors="replace")
            stderr = error_file.read_text(encoding="utf-8",errors="replace")
            events = []
            for line in stdout.splitlines():
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed,dict):
                        events.append(parsed)
                except ValueError:
                    pass
            if case == "session_initiale":
                session = next((e["sessionID"] for e in events if e.get("sessionID")),None)
            answer = "\n".join(e.get("part",{}).get("text","") for e in events if e.get("type") == "text")
            public_times = [e["timestamp"] for e in events if e.get("type")=="text" and isinstance(e.get("timestamp"),int)]
            content_passed = verify(case,answer)
            row = {"case":case,"ok":rc == 0 and content_passed,"content_passed":content_passed,
                   "rc":rc,"answer":answer,"calls":len(usage)-start,"usage":usage[start:],
                   "event_types":[e.get("type") for e in events],**resources}
            row["first_text_seconds"] = round((min(public_times)-launch_ms)/1000,3) if public_times else None
            if case == "reprise":
                row["ok"] &= bool(session) and any(e.get("sessionID") == session for e in events)
            if case == "correction":
                changed = inspect(checkout,original,["pricing.py"])
                strict = scoped_windows_flags("mxc",checkout,write=True)
                tests = test_run(codex,"mxc",checkout,["test_pricing.py"],subprocess.run,strict)
                verified = bool(changed) and tests["passed"] and tests["test_count"]==2
                row.update(ok=rc == 0 and verified,content_passed=verified,
                           independent_tests={k:tests[k] for k in ("passed","test_count","returncode")})
            else:
                scope = ["pricing.py"] if any(r["case"]=="correction" and r["content_passed"] for r in rows) else []
                inspect(checkout,original,scope)
            if rc or not row["ok"]:
                row["diagnostic"] = (stderr or stdout)[-1800:]
            rows.append(row)
            print(json.dumps(row,ensure_ascii=True),flush=True)
            if rc == 124 and not usage:
                break
    return rows


def aieos_trial(root, model, catalog, cases):
    checkout = root / "fixture"
    materialize(checkout)
    store = Conversations(root/"conversations.sqlite3")
    def no_cloud(*_, **__):
        raise AssertionError("Benchmark policy forbids cloud")
    def local_coding(*args, **options):
        if options.get("local_candidate") is None:
            return no_cloud()
        return coding_run(*args, **options)
    app = Orchestrator(store,root=root,catalog=lambda **kw: catalog,
                       codex=no_cloud, quota=no_cloud, coding=local_coding)
    conversation = None
    rows = []
    for case in cases:
        if case != "reprise" or not conversation:
            conversation = store.create("OSS fixture",checkout)
        turn = uuid.uuid4().hex
        body = {"id":turn,"prompt":CASES[case][0]}
        if case == "correction":
            body.update(files=["pricing.py"],tests=["test_pricing.py"])
        with meter() as resources:
            app.submit(conversation,body)
            app.run_next()
        result = store.turn(turn)["result"]
        stats = result["efficiency"]
        row = {"case":case,"ok":result["status"]=="completed" and verify(case,result.get("answer") or ""),
               "answer":result.get("answer"),"status":result["status"],"reason":result.get("reason"),
               "calls":stats["local_calls"],"usage":stats["observed_usage"],"cloud_turns":stats["cloud_turns"],
               **resources}
        if case == "correction":
            row["ok"] &= result.get("quality",{}).get("originals_unchanged") is True
            row["independent_tests"] = result.get("quality")
        rows.append(row)
        print(json.dumps(row,ensure_ascii=True),flush=True)
    return rows


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine",choices=("aieos","opencode"),required=True)
    cli.add_argument("--opencode",type=Path)
    cli.add_argument("--model",choices=MODELS,default="nemotron-3-nano:4b")
    cli.add_argument("--case",choices=tuple(CASES),action="append")
    args = cli.parse_args()
    catalog = discover(codex=False)
    local = next((item for item in catalog["local"] if item["model"]==args.model),None)
    if local is None:
        cli.error("Ollama local did not confirm the selected model")
    catalog["local"] = [local]
    scratch = ROOT / "coding_jobs"
    scratch.mkdir(exist_ok=True)
    cases = args.case or list(CASES)
    with tempfile.TemporaryDirectory(prefix="oss-agent-",dir=scratch) as folder:
        folder = Path(folder).resolve()
        # A nested benchmark repository avoids inheriting AIEOS's coding_jobs/ exclusion.
        git_env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        subprocess.run(["git","-c","init.templateDir=","init","-q"],cwd=folder,env=git_env,check=True)
        if args.engine == "opencode":
            if not args.opencode:
                cli.error("--opencode must point to the pinned portable executable")
            opencode_trial(folder,args.opencode.resolve(strict=True),args.model,cases)
        else:
            aieos_trial(folder,args.model,catalog,cases)
    print(json.dumps({"engine":args.engine,"opencode_version":VERSION if args.engine=="opencode" else None,
        "model":args.model,"ollama_offload":[
        {k:m.get(k) for k in ("name","size","size_vram")} for m in request("/api/ps",timeout=5).get("models",[])],
        "cloud":False}),flush=True)


if __name__ == "__main__":
    main()
