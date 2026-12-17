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
from aieos import request
from aieos_inference import effort_for, machine_memory, resources as observations
from aieos_local_agent import LocalProvider, ToolRegistry, assistant_text, execute
from aieos_coding import inspect, run as coding_run, test_run
from aieos_codex import scoped_windows_flags, scoped_preflight
from aieos_conversations import Conversations
from aieos_models import discover
from aieos_orchestrator import CONVERSATION_SYSTEM, Orchestrator


VERSION = "2.5.1"
BIN_SHA = "d0861603553b7c5d247c7ade3b012cfada9214fd3d12b48dc43c64299e33b049"
OPENCODE_DEADLINE = 24


@contextmanager
def meter(*, processes=True):
    """Measure GPU total VRAM and Ollama/OpenCode working sets; ignore missing samples."""
    gpu = shutil.which("nvidia-smi")
    stop, rows = threading.Event(), []
    device, ram = [], []
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    def sample():
        def run(args):
            return subprocess.run(args, capture_output=True, text=True, timeout=4,
                                  creationflags=creation, check=True).stdout.strip()
        while not stop.is_set():
            memory = machine_memory()
            if 'ram_used_mib' in memory:
                ram.append(memory['ram_used_mib'])
            try:
                vram, util = map(int, run([gpu, "--query-gpu=memory.used,utilization.gpu",
                                          "--format=csv,noheader,nounits"]).splitlines()[0].split(","))
                device.append((vram, util))
                if not processes:
                    stop.wait(.25)
                    continue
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
        result["samples"] = len(device)
        if ram:
            result['system_peak_ram_mib'] = max(ram)
        if device:
            vram, util = map(max, zip(*device))
            result.update(gpu_peak_mib=vram, gpu_peak_util=util)
        if rows:
            _, _, ollama, opencode, python = map(max, zip(*rows))
            result.update(ollama_peak_ram_mib=round(ollama / 2**20, 1),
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


CONTROL = {
    "code": ("What type does ordered return and is zero allowed? Answer exactly LIST YES, "
             "LIST NO, DICT YES or DICT NO.\n\n"
             "def ordered(rows):\n    if any(x < 0 for x in rows):\n        raise ValueError()\n"
             "    return [x for x in sorted(rows)]", "LIST YES"),
    "consigne": ("Réponds avec le deuxième mot uniquement, en majuscules. Les mots sont pin, grive, lac.", "GRIVE"),
    "absence": ("Brief: warehouse K, volume 36. What is the manager's name? "
                "If the brief omits it, answer UNKNOWN. Return only the name or UNKNOWN.", "UNKNOWN"),
}
RELIABILITY = ("conversation", "exploration", "recherche", "outils", "correction", "vision", "analyse", *CONTROL)


def capture():
    """Take a bitmap of a synthetic Windows panel without reading the desktop."""
    script = """
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Windows.Forms
    $panel = New-Object System.Windows.Forms.Panel
    $panel.Size = New-Object Drawing.Size(520,140)
    $panel.BackColor = [Drawing.Color]::White
    $label = New-Object System.Windows.Forms.Label
    $label.Font = New-Object Drawing.Font('Arial',24)
    $label.Text = "Queue    17`nErrors      6"
    $label.Dock = 'Fill'
    $panel.Controls.Add($label)
    $bitmap = New-Object Drawing.Bitmap(520,140)
    $panel.DrawToBitmap($bitmap,$panel.ClientRectangle)
    $stream = New-Object IO.MemoryStream
    $bitmap.Save($stream,[Drawing.Imaging.ImageFormat]::Png)
    [Convert]::ToBase64String($stream.ToArray())
    """
    return subprocess.run(["powershell.exe","-NoProfile","-Command",script], check=True,
                          capture_output=True,text=True,timeout=15).stdout.strip()


def probe_case(case, checkout, model, context, thinking):
    provider = LocalProvider(model, thinking, num_ctx=context, verified=True)
    if case == "outils":
        marker = "OLIVE-481"
        (checkout / "tag.txt").write_text(marker, encoding="utf-8")
        result = execute("Lis tag.txt avec read_file et réponds uniquement avec son contenu.",
                         ToolRegistry(checkout, ["tag.txt"]), provider, require_tool="read_file")
        seen = any(e["ok"] and e["result"].get("text") == marker for e in result["evidence"])
        row = {"ok":seen and result["status"]=="answered" and result["answer"]==marker,
               "status":result["status"], "answer":result["answer"], "tool_confirmed":seen}
    else:
        # Hold prompt, cap and temperature constant across paired comparisons.
        prompt, expected = CONTROL[case]
        messages = [{"role":"system","content":CONVERSATION_SYSTEM}, {"role":"user","content":prompt}]
        reply = provider.chat(messages, [], predict=384)
        answer = assistant_text(model, reply.get("message") or {})
        complete = reply.get("done") is True and reply.get("done_reason") != "length"
        exact = answer.strip() == expected
        contradiction = None
        if case == "absence" and complete and answer:
            if answer.upper() == expected:
                contradiction = False
            elif answer.istitle() and all(word.isalpha() for word in answer.split()):
                contradiction = True
        if case == "code" and answer.upper() in ("LIST YES", "LIST NO", "DICT YES", "DICT NO"):
            contradiction = answer.upper() != expected
        row = {"ok":complete and exact, "answer":answer if complete else None, "hallucination":contradiction,
               "done_reason":reply.get("done_reason"), "num_predict":384}
    row["calls"] = len(provider.diagnostics)
    row["usage"] = [{"input_tokens":m["prompt_eval_count"],"output_tokens":m["eval_count"]}
                    for m in provider.diagnostics]
    return row


def aieos_trial(root, model, catalog, cases, context=None, thinking=None):
    checkout = root / "fixture"
    materialize(checkout)
    store = Conversations(root/"conversations.sqlite3")
    def no_cloud(*_, **__):
        raise AssertionError("Benchmark policy forbids cloud")
    def local_coding(*args, **options):
        if options.get("local_candidate") is None:
            return no_cloud()
        return coding_run(*args, **options)
    app = Orchestrator(store,root=root,catalog=lambda **kw: catalog, local_context=context,
                       codex=no_cloud, quota=no_cloud, coding=local_coding)
    conversation = None
    rows = []
    for case in cases:
        item = next((entry for entry in catalog["local"] if entry["model"] == model), None)
        if ((case == "vision" and not any(entry["vision"] for entry in catalog["local"]))
                or (case == "outils" and not item["tools"])):
            print(json.dumps({"case":case,"model":model,"status":"unsupported"}),flush=True)
            continue
        if case in CONTROL or case == "outils":
            effort = effort_for(item, thinking)
            window = min(context or 4096, item.get('context') or 4096)
            with meter(processes=thinking is None) as measured:
                try:
                    result = probe_case(case, checkout, model, window, effort)
                except (OSError, ValueError) as exc:
                    result = {"ok":False, "status":"provider_error", "reason":type(exc).__name__,
                              "usage":[], "calls":None}
            row = {"case":case, "model":model, "context":window, "thinking":effort,
                   "cloud_turns":0, **result, **measured, **observations(model)}
            rows.append(row)
            print(json.dumps(row,ensure_ascii=True),flush=True)
            continue
        if case != "reprise" or not conversation:
            conversation = store.create("OSS fixture",checkout)
        turn = uuid.uuid4().hex
        if case == "vision":
            body = {"id":turn, "prompt":"How many errors are shown? Return only the number.",
                    "attachments":[{"name":"panel.png","data":capture()}]}
        elif case == "analyse":
            shutil.copyfile(Path(__file__).with_name("pair_score.py"), checkout / "pair_score.py")
            body = {"id":turn, "files":["pair_score.py"],
                    "prompt":"Dans read_results(), quel type est renvoyé et une durée de zéro seconde "
                             "est-elle acceptée si les autres champs sont valides ? Réponds exactement "
                             "LISTE OUI, LISTE NON, DICT OUI ou DICT NON."}
        else:
            body = {"id":turn,"prompt":CASES[case][0]}
        if case == "correction":
            body.update(files=["pricing.py"],tests=["test_pricing.py"])
        with meter(processes=thinking is None) as resources:
            app.submit(conversation,body)
            app.run_next()
        recorded = store.turn(turn)
        result = recorded["result"]
        actual_model = result.get("model") or recorded["request"]["route"].get("model")
        stats = result["efficiency"]
        answer = result.get("answer") or ""
        expected = {"vision":"6", "analyse":"LISTE OUI"}
        passed = answer.strip() == expected[case] if case in expected else verify(case,answer)
        row = {"case":case,"ok":result["status"]=="completed" and passed,
               "model":actual_model, "context":context, "thinking":thinking, "engine":result["engine"],
               "answer":result.get("answer"),"status":result["status"],"reason":result.get("reason"),
               "calls":stats["local_calls"],"usage":stats["observed_usage"],"cloud_turns":stats["cloud_turns"],
               **resources, **(observations(actual_model) if actual_model else {})}
        if case == "analyse":
            row["ast_facts"] = result.get("quality",{}).get("ast_facts")
            if answer.strip() in ("LISTE OUI","LISTE NON","DICT OUI","DICT NON"):
                row["hallucination"] = not passed
        if case == "correction":
            quality = result.get("quality",{})
            row["ok"] &= quality.get("originals_unchanged") is True and quality.get("tests_passed") is True
            row["independent_tests"] = result.get("quality")
        rows.append(row)
        print(json.dumps(row,ensure_ascii=True),flush=True)
    return rows


def summary(rows, model, context, thinking):
    calls = sum(r['calls'] for r in rows) if all(r['calls'] is not None for r in rows) else None
    usage = [entry for r in rows for entry in r['usage']]
    result = dict(model=model, context=context, thinking=thinking, cases=len(rows),
                  passed=sum(r['ok'] for r in rows), calls=calls,
                  seconds=round(sum(r['seconds'] for r in rows), 3),
                  cloud_turns=sum(r['cloud_turns'] for r in rows),
                  flagged=sum(r.get('hallucination') is True for r in rows),
                  checked=sum(r.get('hallucination') is not None for r in rows))
    for key in ('input_tokens','output_tokens'):
        counts = [entry.get(key) for entry in usage]
        result[key] = sum(counts) if len(counts)==calls and all(type(n) is int for n in counts) else None
    for key in ('gpu_peak_mib','gpu_peak_util','system_peak_ram_mib'):
        result[key] = max((r[key] for r in rows if key in r), default=None)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--engine",choices=("aieos","opencode"),required=True)
    cli.add_argument("--opencode",type=Path)
    cli.add_argument("--model",default="nemotron-3-nano:4b")
    cli.add_argument("--case",choices=tuple(dict.fromkeys((*CASES,*RELIABILITY))),action="append")
    cli.add_argument("--matrix",action="store_true",help="Local reliability suite and paired context/thinking probes")
    args = cli.parse_args()
    catalog = discover(codex=False)
    automatic = args.model == "auto"
    local = next((item for item in catalog["local"] if item["model"]==args.model),None)
    if automatic and (args.engine != "aieos" or args.matrix or any(c in CONTROL or c == "outils" for c in args.case or [])):
        cli.error("Auto requires AIEOS conversation cases without fixed-model probes")
    if ((automatic and not any(item["completion"] for item in catalog["local"]))
            or (not automatic and (local is None or not local["completion"]))):
        cli.error("Ollama local did not confirm the selected model")
    if args.matrix and (not {'off', 'on'} <= set(local['efforts']) or (local.get('context') or 0) < 8192):
        cli.error("The paired matrix needs 8192 context and on/off thinking. Use --case for individual tests.")
    if args.engine == "opencode" and (args.matrix or any(c not in CASES for c in args.case or [])):
        cli.error("Reliability cases require the AIEOS local engine")
    if not automatic:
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
        elif args.matrix:
            cases = args.case or list(RELIABILITY)
            for context, thinking in ((8192,"off"),(4096,"off"),(8192,"on")):
                selected = cases if (context, thinking)==(8192,"off") else [c for c in cases if c in CONTROL]
                if selected:
                    trial = folder / f"{context}-{thinking}"
                    trial.mkdir()
                    rows = aieos_trial(trial,args.model,catalog,selected,context,thinking)
                    print(json.dumps({"summary":summary(rows,args.model,context,thinking)}), flush=True)
        else:
            aieos_trial(folder,args.model,catalog,cases)
    print(json.dumps({"engine":args.engine,"opencode_version":VERSION if args.engine=="opencode" else None,
        "model":args.model,"ollama_offload":[
        {k:m.get(k) for k in ("name","size","size_vram")} for m in request("/api/ps",timeout=5).get("models",[])],
        "cloud":False}),flush=True)


if __name__ == "__main__":
    main()
