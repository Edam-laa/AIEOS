"""Read-only repository excerpts with line-number and fingerprint provenance."""
import ast
import re

from aieos_attachments import fingerprint
from aieos_memory import SECRET, safe
from aieos_orchestrator import context_inventory, read_context_source, search_terms

SEARCH_FILES = 180
SEARCH_RESULTS = 5
SEARCH_BYTES = 2_000_000


def excerpts(root, query, limit=SEARCH_RESULTS):
    query = safe(query,240)
    if type(limit) is not int or not 1 <= limit <= SEARCH_RESULTS:
        raise ValueError('Demandez entre un et cinq extraits.')
    terms = search_terms(query)
    literal = query.casefold()
    if not terms:
        return []
    names = context_inventory(root,require_git=True)
    names.sort(key=lambda name:(-len(terms & path_terms(name)),name))
    ranked = []
    consumed = 0
    for name in names[:SEARCH_FILES]:
        try:
            raw = read_context_source(root,name)
            consumed += len(raw)
            if consumed > SEARCH_BYTES:
                break
            source = raw.decode('utf-8-sig')
            if SECRET.search(source):
                continue
        except (OSError,KeyError,ValueError):
            continue
        by_path = len(terms & path_terms(name))
        if not by_path and not (terms & search_terms(source,expand=False)):
            continue
        lines = source.splitlines()
        candidates = matching_lines(lines,terms,literal)
        if not candidates or not lines:
            continue
        score, center = max(candidates,key=lambda item:(item[0],-item[1]))
        symbol = None
        if name.endswith('.py'):
            try:
                containing = [node for node in ast.walk(ast.parse(source))
                              if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))
                              and node.lineno <= center+1 <= node.end_lineno]
                if containing:
                    symbol = min(containing,key=lambda node:node.end_lineno-node.lineno).name[:100]
            except SyntaxError:
                pass
        start,end = max(0,center-2),min(len(lines),center+3)
        excerpt = '\n'.join(f'{i+1}: {bounded_line(lines[i],literal)}' for i in range(start,end))
        ranked.append((-(score+2*by_path),name,dict(path=name,line_start=start+1,line_end=end,
                     match_line=center+1,symbol=symbol,excerpt=excerpt,sha256=fingerprint(raw))))
    return [item for _,_,item in sorted(ranked)[:limit]]


def matching_lines(lines, terms, literal=''):
    hits = []
    for i,line in enumerate(lines):
        score = len(terms & search_terms(line,expand=False))
        if score:
            hits.append((score + 3*bool(literal and literal in line.casefold()),i))
    return hits


def path_terms(name):
    return search_terms(re.sub(r'[/._-]', ' ', name))


def bounded_line(line, literal):
    where = line.casefold().find(literal)
    start = max(0,where-60)
    return ('…' if start else '') + line[start:start+180] + ('…' if len(line)>start+180 else '')
