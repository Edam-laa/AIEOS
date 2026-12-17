"""Dependency-free experiments, not implementations of Semantic Router or Aider."""
import ast
from collections import Counter
import json
import math
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import os
import sys

from agent_cases import materialize

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aieos_attachments import cloud_check, project_files, snapshot
from aieos_orchestrator import context_inventory, edit_requested, intent_for, named_context, normalized_prompt, search_terms


PROTOTYPES = {
    "general": ("Salut présente tes capacités", "Explique-moi une notion technique", "What is machine learning",
                "Hi how can you help", "Compare two general concepts", "Quel est le principe du RAG"),
    "project": ("Recherche les fonctions dans mon projet", "Explique module.py", "Explore current repository",
                "Read and understand the code in my project", "Inspecte ce dépôt", "Where is this implemented in our repo"),
    "deterministic": ("Lis la première ligne de main.py", "Count rows in data.csv", "git status",
                      "Compare a.py et b.py", "Read first line of README.md", 'Cherche "router" dans mon projet'),
    "edit": ("Corrige module.py sur une copie protégée", "Fix billing.py on a protected copy",
             "Modifie la fonction de mon projet", "Implement a repair in this repository"),
    "complex": ("Audit de la sécurité de mon projet", "Analyse l’architecture complexe du dépôt",
                "Analyze this architecture", "Review this project architecture"),
    "clarify": ("Analyse une architecture complexe", "Analyze a complex architecture",
                "Corrige un bug sur une copie protégée", "Fix a bug on a protected copy"),
}

HOLDOUT = (
    ("general","Bonjour, que peux-tu faire pour moi ?"), ("general","What can you do for me?"),
    ("general","Quelle est la différence entre RAG et fine-tuning ?"), ("general","Explain vector databases"),
    ("general","Comment organiser un projet Python ?"), ("general","What is an import in a Python program?"),
    ("general","Donne-moi un exemple de classement binaire"), ("general","Define a dependency injection container"),
    ("general","Peux-tu corriger mon français ?"), ("general","Compare logistic regression and decision trees"),
    ("project","Recherche les fonctions responsables du routage dans mon projet."),
    ("project","Explain the role of service.py"), ("project","Inspecte les modules de notre dépôt"),
    ("project","Find the checkout entry point in our repository"), ("project","Explique le rôle de aieos_graph.py"),
    ("project","Locate the price calculation in my codebase"),
    ("deterministic","Renvoie la première ligne de service.py"), ("deterministic","show the first line of service.py"),
    ("deterministic","Compte les lignes de data.csv"), ("deterministic","count the rows in prices.csv"),
    ("deterministic","exécute git status"), ("deterministic","Compare pricing.py and service.py"),
    ("edit","Peux-tu corriger pricing.py sur une copie protégée ?"), ("edit","Fix checkout.py on a protected copy"),
    ("edit","Corrige le défaut dans le module checkout"), ("edit","Modify service.py so it validates quantity"),
    ("complex","Évalue les risques de cette architecture."), ("complex","Analyze this architecture and assess its risks"),
    ("complex","Audite la sécurité de notre projet"), ("complex","Review the architecture of my project"),
    ("clarify","Corrige un bug simple sur une copie protégée."),
    ("clarify","Analyse une architecture complexe."), ("clarify","Analyze a complex software architecture."),
    ("clarify","Fix a simple bug on a protected copy."),
)


def vector(text):
    text = " ".join(normalized_prompt(text).split())
    return Counter(text[i:i+3] for i in range(len(text)-2))


def similarity(left, right):
    dot = sum(value * right.get(key,0) for key,value in left.items())
    return dot / (math.sqrt(sum(x*x for x in left.values()) * sum(x*x for x in right.values())) or 1)


def routing():
    labels = {key:"general" for key in ("conversation","greeting","knowledge","capabilities")}
    labels.update(project_search="project",local_edit="edit",clarify_edit="clarify",clarify_project="clarify")
    refs = [(category, vector(text)) for category,prompts in PROTOTYPES.items() for text in prompts]
    def current(text):
        result = intent_for({"prompt":text},[])
        if result=="project" and edit_requested(text):
            return "edit"
        return labels.get(result,result)
    def sparse(text):
        x = vector(text)
        score, label = max((similarity(x, ref), category) for category,ref in refs)
        return label if score >= .18 else "general"
    output = {}
    for name, picker in (("aieos",current),("sparse_proxy",sparse)):
        rows, durations = [], []
        for expected,prompt in HOLDOUT:
            before = time.perf_counter_ns()
            actual = picker(prompt)
            durations.append((time.perf_counter_ns()-before)/1000)
            rows.append({"prompt":prompt,"expected":expected,"actual":actual})
        output[name] = {"n":len(rows),"correct":sum(r["expected"]==r["actual"] for r in rows),
                        "false_general_exploration":sum(r["expected"]=="general" and r["actual"] not in ("general","clarify")
                                                        for r in rows),
                        "median_us":round(statistics.median(durations),1),
                        "errors":[r for r in rows if r["expected"]!=r["actual"]]}
    return output


def symbols_and_imports(folder):
    """Minimal AST inputs for a graph-ranking proxy. Reuse AIEOS exclusions."""
    entries = {}
    for name in context_inventory(folder):
        if not name.endswith(".py"):
            continue
        try:
            raw = snapshot(project_files(folder,[name]).files[name],100000)
            cloud_check(raw,name)
            tree = ast.parse(raw)
        except (KeyError, OSError, ValueError, SyntaxError):
            continue
        names = (n.name for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.ClassDef)))
        imports = [x.name.split(".")[0] for n in ast.walk(tree) if isinstance(n,ast.Import) for x in n.names]
        imports += [n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n,ast.ImportFrom) and n.module]
        entries[name] = (search_terms(" ".join(names)), {i+".py" for i in imports})
    return entries


def rank_graph(entries, query):
    words = search_terms(query)
    relevance = {name:1+3*len(words & (symbols | search_terms(Path(name).stem))) for name,(symbols,_) in entries.items()}
    total = sum(relevance.values())
    teleport = {name:x/total for name,x in relevance.items()}
    ranks = teleport.copy()
    for _ in range(15):
        updated = {name:.25*p for name,p in teleport.items()}
        for name,score in ranks.items():
            outgoing = entries[name][1] & entries.keys()
            targets = {key:1/len(outgoing) for key in outgoing} if outgoing else teleport
            for dest,weight in targets.items():
                updated[dest] += .75*score*weight
        ranks = updated
    return sorted(ranks,key=lambda name:(-ranks[name],name))


def contexts(nested=False):
    queries = (
        ("Où est la fonction compute_total ?",{"pricing.py"}),
        ("Quelles dépendances utilise checkout ?",{"service.py","pricing.py"}),
        ("Quelle fonction présente le montant formaté ?",{"formatting.py"}),
        ("Analyse architecture import service pricing",{"service.py","pricing.py"}),
        ("Where does display_amount convert a value to text?",{"formatting.py"}),
        ("Identifier la vérification test_product",{"test_pricing.py"}),
    )
    with tempfile.TemporaryDirectory(prefix="aieos-context-") as folder:
        root = Path(folder)/"fixture"
        materialize(root)
        if nested:
            (root/"catalogue").mkdir()
            (root/"catalogue"/"__init__.py").write_text("", encoding="utf-8")
            (root/"catalogue"/"rates.py").write_text("def quote_kwh(units): return units * 4\n", encoding="utf-8")
            (root/"catalogue"/"invoice.py").write_text(
                "from .rates import quote_kwh\n\ndef issue_invoice(units): return quote_kwh(units)\n", encoding="utf-8")
            (root/"billing.py").write_text(
                "from catalogue.invoice import issue_invoice\n\ndef bill_household(units): return issue_invoice(units)\n",
                encoding="utf-8")
            queries = (
                ("Trouve quote_kwh et son calcul", {"catalogue/rates.py"}),
                ("Explique les dépendances de issue_invoice", {"catalogue/invoice.py","catalogue/rates.py"}),
                ("Follow bill_household from billing through the invoice to the tariff",
                 {"billing.py","catalogue/invoice.py","catalogue/rates.py"}),
            )
        (root/"glossary.py").write_text("# compute_total checkout display_amount test_product\n",encoding="utf-8")
        (root/"internal.py").write_text("def compute_total(): pass\n",encoding="utf-8")
        (root/".gitignore").write_text("internal.py\n",encoding="utf-8")
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith("GIT_")}
        subprocess.run(["git","-c","init.templateDir=","init","-q"],cwd=root,env=env,check=True)
        start = time.perf_counter()
        graph = symbols_and_imports(root)
        build_ms = (time.perf_counter()-start)*1000
        assert "internal.py" not in graph
        rows = []
        for prompt,expected in queries:
            item = {"prompt":prompt,"expected":sorted(expected)}
            for name, selector in (("aieos",lambda: named_context(root,prompt)),("graph_proxy",lambda: rank_graph(graph,prompt))):
                start = time.perf_counter()
                found = selector()[:3]
                assert "internal.py" not in found
                matches = len(set(found)&expected)
                item[name] = {"files":found,"recall_at_3":matches/len(expected),"precision_at_3":matches/3,
                              "source_bytes":sum((root/name).stat().st_size for name in found),
                              "ms":round((time.perf_counter()-start)*1000,2)}
            rows.append(item)
    return {"graph_build_ms":round(build_ms,2),"rows":rows,
            "mean_recall_at_3":{name:statistics.mean(r[name]["recall_at_3"] for r in rows)
                                for name in ("aieos","graph_proxy")},
            "mean_precision_at_3":{name:statistics.mean(r[name]["precision_at_3"] for r in rows)
                                   for name in ("aieos","graph_proxy")}}


if __name__ == "__main__":
    print(json.dumps({"routing":routing(),"flat":contexts(),"nested":contexts(nested=True)},ensure_ascii=True,indent=2))
