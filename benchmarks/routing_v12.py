"""Held-out project-scope benchmark. Default mode makes no model calls."""
import argparse
from collections import Counter
from importlib.util import module_from_spec, spec_from_loader
import json
from math import sqrt
from pathlib import Path
from statistics import mean, median
import subprocess
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from aieos_orchestrator import intent_for, intent_label, normalized_prompt, scope_limits

BASE = '81578528f40e962159210500f5bbdcf9ec8cff9f'
REVIEW = [
    ('project','Y a-t-il des failles dans mon backend ?'),
    ('project','Écris des tests pour le service de paiement.'),
    ('project','Pourquoi mon API FastAPI renvoie une erreur 500 ?'),
    ('project','Mon application est-elle utilisable hors ligne avec un service worker ?'),
]
DEVELOPMENT = {
    'general': ['Résume cette idée en une phrase','Quelle différence entre Docker et une VM ?',
                'What is a message queue?', 'Explain offline storage','Write some practice questions for an interview'],
    'project': ['Inspecte notre backend', 'Pourquoi notre application crashe ?', 'Ajoute des tests à mon module',
                'Find this implementation in our repo','Show the dependency graph of the project'],
    'exact': ['git status','Compare main.py et old.py','Compte les lignes de data.csv',
              'Read the first line of app.py','Cherche "DEBUG" dans mon projet'],
    'clarify': ['Analyse une architecture microservices complexe.', 'Fix a calculation on a protected copy.',
                'Corrige quelque chose sur une copie protégée.', 'Analyze the architecture of an unspecified system.'],
}
HOLDOUT = {
    'general': [
        'À quoi sert un proxy inverse ?', 'Can you explain tree shaking?', 'Comment fonctionne un test de propriété ?',
        'Why do HTTP gateways return 502?', 'Quelles langues peux-tu comprendre ?', 'Salut',
        'Que peux-tu faire pour moi ?', 'What is an offline-first app?', 'Write a Python example of a sorted queue.',
        'Pourquoi un certificat peut-il expirer ?', 'Describe how isolation levels work.',
        'Puis-je apprendre TypeScript sans JavaScript ?', 'Explique la différence entre Vue et React.',
        'Show a general example of a switch statement.', 'What are your capabilities?',
        'Explique en français le principe de backpressure.', 'Give me feedback on my English grammar.',
        'Définis la haute disponibilité.', 'Quelle est la capitale du Chili ?', 'Bonjour, peux-tu m’aider ?',
        'How do I clear a browser cache?', 'Explain rate limiting in general.', 'Que signifie utf-8 ?',
        'What types of tests exist?', 'Explique les causes génériques d’une lenteur SQL.',
        'What makes an HTTP service easier to maintain?', 'Est-ce qu’un service worker peut fonctionner hors ligne ?',
        'Explique ce qu’est une API, sans cloud.', 'Compare event sourcing and CRUD.',
        'Fais un exemple de tableau Markdown.', 'How do MIME types work?', 'What is the purpose of a unit test?',
        'Peux-tu résumer la différence entre RAG et fine-tuning ?', 'Je prépare un entretien technique.',
        'Define dependency inversion.', 'Écris un haïku sur les pixels.', 'When should I choose SQLite?',
        'Peux-tu proposer un exercice sur les promesses ?', 'Why do generic OAuth callbacks fail?',
        'Comment générer une prévisualisation sans dépendance ?',
    ],
    'project': [
        'Notre frontend ne charge plus ses styles.', 'Why does our API reject valid JSON?',
        'Peux-tu localiser la fonction de tri de ce dépôt ?', 'La modification a-t-elle cassé mon application ?',
        'Explore le projet et trouve la page d’accueil.', 'Montre les imports de notre backend.',
        'Our worker service fails after the latest release.', 'Vérifie pourquoi mon serveur répond trop lentement.',
        'Add unit tests to our payment module.', 'Explique la classe dans server.py.',
        'Quels sont les risques de migration de notre API ?', 'Pourquoi mon pipeline est en panne ?',
        'Quels modules traitent les erreurs dans mon codebase ?', 'List the classes in our workspace.',
        'What is causing the error in my app?', 'Examine la validation des formulaires dans notre frontend.',
        'Find where we normalize dates in this repository.', 'Trace le chemin d’exécution dans launch.py.',
        'Où se trouve la configuration de notre projet ?', 'Analyse les imports de ce module sans accès au cloud.',
        'Our application crashes on startup.', 'Pourquoi mon service donne des résultats incohérents ?',
        'Audite les limites de sécurité de mon backend.', 'Explique comment ce module génère les avertissements.',
        'Show me the main entry point in our codebase.', 'Évalue l’architecture de ce dépôt.',
        'Le cache de notre API est-il invalidé lors d’une écriture ?', 'Why is my backend returning a timeout?',
        'Commente les responsabilités dans receipts.py.', 'Ajoute les tests nécessaires au module d’authentification.',
        'Does our application support offline mode?', 'Inspecte les messages d’erreur de ce workspace.',
        'Trouve les classes qui valident les entrées de mon projet.', 'Why does this repository fail to build?',
        'Quelles dépendances deviennent inutiles après le changement dans server.py ?',
        'Crée des tests d’intégration pour l’inscription.', 'Investigate why our server fails to start.',
        'Corrige sample.py sur une copie protégée.', 'Review this repository for maintainability.',
        'Que pourrait-on simplifier dans notre service ?',
    ],
    'exact': [
        'Exécute git status.', 'Renvoie la première ligne de manifest.txt.', 'Read the first line of main.py.',
        'Compare left.py et right.py.', 'Count the rows in income.csv.', 'Compte les lignes de journal.tsv.',
        'Recherche « worker » dans mon projet.', 'Find "feature_enabled" in app.py.',
        'Affiche la première ligne de index.html.', 'Show git status.', 'Lis exactement la première ligne de settings.toml.',
        'Compare stage1.py and stage2.py.',
    ],
    'clarify': [
        'Corrige un bug sur une copie protégée.', 'Analyze a complex architecture.', 'Fix a bug on a protected copy.',
        'Analyse une architecture complexe.', 'Modifie un fichier sur une copie protégée.',
        'Fix it on a staged copy.', 'Analyse l’architecture distribuée complexe.', 'Analyze the complex architecture.',
    ],
}
FOLLOWUPS = [('project','Et le fichier qui calcule réellement le total ?'),
             ('conversation','Et comment expliquerait-on cela à un novice ?'),
             ('project','Et où sont déclarées les routes associées ?'),
             ('conversation','Et au fait, comment fonctionne le DNS ?'),
             ('project','What about the code that handles refunds?'),
             ('conversation','What about a short recap of this answer?')]
CLOUD = [('Explique les risques dans notre service sans appel cloud.',True),
         ('Analyse le résultat hors ligne.',True),('Offline. Review our project.',True),
         ('Mon application est-elle utilisable hors ligne avec un service worker ?',False),
         ('What is offline caching?',False),('Do not use Codex to summarize this file.',True),
         ('Work strictly local only.',True),('Cela marche-t-il sans accès internet pour le client ?',False)]


def category(intent):
    if intent.startswith('clarify_'):
        return 'clarify'
    if intent == 'deterministic':
        return 'exact'
    if intent in ('project','complex','project_search','local_edit'):
        return 'project'
    return 'general'


def vector(value):
    value = ' '.join(normalized_prompt(value).split())
    return Counter(value[i:i + 3] for i in range(len(value) - 2))


def cosine(a,b):
    length = sqrt(sum(v*v for v in a.values()) * sum(v*v for v in b.values()))
    return sum(v*b.get(k,0) for k,v in a.items())/length if length else 0


def score(rows, classifier):
    timings, pairs = [], []
    for expected,prompt in rows:
        start = perf_counter()
        actual = classifier(prompt)
        timings.append((perf_counter()-start)*1_000_000)
        pairs.append((expected,actual))
    f1 = []
    for name in HOLDOUT:
        tp = pairs.count((name,name))
        calls = sum(actual == name for _,actual in pairs)
        size = sum(expected == name for expected,_ in pairs)
        f1.append(2*tp/(calls+size) if calls+size else 0)
    return {'n':len(rows),'accuracy':mean(a==b for a,b in pairs),'macro_f1':mean(f1),
            'general_to_project':pairs.count(('general','project')),
            'project_to_general':pairs.count(('project','general')),
            'critical_exact_misses':sum(a=='exact' and b!='exact' for a,b in pairs),
            'median_us':median(timings),'extra_calls':0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--followups',action='store_true',help='Measure six JSON classifications with installed local Ollama')
    parser.add_argument('--bge-m3',action='store_true',help='Compare nearest examples using installed local BGE-M3')
    args = parser.parse_args()
    baseline = module_from_spec(spec_from_loader('v12_routing_baseline',loader=None))
    baseline.__file__ = str(ROOT/'aieos_orchestrator.py')
    source = subprocess.check_output(['git','show',BASE+':aieos_orchestrator.py'],cwd=ROOT)
    exec(compile(source,baseline.__file__,'exec'),baseline.__dict__)
    rows = [(k,p) for k,values in HOLDOUT.items() for p in values]
    assert len(rows)==100 and not set(rows) & {(k,p) for k,values in DEVELOPMENT.items() for p in values}
    templates = [(k,vector(p)) for k,values in DEVELOPMENT.items() for p in values]
    def nearest(prompt):
        query = vector(prompt)
        return max((cosine(query,v),k) for k,v in templates)[1]

    print(json.dumps({
        'baseline':score(rows,lambda p:category(baseline.intent_for({'prompt':p},[]))),
        'deterministic':score(rows,lambda p:category(intent_for({'prompt':p},[]))),
        'trigram_proxy_not_semantic':score(rows,nearest),
        'review_examples_separate':[(category(baseline.intent_for({'prompt':p},[])),
                                      category(intent_for({'prompt':p},[])),p) for _,p in REVIEW],
        'cloud_constraint_errors':{'baseline':sum(baseline.scope_limits(p)[0]!=k for p,k in CLOUD),
                                   'current':sum(scope_limits(p)[0]!=k for p,k in CLOUD)},
    },ensure_ascii=True))
    if args.bge_m3:
        from embedding_probe import EmbeddingProbe, nearest as semantic_nearest
        try:
            embedder = EmbeddingProbe()
        except (ValueError,OSError) as exc:
            parser.error(str(exc))
        examples = [(k,p) for k,values in DEVELOPMENT.items() for p in values]
        vectors = embedder.embed([p for _,p in examples])
        answers = {}
        for start in range(0,len(rows),25):
            prompts = [p for _,p in rows[start:start+25]]
            for prompt,v in zip(prompts,embedder.embed(prompts)):
                ranking = semantic_nearest(v,enumerate(vectors),floor=-1)
                answers[prompt] = examples[ranking[0]][0]
        metrics = score(rows,answers.__getitem__)
        metrics.pop('median_us')  # Classification used batch embeddings outside the scoring loop.
        metrics.update(extra_calls=embedder.calls,embedding=embedder.metrics())
        print(json.dumps({'local_semantic':metrics}))
    if args.followups:
        from aieos_models import discover
        from aieos_local_agent import LocalProvider
        model = next((m for m in discover(codex=False)['local'] if m['model']=='nemotron-3-nano:4b'),None)
        if not model:
            parser.error('Nemotron local unavailable')
        provider=LocalProvider(model['model'],'off' if 'off' in model['efforts'] else None,num_ctx=2048,verified=True)
        from aieos_orchestrator import FOLLOWUP_CLASSIFICATION
        outcomes=[]
        for expected,prompt in FOLLOWUPS:
            start=perf_counter()
            response=provider.chat([{'role':'system','content':FOLLOWUP_CLASSIFICATION},
                                    {'role':'user','content':json.dumps({'message':prompt,
                                     'previous_request':'Explore the payment service',
                                     'previous_files':['payments.py']})}],[],predict=32)
            outcomes.append({'expected':expected,'actual':intent_label(response,model['model']),
                             'seconds':round(perf_counter()-start,3),'input_tokens':response.get('prompt_eval_count'),
                             'output_tokens':response.get('eval_count')})
        print(json.dumps({'additional_local_calls':len(outcomes),'cloud_calls':0,'followups':outcomes}))


if __name__ == '__main__':
    main()
