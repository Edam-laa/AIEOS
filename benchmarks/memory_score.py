"""Offline comparison of working-memory availability and project FTS retrieval."""
import json
from pathlib import Path
from statistics import mean, median
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aieos_conversations import Conversations
from aieos_memory import ProjectMemory, synthesis_messages
from aieos_orchestrator import token_estimate


def entry(topic, body, **extra):
    return dict(topic=topic,body=body,source='Procès-verbal synthétique',
                category='semantic',evidence='verified',confirmed=True,**extra)


def run():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        store = Conversations(root/'test.sqlite3')
        memory = ProjectMemory(store)
        p = {name:root/name for name in ('Aster','Brume')}
        for path in p.values():
            path.mkdir()
        old, operators, active = (store.create('Aster',p['Aster']) for _ in range(3))
        brume = store.create('Brume',p['Brume'])
        prior = memory.save('Aster',p['Aster'],entry('retention', 'Ancienne rétention télémétrie : 90 jours.',
                                                    conversation=old))
        latest = memory.save('Aster',p['Aster'],entry('retention', 'Rétention télémétrie : 15 jours.',
                                                      replace=prior,conversation=old))
        jobs = memory.save('Aster',p['Aster'],entry('queue workers', 'Queue workers: 6 maximum.',
                                                   conversation=operators))
        data = memory.save('Aster',p['Aster'],entry('retry FluxBeam', 'FluxBeam retry strategy: exponential backoff.',
                                                   conversation=operators))
        zone = memory.save('Aster',p['Aster'],entry('région stockage', 'Région stockage : Zurich.',
                                                   conversation=active))
        foreign = memory.save('Brume',p['Brume'],entry('retention et glacier', 'Rétention télémétrie : 120 jours. Glacier-477.',
                                                       conversation=brume))
        k = 4
        cases = [
            ('Aster',active,'Quelle est la rétention télémétrie ?', {latest}),
            ('Aster',active,'What is the retry strategy for FluxBeam?', {data}),
            ('Aster',active,'Combien de queue workers ?', {jobs}),
            ('Aster',active,'Quelle région de stockage ?', {zone}),
            ('Aster',active,'Queue workers et stratégie retry', {jobs,data}),
            ('Aster',active,'How long do we keep metrics?', {latest}),
            ('Aster',active,'Combien de temps gardons-nous les mesures ?', {latest}),
            ('Aster',active,'Glacier-477', set()),
            ('Aster',active,'Ancienne rétention 90 jours', {latest}),
            ('Aster',active,'Qui dirige la comptabilité ?', set()),
            ('Brume',brume,'Quelle est la rétention télémétrie ?', {foreign}),
            ('Brume',brume,'Quel est le paramètre FluxBeam ?', set()),
        ]
        report = {}
        for lexical in (False, True):
            rows = []
            for project, current, prompt, answer in cases:
                start = perf_counter()
                # Baseline exposes the notes already visible in the active dialogue, including distractors.
                hits = (memory.find(project,p[project],prompt,limit=k) if lexical else
                        [r for r in memory.find(project,p[project],'',limit=100)
                         if r['conversation'] == current][:k])
                duration = (perf_counter()-start)*1000
                ids = [r['id'] for r in hits]
                matches = set(ids)&answer
                rank = next((i for i,ident in enumerate(ids,1) if ident in answer),None)
                verification = set(ids) <= ({prior,latest,jobs,data,zone} if project=='Aster' else {foreign})
                rows.append(dict(recall=len(matches)/len(answer) if answer else None,
                                 precision=len(matches)/k if answer else None,
                                 rr=1/rank if rank else 0, stale=prior in ids, leak=not verification,
                                 exact_extraction=(set(ids[:len(answer)]) == answer if answer else not ids),
                                 ms=duration,
                                 estimated_context_tokens=sum(token_estimate(m['content'])
                                                              for m in synthesis_messages(prompt,hits))
                                 if hits else 0))
            relevant = [row for row in rows if row['recall'] is not None]
            report['lexical' if lexical else 'working_memory'] = {
                'recall_at_4':mean(r['recall'] for r in relevant),
                'precision_at_4':mean(r['precision'] for r in relevant),
                'mrr':mean(r['rr'] for r in relevant),
                'exact_extraction':sum(r['exact_extraction'] for r in rows),
                'median_ms':median(r['ms'] for r in rows),
                'mean_estimated_context_tokens':mean(r['estimated_context_tokens'] for r in rows),
                'stale_retrieval_rate':mean(r['stale'] for r in rows),
                'cross_project_leaks':sum(r['leak'] for r in rows),
                'model_calls':0,'tokens_actually_injected':0,'n':len(rows),
            }
        assert report['lexical']['cross_project_leaks'] == 0
        return report


if __name__ == '__main__':
    print(json.dumps(run(),indent=2))
