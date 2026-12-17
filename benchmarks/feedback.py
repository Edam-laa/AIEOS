"""Opt-in local outcome labels. Export only categorical labels and numeric observations."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import uuid


ROOT = Path(__file__).resolve().parents[1]
OUTCOMES = ('successful', 'failed', 'corrected')
ENGINES = ('python', 'local', 'local_edit', 'codex', 'coding')


def collect(source, destination, ident, outcome):
    ident = uuid.UUID(ident).hex
    if outcome not in OUTCOMES:
        raise ValueError('Unknown outcome')
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as source_db:
        row = source_db.execute('SELECT status, request, result FROM turns WHERE id=?', (ident,)).fetchone()
    if not row or row[0] not in ('completed', 'interrupted', 'cancelled', 'needs_review'):
        raise ValueError('Choose a finished turn')
    status, request, result = row
    request = json.loads(request)
    result = json.loads(result or '{}')
    engine = request['route']['engine']
    if engine not in ENGINES:
        raise ValueError('Unsupported engine')
    stats = result.get('efficiency') or {}
    summary = {'engine':engine, 'status':status, 'outcome':outcome}
    for key in ('local_calls', 'cloud_turns', 'retries', 'cache_hits'):
        value = stats.get(key)
        summary[key] = value if type(value) is int else None
    for key in ('input_tokens', 'output_tokens'):
        counts = [r.get(key) for r in stats.get('observed_usage', [])]
        summary[key] = sum(counts) if counts and all(type(n) is int for n in counts) else None
    # The turn reference stays local so reviewers can relabel a case without duplicating it.
    with closing(sqlite3.connect(destination)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS labels (turn TEXT PRIMARY KEY, summary TEXT NOT NULL)')
        db.execute('INSERT OR REPLACE INTO labels VALUES (?,?)', (ident, json.dumps(summary)))


def export(destination):
    with closing(sqlite3.connect(destination.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for (summary,) in db.execute('SELECT summary FROM labels ORDER BY summary'):
            yield json.loads(summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--record', metavar='TURN_ID')
    action.add_argument('--export', action='store_true')
    parser.add_argument('--outcome', choices=OUTCOMES)
    args = parser.parse_args()
    destination = ROOT / 'aieos_feedback.sqlite3'
    if args.record:
        if not args.outcome:
            parser.error('--record needs a reviewed --outcome')
        collect(ROOT / 'aieos_conversations.sqlite3', destination, args.record, args.outcome)
    else:
        for row in export(destination):
            print(json.dumps(row))


if __name__ == '__main__':
    main()
