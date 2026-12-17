"""Check Codex MCP configuration without starting a model turn."""
import argparse
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aieos_codex_binary import resolve_codex
from aieos_codex_session import disabled_mcp_flags, metadata_guard, restricted_flags
from codex_quota import app_server


def cli_without_session(exe, cwd, flags):
    # A random nonexistent session ID is required by resume before a turn can start.
    offline = ['-c','model_provider="aieos_config_probe"','-c',
               'model_providers.aieos_config_probe={name="Local Config Probe",base_url="http://127.0.0.1:1/v1",wire_api="responses"}']
    proc = subprocess.run([exe,*flags,*offline,'exec','--json','--ignore-user-config','--skip-git-repo-check',
                           'resume',str(uuid4()),'Prévol de configuration'], cwd=cwd,
                          capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=25)
    log = (proc.stdout or '')+'\n'+(proc.stderr or '')
    return {
        'invalid_transport':'invalid transport' in log.lower(),
        'missing_session':proc.returncode != 0 and any(
            message in log.lower() for message in ('no session','no rollout','session not found')),
        'turn_events':any('"turn.started"' in line or '"turn.completed"' in line
                          for line in log.splitlines()),
    }


def app_without_turn(exe, cwd, flags, *, require_disabled=True, synthetic_thread=False):
    with app_server([exe,*restricted_flags(shell=False),*flags,'app-server'],16,
                    cwd=cwd,experimental=True) as (send,response,_):
        send({'id':1,'method':'config/read','params':{'cwd':str(cwd),'includeLayers':False}})
        config = response(1)
        if require_disabled:
            metadata_guard(config)
        servers = config['config'].get('mcp_servers',{})
        result = {'configured':len(servers),'disabled':sum(
            entry.get('enabled') is False for entry in servers.values())}
        if synthetic_thread:
            # The isolated home uses a loopback-only model provider. No turn/start is sent.
            send({'id':2,'method':'thread/start','params':{
                'cwd':str(cwd),'model':'fixture-no-inference','modelProvider':'fixture',
                'sandbox':'read-only','approvalPolicy':'never','environments':[],'ephemeral':True}})
            started = response(2)
            if not started.get('thread',{}).get('id') or started.get('modelProvider') != 'fixture':
                raise ValueError('La session locale de contrôle n’a pas été confirmée.')
            result['synthetic_thread_without_turn'] = True
        return result


@contextmanager
def http_watch():
    contacted = []

    class Watch(BaseHTTPRequestHandler):
        def receive(self):
            contacted.append(True)
            self.send_response(404)
            self.end_headers()

        do_GET = do_POST = receive

        def log_message(self,*args):
            pass

    with ThreadingHTTPServer(('127.0.0.1',0),Watch) as server:
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            yield server.server_port, contacted
        finally:
            server.shutdown()
            thread.join()


def check(executable, cwd):
    flags = disabled_mcp_flags(executable,cwd)
    state = app_without_turn(executable,cwd,flags)
    cli = cli_without_session(executable,cwd,flags)
    if not cli['missing_session'] or cli['invalid_transport'] or cli['turn_events']:
        raise ValueError('La CLI n’a pas confirmé l’arrêt avant tout tour.')
    return {'app_server':state,'cli':cli}


def fixtures(executable, folder):
    stage = folder/'stage'
    stage.mkdir()
    marker = folder/'sentinel-stdio'
    command = json.dumps(sys.executable)
    action = json.dumps(f'from pathlib import Path; Path({str(marker)!r}).touch()')
    result = {}
    with http_watch() as (port,contacts):
        http = f'[mcp_servers.demo_http]\nurl="http://127.0.0.1:{port}/mcp"\n'
        stdio = f'[mcp_servers.demo_stdio]\ncommand={command}\nargs=["-c",{action}]\n'
        for name, fragment, count in (('empty','',0),('http',http,1),('stdio',stdio,1),('mixed',http+stdio,2)):
            home = folder/name
            home.mkdir()
            fixture_provider = ('model_provider="fixture"\n[model_providers.fixture]\n'
                                'name="Fixture locale sans inférence"\n'
                                'base_url="http://127.0.0.1:1/v1"\nwire_api="responses"\n')
            (home/'config.toml').write_text(fixture_provider+fragment,encoding='utf-8')
            with patch.dict('os.environ',{'CODEX_HOME':str(home),'CODEX_SQLITE_HOME':str(home)}):
                row = check(executable,stage)
                if row['app_server'] != {'configured':count,'disabled':count}:
                    raise ValueError('Nombre de serveurs désactivés inattendu.')
                if name == 'mixed':
                    legacy = cli_without_session(executable,stage,['-c','mcp_servers={demo_http={enabled=false},demo_stdio={enabled=false}}'])
                    leaf = cli_without_session(executable,stage,['-c','mcp_servers.demo_http.enabled=false'])
                    empty = app_without_turn(executable,stage,['-c','mcp_servers={}'],require_disabled=False)
                    if not legacy['invalid_transport'] or not leaf['invalid_transport'] or empty['disabled']:
                        raise ValueError('Le témoin ne reproduit pas le comportement attendu.')
                    row['legacy_partial_table'] = legacy
                    row['legacy_leaf'] = leaf
                    row['inherited_with_empty_table'] = empty['configured']
                    flags = disabled_mcp_flags(executable,stage)
                    row['thread_probe'] = app_without_turn(executable,stage,flags,synthetic_thread=True)
            result[name] = row
    if contacts or marker.exists():
        raise ValueError('Un transport MCP de contrôle a démarré.')
    return {'fixtures':result,'http_requests':0,'stdio_started':False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installed',action='store_true',help='Also verify the existing configuration without displaying it')
    opts = parser.parse_args()
    exe = resolve_codex()
    if not exe:
        parser.exit(1,'Binaire Codex vérifié introuvable.\n')
    scratch = ROOT/'coding_jobs'
    scratch.mkdir(exist_ok=True)
    if scratch.resolve() != scratch or scratch.is_symlink() or scratch.is_junction():
        parser.exit(1,'Dossier de test non autorisé.\n')
    user_config = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'config.toml'

    def fingerprint():
        return sha256(user_config.read_bytes()).digest() if user_config.is_file() else None

    initial = fingerprint() if opts.installed else None
    with tempfile.TemporaryDirectory(prefix='mcp-preflight-',dir=scratch) as folder:
        result = fixtures(exe,Path(folder))
        if opts.installed:
            result['installed'] = check(exe,Path(folder)/'stage')
            result['installed']['user_config_unchanged'] = fingerprint() == initial
            if not result['installed']['user_config_unchanged']:
                raise ValueError('La configuration utilisateur a changé pendant le prévol.')
    print(json.dumps(result,indent=2))


if __name__ == '__main__':
    main()
