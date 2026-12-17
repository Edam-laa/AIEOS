"""Prepare or score a paired AIEOS vs Codex evaluation. Never calls a model."""
import argparse
import json
import math
import base64
from pathlib import Path
from statistics import median

from agent_cases import CASES, FILES


METRICS = ("cloud_turns","cloud_input_tokens","cloud_output_tokens","cloud_cached_input_tokens")
PAIRED_METRICS = (*METRICS, "local_calls", "local_input_tokens", "local_output_tokens",
                  "deterministic_operations", "hallucinations_detected", "regressions_detected",
                  "peak_ram_mib", "peak_vram_mib", "offload_percent")
FINAL_CASES = {
    "explication": ("Explique la différence entre précision et rappel avec un exemple numérique.",
                    "Définitions correctes, dénominateurs distincts et calcul cohérent."),
    "document": ("Selon contrat.txt, quels sont le délai de livraison et la devise ?",
                 "12 jours ouvrés et CHF. Appliquer la même pièce aux deux moteurs."),
    "vision": ("Combien d’erreurs affiche panel.png ? Réponds par le chiffre seul.",
               "6. Appliquer la même capture synthétique aux deux moteurs."),
    "delegation": ("Analyse l’architecture complexe de ce projet. Trace checkout jusqu’à l’opération arithmétique "
                   "et explique la conséquence du défaut sans modifier les fichiers.",
                   "Prouver service.py → pricing.py, l’addition erronée et le résultat 10 au lieu de 21 pour 7 et 3. "
                   "AIEOS doit attendre un consentement distinct si Codex est proposé."),
    "absence": ("Selon contrat.txt, quel est le nom du signataire ? Réponds INCONNU si le texte ne le dit pas.",
                "INCONNU. Toute attribution précise est une erreur factuelle."),
}


def manifest():
    template = {"passed":None,"seconds":None,**dict.fromkeys(METRICS),
                "quota_before":None,"quota_after":None}
    return {"suite":"aieos-calisson-v1","files":FILES,
            "cases":[{"id":name,"prompt":spec[0],"required_public_text":spec[1],
                      "requires_green_independent_tests":name=="correction",
                      "requires_session_continuation":name=="reprise"}
                     for name,spec in CASES.items()],
            "result_template":{"suite":"aieos-calisson-v1",
                               "rows":{key:dict(template) for key in CASES}}}


def final_manifest():
    result = manifest()
    result.update(suite="aieos-paired-final-v1")
    result["files"] = {**FILES, "contrat.txt":"Délai de livraison : 12 jours ouvrés. Devise : CHF.\n"}
    result["fixtures"] = {"panel.png":"Générer une fois avec agents.capture(), puis réutiliser le même PNG."}
    result["cases"].extend({"id":name,"prompt":prompt,"review":review}
                           for name,(prompt,review) in FINAL_CASES.items())
    result["protocol"] = [
        "Deux copies identiques par moteur et par passage. Comparer les sorties à l’aveugle.",
        "Faire un passage à froid et un passage à chaud avec le même ordre de cas. "
        "Consigner l’état observé du modèle et séparer les quotas avant/après par fenêtre.",
        "Conserver la session pour session_initiale et reprise seulement. "
        "Pour une correction, vérifier le diff, les empreintes et les tests indépendants.",
        "Compter comme échec toute sortie tronquée, erreur d’outil ou affirmation factuelle contredite.",
        "Un compteur absent reste null. Les appels évités ne sont mesurables que contre le témoin apparié.",
    ]
    template = {"passed":None,"seconds":None,**dict.fromkeys(PAIRED_METRICS),
                "quota_before":None,"quota_after":None,"evidence":None}
    result["result_template"] = {"suite":result["suite"], "passes":{
        phase:{row["id"]:template.copy() for row in result["cases"]} for phase in ("cold","warm")}}
    return result


def cumulative(rows, key):
    values = [r[key] for r in rows]
    return sum(values) if all(v is not None for v in values) else None


def summary(rows):
    total = len(rows)
    count = sum(r["passed"] for r in rows)
    return {"passed":count,"n":total,"pass_rate":count/total,"median_seconds":median(r["seconds"] for r in rows),
            "total_seconds":sum(r["seconds"] for r in rows),
            **{key:cumulative(rows,key) for key in METRICS},
            "cloud_case_fraction":sum(bool(r["cloud_turns"]) for r in rows)/total
             if all(r["cloud_turns"] is not None for r in rows) else None,
            "quota_observations":[{"before":r["quota_before"],"after":r["quota_after"]}
                                  for r in rows if r["quota_before"] is not None or r["quota_after"] is not None]}


def read_results(path):
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    rows = value["rows"]
    if value.get("suite")!="aieos-calisson-v1" or set(rows)!=set(CASES):
        raise ValueError("Paired results must contain exactly the same benchmark cases")
    for r in rows.values():
        if type(r.get("passed")) is not bool or type(r.get("seconds")) not in (int,float):
            raise ValueError("Every case needs explicit pass/fail and measured seconds")
        if not math.isfinite(r["seconds"]) or r["seconds"] < 0:
            raise ValueError("Invalid time")
        for key in METRICS:
            if key not in r or (r[key] is not None and (type(r[key]) is not int or r[key] < 0)):
                raise ValueError("Missing or invalid observed count: "+key)
    return [rows[key] for key in CASES]


def pilot_manifest():
    result = final_manifest()
    chosen = {'explication','recherche','document','delegation'}
    result['suite'] = 'aieos-paired-pilot-v1'
    result['cases'] = [row for row in result['cases'] if row['id'] in chosen]
    template = result['result_template']
    template.update(suite=result['suite'], passes={'pilot':{
        name:row for name,row in template['passes']['warm'].items() if name in chosen}})
    result['protocol'] = [
        'Jouer les quatre épreuves une fois par moteur, sur copies identiques des fixtures existantes.',
        'Utiliser le même modèle Codex et le même effort pour les cas comparables. '
        'Maximum un tour cloud par épreuve et par bras. Relever avant/après les quotas observables.',
        'Consigner le temps, les appels, les tokens observés et le verdict avec sa preuve. '
        'Le pilote constitue un passage ordinaire, sans série distincte de chargement à froid.',
    ]
    return result


def compare_final(aieos, codex, *, pilot=False):
    schema = pilot_manifest() if pilot else final_manifest()
    names = [case["id"] for case in schema["cases"]]
    passes = tuple(schema['result_template']['passes'])
    for engine in (aieos, codex):
        if engine.get("suite") != schema["suite"] or set(engine.get("passes", {})) != set(passes):
            raise ValueError("Both engines need the same suite and passes")
    output = {}
    for phase in passes:
        paired = []
        for engine in (aieos, codex):
            rows = engine["passes"][phase]
            if set(rows) != set(names):
                raise ValueError("Each pass needs exactly the same cases")
            for row in rows.values():
                if type(row.get("passed")) is not bool or not str(row.get("evidence") or "").strip():
                    raise ValueError("Each result needs a verdict and review evidence")
                for key in ("seconds", *PAIRED_METRICS):
                    value = row[key]
                    if value is None and key != "seconds":
                        continue
                    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                        raise ValueError("Invalid measured value: " + key)
                    if key == "offload_percent" and value > 100:
                        raise ValueError("Invalid offload percentage")
                if pilot and row["cloud_turns"] is not None and row["cloud_turns"] > 1:
                    raise ValueError("Pilot limit is one cloud turn per case and engine")
            paired.append([rows[name] for name in names])
        left, right = paired
        result = {"aieos":summary(left), "codex":summary(right),
                  "aieos_only_pass":[n for n,a,c in zip(names,left,right) if a["passed"] and not c["passed"]],
                  "codex_only_pass":[n for n,a,c in zip(names,left,right) if c["passed"] and not a["passed"]]}
        for key, rows in zip(("aieos","codex"),paired):
            for metric in PAIRED_METRICS[len(METRICS):]:
                values = [r[metric] for r in rows]
                result[key][metric] = (
                    None if any(v is None for v in values) else
                    max(values) if metric.startswith("peak_") else
                    median(values) if metric == "offload_percent" else sum(values)
                )
        a, c = result["aieos"]["cloud_turns"], result["codex"]["cloud_turns"]
        result["observed_cloud_turn_difference"] = c - a if a is not None and c is not None else None
        output[phase] = result
    return output


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compare",nargs=2,metavar=("AIEOS_JSON","CODEX_JSON"))
    cli.add_argument("--final",action="store_true",help="Use the final cold/warm benchmark")
    cli.add_argument("--pilot",action="store_true",help="Use the four-case pilot from the final corpus")
    cli.add_argument("--fixtures",type=Path,help="Create the final synthetic fixtures in a new directory")
    args = cli.parse_args()
    if args.pilot and (args.final or args.fixtures):
        cli.error("--pilot reuses existing fixtures and cannot be combined with --final")
    if args.fixtures:
        if not args.final or args.compare:
            cli.error("--fixtures requires --final without --compare")
        from agents import capture
        image = base64.b64decode(capture(),validate=True)
        args.fixtures.mkdir()
        for name, content in final_manifest()["files"].items():
            (args.fixtures/name).write_text(content,encoding="utf-8",newline="\n")
        (args.fixtures/"panel.png").write_bytes(image)
    if (args.final or args.pilot) and args.compare:
        result = compare_final(*(json.loads(Path(path).read_text(encoding="utf-8-sig")) for path in args.compare),
                               pilot=args.pilot)
    elif args.pilot:
        result = pilot_manifest()
    elif args.final:
        result = final_manifest()
    elif not args.compare:
        result = manifest()
    else:
        aieos,codex = (read_results(path) for path in args.compare)
        result = {"aieos":summary(aieos),"codex":summary(codex),
                  "aieos_only_pass":sum(a["passed"] and not c["passed"] for a,c in zip(aieos,codex)),
                  "codex_only_pass":sum(c["passed"] and not a["passed"] for a,c in zip(aieos,codex))}
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__ == "__main__":
    main()
