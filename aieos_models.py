"""Read-only provider discovery and recommendations. No inference."""
import json
import re

from aieos import DEFAULT_MODEL, request
from aieos_graph import admission
from codex_quota import read_models, read_quota

NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,199}')


def ollama(path, body=None):
    return request('/api/'+path, body, timeout=3)


def discover(*, local=True, codex=True):
    result = {'local': [], 'codex': [], 'errors': []}
    if local:
        discover_local(result)
    if codex:
        discover_codex(result)
    return result


def discover_local(result):
    try:
        for entry in ollama('tags')['models']:
            name = entry.get('name') or entry.get('model')
            if (not isinstance(name, str) or not NAME.fullmatch(name)
                    or name.lower().endswith((':cloud', '-cloud')) or entry.get('remote_host') or entry.get('remote_model')):
                continue
            try:
                info = ollama('show', {'model': name})
                if info.get('remote_host') or info.get('remote_model'):
                    continue
                caps = info.get('capabilities') or []
                embedding_only = 'embedding' in caps and 'completion' not in caps
                if embedding_only:
                    caps = ['embedding']
                efforts = []
                if 'thinking' in caps:
                    efforts = ['low','medium','high'] if name.startswith('gpt-oss') else ['off','on']
                limits = [v for k, v in (info.get('model_info') or {}).items()
                          if k.endswith('.context_length') and type(v) is int and v > 0]
                size = entry.get('size')
                result['local'].append(dict(model=name, efforts=efforts, tools='tools' in caps, embedding='embedding' in caps,
                                            reasoning='thinking' in caps,
                                            vision='vision' in caps, completion='completion' in caps or 'tools' in caps or 'vision' in caps,
                                            context=min(limits, default=None), digest=entry.get('digest'),
                                            size=size if type(size) is int and size > 0 else 0))
            except (OSError, ValueError, AttributeError, TypeError):
                result['errors'].append('Capacités inconnues pour '+name)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        result['errors'].append('Ollama indisponible')


def discover_codex(result):
    try:
        for entry in read_models(timeout=10):
            name = entry.get('model') or entry.get('id')
            if entry.get('hidden') or not isinstance(name, str) or not NAME.fullmatch(name):
                continue
            efforts = [x['reasoningEffort'] for x in entry.get('supportedReasoningEfforts', [])
                       if isinstance(x, dict) and isinstance(x.get('reasoningEffort'), str)]
            result['codex'].append(dict(model=name, efforts=efforts, default=entry.get('isDefault'),
                                        preferred=entry.get('defaultReasoningEffort'),
                                        vision='image' in (entry.get('inputModalities') or []),
                                        completion='text' in (entry.get('inputModalities') or ['text']),
                                        reasoning=bool(efforts),
                                        tools=entry.get('supportsTools') if type(entry.get('supportsTools')) is bool else None,
                                        context=entry.get('contextWindow')))
    except (RuntimeError, OSError, ValueError, KeyError, TypeError, AttributeError):
        result['errors'].append('Catalogue Codex indisponible')


def recommend(body, catalog):
    prompt = body['prompt'].strip()
    files = body.get('files', [])
    if not prompt:
        raise ValueError('Décris la mission avant de demander une recommandation.')
    complex_task = len(prompt)>800 or len(files)>1 or re.search(
        r'architect|refactor|debug|débog|implément|implement|sécurité|migration|corrig|audit', prompt, re.I)
    local = [m for m in catalog['local'] if m['tools'] and len(prompt)<=2000]
    reason = 'Traitement local en lecture seule'
    if len(files)==1 and '/' not in files[0] and catalog['codex'] and (complex_task or not local):
        try:
            decision = admission(read_quota(timeout=10), float(body.get('estimate', 0)))
        except (RuntimeError, OSError, ValueError, TypeError):
            decision = {'status':'quota_unknown'}
        if decision['status']=='candidate_only':
            m = max(catalog['codex'], key=lambda x: bool(x['default']))
            effort = 'high' if complex_task else 'low'
            if effort not in m['efforts']:
                effort = m['preferred'] if m['preferred'] in m['efforts'] else ''
            return dict(mode='codex', model=m['model'], effort=effort,
                        reason='Analyse en lecture seule · quota compatible · confirmation requise')
        reason += ' · Codex exclu ('+decision['status']+')'
    if local:
        m = max(local, key=lambda x: (x['model']==DEFAULT_MODEL, x['size'] if complex_task else -x['size']))
        levels = m['efforts']
        return dict(mode='local', model=m['model'], effort=(levels[-1 if complex_task else 0] if levels else ''),
                    reason=reason)
    raise ValueError('Aucun moteur compatible avec ce contexte et les quotas disponibles.')


def options(mode, model, effort, catalog):
    if not model and not effort:
        return []
    engine = 'codex' if mode=='coding' else mode
    if engine not in ('local', 'codex'):
        raise ValueError('Mode incompatible avec la sélection')
    for item in catalog[engine]:
        if item['model']==model and (engine!='local' or item['tools']):
            if not effort or effort in item['efforts']:
                return ['--model', model] + (['--effort', effort] if effort else [])
    raise ValueError('Modèle ou effort indisponible. Actualise le catalogue.')


def codex_flags(model, effort):
    if model and not NAME.fullmatch(model):
        raise ValueError('Invalid model')
    if effort and (not model or not re.fullmatch('[a-z0-9_-]+', effort)):
        raise ValueError('Invalid effort')
    return (['--model', model] if model else []) + (['-c', 'model_reasoning_effort='+json.dumps(effort)] if effort else [])
