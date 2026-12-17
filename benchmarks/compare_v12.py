"""Prepare or score three paired arms. This program never runs an engine."""
import argparse
import json
import math
from pathlib import Path

from pair_score import PAIRED_METRICS, pilot_manifest, summary

BASELINE = '81578528f40e962159210500f5bbdcf9ec8cff9f'
ARMS = ('codex_only','codex_with_aieos_mcp','aieos_hybrid')


def manifest():
    pilot = pilot_manifest()
    result = {'baseline':BASELINE,'arms':list(ARMS),'cases':pilot['cases'],
              'protocol':[
                  'Utiliser trois copies indépendantes des mêmes sources et oracles.',
                  'Pour chaque cas, garder le même modèle Codex et le même effort quand Codex intervient.',
                  'Mesurer le succès sur les preuves et tests indépendants. Conserver aussi les échecs.',
                  'Séparer les conditions à froid et à chaud dans des fichiers distincts.',
                  'Relever les quotas par fenêtre, sans les convertir depuis les tokens.',
              ]}
    templates = pilot['result_template']['passes']['pilot']
    result['templates'] = []
    for arm in ARMS:
        rows = {name:{**row,'codex_model':None,'codex_effort':None,'mcp_calls':None} for name,row in templates.items()}
        result['templates'].append({'arm':arm,'condition':'warm','baseline':BASELINE,'rows':rows})
    return result


def compare(arms):
    if len(arms)!=len(ARMS) or {r.get('arm') for r in arms}!=set(ARMS):
        raise ValueError('Les trois bras distincts sont requis.')
    first = arms[0]
    expected = set(first.get('rows',{}))
    condition = first.get('condition')
    if not expected or condition not in ('cold','warm'):
        raise ValueError('Cas et condition thermique non renseignés.')
    observed_models = {}
    for arm in arms:
        rows = arm['rows']
        if set(rows)!=expected or arm.get('condition')!=condition or arm.get('baseline')!=BASELINE:
            raise ValueError('Les cas, la base et la condition doivent correspondre.')
        for case,row in rows.items():
            if type(row.get('passed')) is not bool or not str(row.get('evidence') or '').strip():
                raise ValueError('Verdict et preuve requis pour chaque tâche.')
            for key in ('seconds',*PAIRED_METRICS,'mcp_calls'):
                value = row[key]
                if value is None and key!='seconds':
                    continue
                if type(value) not in (float,int) or not math.isfinite(value) or value<0:
                    raise ValueError('Mesure invalide : '+key)
            if row['cloud_turns']:
                pair = row.get('codex_model'),row.get('codex_effort')
                if (not all(pair) or observed_models.setdefault(case,pair)!=pair):
                    raise ValueError('Modèle et effort Codex doivent correspondre sur chaque cas partagé.')
            if row['cloud_input_tokens'] is not None and row['cloud_cached_input_tokens'] is not None:
                if row['cloud_cached_input_tokens']>row['cloud_input_tokens']:
                    raise ValueError('Entrée en cache supérieure à l’entrée observée.')
    metrics = {}
    for arm in arms:
        rows = list(arm['rows'].values())
        aggregate = summary(rows)
        incoming,outgoing = aggregate['cloud_input_tokens'],aggregate['cloud_output_tokens']
        aggregate['cloud_tokens_per_success'] = ((incoming+outgoing)/aggregate['passed'] if aggregate['passed']
                                                  and incoming is not None and outgoing is not None else None)
        for key in ('local_calls','local_input_tokens','local_output_tokens','peak_ram_mib',
                    'peak_vram_mib','mcp_calls','regressions_detected','hallucinations_detected'):
            values = [row[key] for row in rows]
            aggregate[key] = (None if any(v is None for v in values) else
                              max(values) if key.startswith('peak_') else sum(values))
        aggregate['failed_cases'] = [name for name,row in arm['rows'].items() if not row['passed']]
        metrics[arm['arm']] = aggregate
    return {'condition':condition,'baseline':BASELINE,'arms':metrics}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compare',nargs=3,type=Path,help='Three completed JSON result files')
    args = parser.parse_args()
    value = compare([json.loads(path.read_text(encoding='utf-8-sig')) for path in args.compare]) if args.compare else manifest()
    print(json.dumps(value,ensure_ascii=True,indent=2))
