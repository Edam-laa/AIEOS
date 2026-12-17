"""Exercise the isolated MCP gateway with SDK and Codex clients, without inference."""
import argparse
import asyncio
from datetime import timedelta
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aieos_codex_binary import resolve_codex, verified
from aieos_codex_session import restricted_flags
from aieos_conversations import Conversations
from aieos_memory import ProjectMemory
from codex_quota import app_server


def workspace(folder):
    project, other = (folder/name for name in ('paper','cedar'))
    git_env = {k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    for root in (project,other):
        root.mkdir()
        subprocess.run(['git','-c','init.templateDir=','init','-q'],cwd=root,env=git_env,check=True,capture_output=True)
    (project/'.gitignore').write_text('discard.py\n',encoding='utf-8')
    (project/'discard.py').write_text('def settle_invoice(): return "IGNORED_SENTINEL"\n',encoding='utf-8')
    (project/'payments.py').write_text('# padding\n'*1200+'def settle_invoice(amount):\n    return amount\n',encoding='utf-8')
    (other/'outside.py').write_text('def settle_invoice(): return "FOREIGN_FILE_SENTINEL"\n',encoding='utf-8')
    registry, database = folder/'projects.json',folder/'conversations.sqlite3'
    registry.write_text(json.dumps({'Paper':str(project),'Cedar':str(other)}),encoding='utf-8')
    memory = ProjectMemory(Conversations(database))

    def remember(name,root,body,**fields):
        return memory.save(name,root,dict(topic='retention invoice',body=body,category='semantic',
                           evidence='verified',source='synthetic receipt',confirmed=True,**fields))

    old = remember('Paper',project,'Invoice retention is 90 days.')
    active = remember('Paper',project,'Invoice retention is 20 days.',replace=old)
    foreign = remember('Cedar',other,'Invoice retention is 999 days.')
    return project,[str(ROOT/'aieos_mcp.py'),'--project','Paper','--root',str(project),
                    '--registry',str(registry),'--memory-db',str(database),
                    '--allow-memory-id',str(old),'--allow-memory-id',str(active),'--allow-memory-id',str(foreign)]


async def sdk_client(args):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    def payload(result):
        if result.isError:
            raise AssertionError('Le serveur a refusé la fixture locale.')
        if result.structuredContent is not None:
            return result.structuredContent
        return json.loads(result.content[0].text)

    async with stdio_client(StdioServerParameters(command=sys.executable,args=args)) as (read,write):
        async with ClientSession(read,write,read_timeout_seconds=timedelta(seconds=12)) as session:
            info = await session.initialize()
            tools = sorted(row.name for row in (await session.list_tools()).tools)
            assert tools == ['recall','search_code']
            code = await session.call_tool('search_code',{'query':'settle_invoice'})
            excerpts = payload(code)['excerpts']
            assert len(excerpts)==1 and excerpts[0]['path']=='payments.py' and excerpts[0]['match_line']==1201
            note = await session.call_tool('recall',{'query':'invoice retention'})
            rows = payload(note)['memories']
            assert len(rows)==1 and '20 days' in rows[0]['body']
            denied = await session.call_tool('recall',{'query':'','limit':100})
            assert denied.isError
            return {'tools':tools,'protocol':info.protocolVersion,'match_line':1201,'active_notes':1}


def codex_client(folder, project, args):
    executable = resolve_codex()
    if not executable:
        raise ValueError('Binaire Codex vérifié introuvable.')
    binary = Path(executable).stat()
    home = folder/'isolated-codex'
    home.mkdir()
    config = ('model_provider="offline_probe"\n[model_providers.offline_probe]\n'
              'name="Loopback only"\nbase_url="http://127.0.0.1:1/v1"\nwire_api="responses"\n'
              '[mcp_servers.aieos_fixture]\ncommand='+json.dumps(sys.executable)+'\nargs='+json.dumps(args)+'\n')
    (home/'config.toml').write_text(config,encoding='utf-8')
    with patch.dict('os.environ',{'CODEX_HOME':str(home),'CODEX_SQLITE_HOME':str(home)}):
        with app_server([executable,*restricted_flags(shell=False),'app-server'],25,
                        cwd=project,experimental=True) as (send,response,_):
            send({'id':1,'method':'mcpServerStatus/list','params':{'limit':5}})
            states = response(1)['data']
            assert len(states)==1 and states[0]['name']=='aieos_fixture'
            advertised = states[0]['tools']
            names = sorted(advertised if isinstance(advertised,dict) else (tool['name'] for tool in advertised))
            assert names==['recall','search_code']
    return {'version':verified(executable,binary.st_mtime_ns,binary.st_size),'tools':names,'model_turns':0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--codex',action='store_true',help='Also enumerate tools via isolated native App Server')
    opts = parser.parse_args()
    jobs = ROOT/'coding_jobs'
    jobs.mkdir(exist_ok=True)
    if jobs.resolve()!=jobs or jobs.is_junction():
        parser.exit(1,'Zone de test refusée.\n')
    with TemporaryDirectory(prefix='aieos-mcp-test-',dir=jobs) as folder:
        root,args = workspace(Path(folder))
        start = perf_counter()
        result = {'sdk':version('mcp'),'local_client':asyncio.run(sdk_client(args)),
                  'local_client_seconds':round(perf_counter()-start,3),'cloud_calls':0}
        print(json.dumps(result),flush=True)
        if opts.codex:
            print(json.dumps({'codex':codex_client(Path(folder),root,args)}),flush=True)


if __name__ == '__main__':
    main()
