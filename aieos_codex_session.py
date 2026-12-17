"""Codex App Server turns with explicit inputs and no execution environment."""
import json
import os
from functools import lru_cache
from pathlib import Path
import subprocess
import tempfile
import time
import uuid

from aieos_attachments import cloud_check, fingerprint, snapshot
from codex_quota import app_server, QuotaProbeError

DISABLED_FEATURES = ('apps', 'plugins', 'hooks', 'multi_agent', 'multi_agent_v2',
                     'skill_mcp_dependency_install', 'request_permissions_tool')


def restricted_flags(*, shell=True):
    features = DISABLED_FEATURES + (() if shell else ('shell_tool', 'shell_snapshot'))
    flags = [part for name in features for part in ('-c', f'features.{name}=false')]
    return flags + ['-c','web_search="disabled"', '-c','project_doc_max_bytes=0',
                    '-c','shell_environment_policy.ignore_default_excludes=false']


def mcp_inventory(executable, root, flags=()):
    """Read effective config before creating a thread. MCP list can perform OAuth discovery."""
    try:
        args = [executable,*restricted_flags(shell=False),*flags,'app-server']
        with app_server(args,15,cwd=root,experimental=True) as (send,response,_):
            send({'id':1,'method':'config/read','params':{'cwd':str(root),'includeLayers':False}})
            items = response(1)['config'].get('mcp_servers',{})
        if not isinstance(items,dict):
            raise ValueError
        servers = {}
        for name,item in items.items():
            enabled = item['enabled']
            command, url = item.get('command'), item.get('url')
            if (not isinstance(name,str) or not name or type(enabled) is not bool
                    or bool(command) == bool(url)
                    or not isinstance(command or url,str)):
                raise ValueError
            servers[name] = (enabled, 'stdio' if command else 'streamable_http')
        return servers
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError, AttributeError, QuotaProbeError):
        raise ValueError('Le prévol MCP n’a pas pu lire la configuration effective de Codex.') from None


def disabled_mcp_flags(executable, root):
    servers = mcp_inventory(executable,root)
    # The exec transport ignores the user layer and must parse each definition on its own.
    # Preserve only the transport type, using inert values supplied by AIEOS.
    inert = {'stdio':'command="aieos-disabled-mcp"',
             'streamable_http':'url="http://127.0.0.1:1/aieos-disabled-mcp"'}
    entries = ','.join(f'{json.dumps(name,ensure_ascii=False)}={{enabled=false,{inert[kind]}}}'
                       for name,(_,kind) in sorted(servers.items()))
    flags = ['-c','mcp_servers={'+entries+'}']
    effective = mcp_inventory(executable,root,flags)
    if effective != {name:(False,kind) for name,(_,kind) in servers.items()}:
        raise ValueError('Le prévol MCP ne confirme pas la désactivation de tous les serveurs.')
    return flags


def safe_codex_stderr(stderr):
    if stderr and any(word in stderr.lower() for word in ('config.toml','mcp_servers','invalid transport')):
        return 'Codex a signalé une erreur de configuration. Le diagnostic brut reste masqué.'
    return stderr


def instruction_scope():
    """Codex always reads the first non-empty global instruction file."""
    home = Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').resolve()
    for name in ('AGENTS.override.md','AGENTS.md'):
        path = home / name
        if path.exists():
            raw = snapshot(path, limit=256 * 1024)
            if raw.decode('utf-8-sig').strip():
                cloud_check(raw, name)
                return {str(path):fingerprint(raw)}
    return {}


def verify_instructions(approved, reported=None):
    if instruction_scope() != approved:
        raise ValueError('Les instructions globales Codex ont changé. Soumettez à nouveau la demande.')
    if reported is not None:
        allowed = {Path(name).resolve() for name in approved}
        if not {Path(name).resolve() for name in reported} <= allowed:
            raise ValueError('Codex a chargé un fichier d’instructions hors du périmètre approuvé.')


@lru_cache(maxsize=4)
def supports_no_environment(executable, _mtime):
    """Fail closed if an older executable would ignore the environments field."""
    with tempfile.TemporaryDirectory() as folder:
        proc = subprocess.run([executable,'app-server','generate-json-schema','--out',folder,'--experimental'],
                              capture_output=True,timeout=20,check=False)
        if proc.returncode:
            return False
        for name in ('ThreadStartParams.json','TurnStartParams.json'):
            path = next(Path(folder).rglob(name), None)
            if not path:
                return False
            schema = json.loads(path.read_text(encoding='utf-8'))
            field = schema.get('properties', {}).get('environments', {})
            if 'array' not in field.get('type', []) or 'Empty disables environment access' not in field.get('description', ''):
                return False
    return True


def metadata_guard(config):
    values = config['config']
    servers = values.get('mcp_servers', {})
    if (not isinstance(servers,dict)
            or any(not isinstance(server,dict) or server.get('enabled') is not False for server in servers.values())):
        raise ValueError('Des serveurs MCP restent actifs dans la configuration effective.')
    features = values.get('features') or {}
    required = ('apps','plugins','hooks','multi_agent','multi_agent_v2','shell_tool')
    if any(features.get(name) is not False for name in required) or values.get('web_search') != 'disabled':
        raise ValueError('La configuration effective ne confirme pas le périmètre sans outils.')


def text_session(executable, stage, prompt, model, effort, images, resume, emit, *, instructions=None,
                 interrupt=None):
    """Send approved data as inputs. Scripts and filesystem tools have no environment."""
    result = {'status':'blocked', 'cloud_execution_attempted':False, 'transport':'app_server'}
    try:
        if not supports_no_environment(executable, Path(executable).stat().st_mtime_ns):
            raise ValueError('Cette version de Codex ne confirme pas la désactivation de l’environnement.')
        args = [executable,*restricted_flags(shell=False),*disabled_mcp_flags(executable,stage),
                '-c','model_provider="openai"','app-server']
        stage = str(Path(stage).resolve())
        with app_server(args,300,cwd=stage,experimental=True) as (send,response,receive):
            send({'id':1,'method':'config/read','params':{'cwd':stage,'includeLayers':False}})
            metadata_guard(response(1))
            params = {'cwd':stage,'approvalPolicy':'never','sandbox':'read-only','modelProvider':'openai',
                      'useSearchMcp':False}
            if model:
                params['model'] = model
            if resume:
                params.update(threadId=str(uuid.UUID(resume)), excludeTurns=True)
                method = 'thread/resume'
            else:
                params.update(environments=[], dynamicTools=[], selectedCapabilityRoots=[], serviceName='aieos')
                method = 'thread/start'
            send({'id':2,'method':method,'params':params})
            info = response(2)
            policy = info.get('sandbox')
            sandbox = policy.get('type') if isinstance(policy, dict) else policy
            if (sandbox not in ('readOnly','read-only') or info.get('approvalPolicy') != 'never'
                    or info.get('modelProvider') != 'openai'
                    or not info.get('cwd') or Path(info['cwd']).resolve() != Path(stage)):
                raise ValueError('Le serveur Codex n’a pas confirmé les réglages de la session.')
            verify_instructions(instructions or {}, info.get('instructionSources') or [])
            thread_id = str(uuid.UUID(info['thread']['id']))
            result.update(thread_id=thread_id, model=info.get('model'))
            emit('codex_line', json.dumps({'type':'thread.started','thread_id':thread_id}))
            inputs = [{'type':'text','text':prompt}]
            inputs.extend({'type':'localImage','path':str(p)} for p in images)
            turn = {'threadId':thread_id, 'input':inputs, 'cwd':stage,'environments':[],
                    'approvalPolicy':'never','sandboxPolicy':{'type':'readOnly'}}
            if effort:
                turn['effort'] = effort
            result['cloud_execution_attempted'] = True
            send({'id':3,'method':'turn/start','params':turn})
            pending = []
            accepted = response(3, pending.append) or {}
            turn_id = (accepted.get('turn') or {}).get('id')
            if interrupt and isinstance(turn_id, str) and turn_id:
                def stop():
                    try:
                        send({'id':4, 'method':'turn/interrupt', 'params':{'threadId':thread_id, 'turnId':turn_id}})
                    except QuotaProbeError as exc:
                        raise ValueError('Le canal Codex a fermé avant la demande d’arrêt.') from exc

                interrupt(stop)
            deltas = {}
            last_emit = None
            emit('Périmètre Codex', {'status':'accepted','reason':'Tour accepté sans environnement d’exécution'})
            while True:
                message = pending.pop(0) if pending else receive()
                if message.get('id') == 4 and message.get('error'):
                    if interrupt:
                        interrupt(None)
                    emit('Arrêt refusé', {'reason':'Codex a refusé la demande d’arrêt.'})
                name = message.get('method')
                data = message.get('params') or {}
                if data.get('threadId') != thread_id:
                    continue
                if turn_id and data.get('turnId') and data['turnId'] != turn_id:
                    continue
                if name == 'item/agentMessage/delta':
                    delta, item_id = data.get('delta'), data.get('itemId')
                    if isinstance(delta, str) and isinstance(item_id, str):
                        deltas[item_id] = deltas.get(item_id, '') + delta
                        if last_emit is None or time.monotonic() - last_emit >= .2 or len(deltas[item_id]) >= 1024:
                            for key, chunk in deltas.items():
                                emit('codex_line', json.dumps({'type':'item.agent_message.delta','item_id':key,'delta':chunk}))
                            deltas.clear()
                            last_emit = time.monotonic()
                if name == 'item/completed':
                    item = data['item']
                    if item['type'] == 'agentMessage':
                        result['answer'] = item.get('text')
                        deltas.pop(item.get('id'), None)
                        emit('codex_line', json.dumps({'type':'item.completed',
                             'item':{'type':'agent_message','id':item.get('id'),'text':item.get('text')}}))
                    if item['type'] in {'commandExecution','fileChange','mcpToolCall','webSearch',
                                        'collabAgentToolCall','dynamicToolCall'}:
                        raise ValueError('Le serveur a signalé un outil inattendu dans le tour sans environnement.')
                elif name == 'thread/tokenUsage/updated':
                    last = data['tokenUsage']['last']
                    keys = {'inputTokens':'input_tokens','outputTokens':'output_tokens',
                            'cachedInputTokens':'cached_input_tokens','reasoningOutputTokens':'reasoning_output_tokens'}
                    usage = {target:last[key] for key,target in keys.items() if type(last.get(key)) is int}
                    if usage and usage != result.get('usage'):
                        result['usage'] = usage
                        emit('Tokens observés',{'reason':'Codex',**usage})
                elif name == 'turn/completed':
                    if turn_id and data['turn'].get('id') != turn_id:
                        continue
                    if data['turn']['status'] == 'interrupted':
                        for key, chunk in deltas.items():
                            emit('codex_line', json.dumps({'type':'item.agent_message.delta','item_id':key,'delta':chunk}))
                        return dict(result, status='interrupted', reason='Interruption confirmée par Codex.')
                    if data['turn']['status'] != 'completed' or not result.get('answer'):
                        raise ValueError('Le tour Codex s’est terminé sans réponse exploitable.')
                    return dict(result,status='completed_unverified')
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.TimeoutExpired, QuotaProbeError) as exc:
        return dict(result,status='needs_review' if result['cloud_execution_attempted'] else 'blocked',
                    reason=str(exc) if isinstance(exc,(ValueError,QuotaProbeError)) else type(exc).__name__)
    finally:
        if interrupt:
            interrupt(None)
