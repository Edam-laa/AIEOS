"""Prepare or score a paired AIEOS vs Codex evaluation. Never calls a model."""
import argparse
import json
import math
from pathlib import Path
from statistics import median

from agent_cases import CASES, FILES


METRICS = ("cloud_turns","cloud_input_tokens","cloud_output_tokens","cloud_cached_input_tokens")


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


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compare",nargs=2,metavar=("AIEOS_JSON","CODEX_JSON"))
    args = cli.parse_args()
    if not args.compare:
        result = manifest()
    else:
        aieos,codex = (read_results(path) for path in args.compare)
        result = {"aieos":summary(aieos),"codex":summary(codex),
                  "aieos_only_pass":sum(a["passed"] and not c["passed"] for a,c in zip(aieos,codex)),
                  "codex_only_pass":sum(c["passed"] and not a["passed"] for a,c in zip(aieos,codex))}
    print(json.dumps(result,ensure_ascii=True,indent=2))


if __name__ == "__main__":
    main()
