"""Bounded static checks on supplied Python snapshots, without importing them."""
import ast
import re
from pathlib import Path


RETURN_TYPES = {ast.List: 'list', ast.ListComp: 'list', ast.Dict: 'dict', ast.DictComp: 'dict',
                ast.Tuple: 'tuple', ast.Set: 'set', ast.SetComp: 'set'}
TYPE_NAMES = {'liste':'list', 'list':'list', 'dictionnaire':'dict', 'dictionary':'dict',
              'dict':'dict', 'tuple':'tuple', 'set':'set'}
RETURN_CLAIM = re.compile(
    r'\b(?P<function>[a-z_]\w*)\s*(?:\([^()\n]{0,80}\))?\s+(?:renvoie|retourne|returns?)\s+'
    r'(?:(?:un|une|a|an|the|le|la)\s+)?(?P<kind>liste?|dict(?:ionary|ionnaire)?|tuple|set)\b', re.I)
ZERO_REJECTED = re.compile(
    r'\b(?:strictement positiv\w*|strictly positive|(?:refuse|rejette|rejects?|exclut)\s+(?:le\s+)?(?:0|zero|zéro)'
    r'|(?:0|zero|zéro)\s+(?:est |is )?(?:refusé\w*|rejeté\w*|interdit\w*|rejected|invalid))\b', re.I)


def inspect_sources(sources):
    facts = []
    for name, text, _ in sources:
        if not name.endswith('.py'):
            continue
        try:
            tree = ast.parse(text)
        except (ValueError, SyntaxError, RecursionError):
            continue
        for function in tree.body:
            if not isinstance(function, ast.FunctionDef) or function.decorator_list:
                continue
            nodes = list(ast.walk(function))
            if any(isinstance(n, (ast.Yield, ast.YieldFrom, ast.AsyncFunctionDef)) or
                   (isinstance(n, ast.FunctionDef) and n is not function) for n in nodes):
                continue
            returns = [n for n in nodes if isinstance(n, ast.Return)]
            if len(returns) == 1 and returns[0] is function.body[-1]:
                kind = RETURN_TYPES.get(type(returns[0].value))
                if kind:
                    facts.append(dict(file=name, function=function.name, line=returns[0].lineno, returns=kind))
            for guard in nodes:
                if not isinstance(guard, ast.If) or not isinstance(guard.body[0], ast.Raise):
                    continue
                tests = guard.test.values if isinstance(guard.test, ast.BoolOp) and isinstance(guard.test.op, ast.Or) else [guard.test]
                for test in tests:
                    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Lt):
                        continue
                    bound = test.comparators[0]
                    if not isinstance(bound, ast.Constant) or bound.value != 0:
                        continue
                    left = test.left
                    if isinstance(left, ast.Name):
                        field = left.id
                    elif isinstance(left, ast.Subscript) and isinstance(left.slice, ast.Constant):
                        field = left.slice.value
                    else:
                        continue
                    if isinstance(field, str) and field.isidentifier():
                        facts.append(dict(file=name, function=function.name, line=test.lineno, negative_guard=field))
    return facts[:64]


def evidence_text(facts):
    lines = []
    for fact in facts:
        label = f"{fact['file']}:L{fact['line']} · {fact['function']}()"
        if 'returns' in fact:
            detail = 'expression de retour de type ' + fact['returns']
        else:
            detail = f"{fact['negative_guard']} < 0 est faux pour zéro. Cette comparaison seule ne rejette pas zéro."
        lines.append(f'- {label} — {detail}')
    return '\n'.join(lines)


def contradictions(answer, sources, facts):
    conflicts = []
    paths = {name.replace('\\', '/') for name, _, _ in sources}
    cited = {name.replace('\\', '/') for name in re.findall(r'(?<![\w./\\])(?:[\w.-]+[/\\])*[\w.-]+\.py\b', answer)}
    if any((name.removeprefix('./') not in paths if '/' in name else
            sum(Path(path).name == name for path in paths) != 1) for name in cited):
        conflicts.append('Références Python hors des sources consultées.')
    plain = answer.replace(chr(96), '').replace('*', '')
    for claim in RETURN_CLAIM.finditer(plain):
        kinds = {f['returns'] for f in facts if 'returns' in f and f['function'] == claim['function']}
        if len(kinds) == 1 and TYPE_NAMES[claim['kind'].lower()] not in kinds:
            conflicts.append('Type de retour incompatible avec la source.')
    for fact in facts:
        field = fact.get('negative_guard')
        if not field:
            continue
        aliases = [re.escape(field)]
        if field.lower() in ('seconds', 'duration', 'elapsed', 'secondes', 'duree'):
            aliases.extend(['durée', 'durations?', 'secondes?', 'temps'])
        for sentence in re.split(r'[.!?;\n]', plain):
            if ZERO_REJECTED.search(sentence) and re.search(r'\b(?:' + '|'.join(aliases) + r')\b', sentence, re.I):
                conflicts.append('La contrainte annoncée sur zéro demande une vérification.')
    return list(dict.fromkeys(conflicts))
