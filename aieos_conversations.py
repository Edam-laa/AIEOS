"""Durable conversation turns, execution queue and event journal."""
import json
import sqlite3
import threading
import unicodedata
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from aieos_mission import now

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / 'aieos_conversations.sqlite3'


def encode(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False)


def fold(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', (value or '').casefold())
                   if not unicodedata.combining(c))


def turn_view(row):
    result = dict(row)
    for name in ('request', 'result'):
        if result.get(name) is not None:
            result[name] = json.loads(result[name])
    return result


def partial_text(events):
    messages = {}
    for data in events:
        if not isinstance(data, dict):
            continue
        key = data['item'] if isinstance(data.get('item'), str) else 'message'
        if data.get('reset'):
            messages[key] = ''
        elif isinstance(data.get('text'), str):
            messages[key] = data['text'][:256000]
        elif isinstance(data.get('delta'), str):
            messages[key] = (messages.get(key,'') + data['delta'])[:256000]
    return '\n\n'.join(filter(None, messages.values()))[:256000]


class Conversations:
    def __init__(self, path=DATABASE):
        self.path = Path(path)
        self.changed = threading.Condition()
        with self.db() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, root TEXT NOT NULL,
                    title TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    memory TEXT NOT NULL DEFAULT '', memory_through INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS turns (
                    id TEXT PRIMARY KEY, conversation TEXT NOT NULL REFERENCES conversations(id),
                    status TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    request TEXT NOT NULL, result TEXT, thread_id TEXT, approved INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS turns_conversation ON turns(conversation);
                CREATE UNIQUE INDEX IF NOT EXISTS active_conversation_turn ON turns(conversation)
                    WHERE status IN ('queued','running','approval_required','waiting_quota');
                CREATE TABLE IF NOT EXISTS blobs (digest TEXT PRIMARY KEY, data BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY, turn TEXT NOT NULL REFERENCES turns(id), name TEXT NOT NULL,
                    digest TEXT NOT NULL REFERENCES blobs(digest), mime TEXT, bytes INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS attachments_turn ON attachments(turn);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, turn TEXT NOT NULL REFERENCES turns(id), created TEXT NOT NULL,
                    kind TEXT NOT NULL, detail TEXT NOT NULL, data TEXT
                );
                CREATE INDEX IF NOT EXISTS events_turn ON events(turn, id);
                CREATE TABLE IF NOT EXISTS cache (
                    conversation TEXT NOT NULL REFERENCES conversations(id), key TEXT NOT NULL,
                    value TEXT NOT NULL, PRIMARY KEY(conversation, key)
                );
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=8)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db

    def notify(self):
        with self.changed:
            self.changed.notify_all()

    def create(self, project, root):
        ident, stamp = uuid.uuid4().hex, now()
        with self.db() as db:
            db.execute('INSERT INTO conversations(id,project,root,title,created,updated) VALUES (?,?,?,?,?,?)',
                       (ident, project, str(root), 'Nouvelle conversation', stamp, stamp))
        return ident

    def list(self, query=''):
        with self.db() as db:
            if query.strip():
                db.create_function('fold', 1, fold, deterministic=True)
                needle = fold(query.strip()[:160])
                return [dict(r) for r in db.execute("""
                    SELECT id,project,title,updated FROM conversations c
                    WHERE instr(fold(title),?) OR EXISTS (
                        SELECT 1 FROM turns t WHERE t.conversation=c.id
                        AND instr(fold(coalesce(json_extract(t.request,'$.user_prompt'),
                                               json_extract(t.request,'$.prompt'))),?)
                    ) ORDER BY updated DESC""", (needle, needle))]
            return [dict(r) for r in db.execute(
                'SELECT id,project,title,updated FROM conversations ORDER BY updated DESC')]

    def rename(self, ident, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError('Saisissez un titre de 1 à 120 caractères.')
        with self.db() as db:
            if not db.execute('UPDATE conversations SET title=? WHERE id=?', (title.strip(), ident)).rowcount:
                raise ValueError('Conversation introuvable.')

    def delete(self, ident):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM turns WHERE conversation=? AND status IN "
                          "('queued','running','approval_required','waiting_quota')", (ident,)).fetchone():
                raise ValueError('Terminez ou annulez la mission avant de supprimer la conversation.')
            args = (ident,)
            digests = [r[0] for r in db.execute('SELECT DISTINCT digest FROM attachments '
                                               'WHERE turn IN (SELECT id FROM turns WHERE conversation=?)', args)]
            db.execute('DELETE FROM events WHERE turn IN (SELECT id FROM turns WHERE conversation=?)', args)
            db.execute('DELETE FROM attachments WHERE turn IN (SELECT id FROM turns WHERE conversation=?)', args)
            db.execute('DELETE FROM cache WHERE conversation=?', args)
            db.execute('DELETE FROM turns WHERE conversation=?', args)
            if not db.execute('DELETE FROM conversations WHERE id=?', args).rowcount:
                raise ValueError('Conversation introuvable.')
            db.executemany('DELETE FROM blobs WHERE digest=? AND NOT EXISTS '
                           '(SELECT 1 FROM attachments WHERE attachments.digest=blobs.digest)', [(d,) for d in digests])
        self.notify()

    def conversation(self, ident):
        with self.db() as db:
            row = db.execute('SELECT * FROM conversations WHERE id=?', (ident,)).fetchone()
        if row is None:
            raise ValueError('Conversation introuvable.')
        return dict(row)

    def turns(self, ident):
        with self.db() as db:
            turns = [turn_view(r) for r in db.execute(
                'SELECT rowid AS ordinal,* FROM turns WHERE conversation=? ORDER BY rowid', (ident,))]
            uploads = {}
            for r in db.execute('SELECT a.id,a.turn,a.name,a.mime,a.bytes FROM attachments a '
                                'JOIN turns t ON t.id=a.turn WHERE t.conversation=? ORDER BY a.rowid', (ident,)):
                uploads.setdefault(r['turn'], []).append(dict(r))
        for turn in turns:
            turn['attachments'] = uploads.get(turn['id'], [])
        return turns

    def latest(self, conversation):
        with self.db() as db:
            row = db.execute('SELECT id,status,updated,thread_id FROM turns WHERE conversation=? '
                             'ORDER BY rowid DESC LIMIT 1', (conversation,)).fetchone()
        return dict(row) if row else None

    def turn(self, ident):
        with self.db() as db:
            row = db.execute('SELECT rowid AS ordinal,* FROM turns WHERE id=?', (ident,)).fetchone()
        if row is None:
            raise ValueError('Demande introuvable.')
        return turn_view(row)

    def submit(self, conversation, ident, request, uploads):
        stamp = now()
        status = 'approval_required' if request['route']['engine'] in ('codex', 'coding') else 'queued'
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute('SELECT 1 FROM conversations WHERE id=?', (conversation,)).fetchone():
                raise ValueError('Conversation introuvable.')
            previous = db.execute('SELECT conversation,request FROM turns WHERE id=?', (ident,)).fetchone()
            if previous:
                stored = json.loads(previous['request'])
                fields = ('prompt', 'mode', 'model', 'effort', 'files', 'tests', 'includes', 'estimate',
                          'reserve', 'resume_from', 'retry_from', 'regenerate_from', 'edited_from', 'escalate_from', 'delegation')
                if previous['conversation'] == conversation and all(stored.get(k) == request.get(k) for k in fields):
                    digests = [(r['name'], r['digest']) for r in db.execute(
                        'SELECT name,digest FROM attachments WHERE turn=? ORDER BY rowid', (ident,))]
                    if digests == [(name, digest) for name, digest, _, _ in uploads]:
                        return ident
                raise ValueError('Identifiant de demande déjà utilisé.')
            active = db.execute("SELECT id FROM turns WHERE conversation=? AND "
                                "status IN ('queued','running','approval_required','waiting_quota')", (conversation,)).fetchone()
            if active:
                raise ValueError('Une demande est déjà en attente ou en cours dans cette conversation.')
            db.execute('INSERT INTO turns(id,conversation,status,created,updated,request) VALUES (?,?,?,?,?,?)',
                       (ident, conversation, status, stamp, stamp, encode(request)))
            for name, digest, mime, raw in uploads:
                db.execute('INSERT OR IGNORE INTO blobs(digest,data) VALUES (?,?)', (digest, raw))
                db.execute('INSERT INTO attachments VALUES (?,?,?,?,?,?)',
                           (uuid.uuid4().hex, ident, name, digest, mime, len(raw)))
            original = request.get('user_prompt', request['prompt']).strip()
            label = ' '.join(original.split())[:72] if original else uploads[0][0] if uploads else 'Pièces jointes'
            db.execute("UPDATE conversations SET title=CASE WHEN title='Nouvelle conversation' THEN ? ELSE title END,"
                       'updated=? WHERE id=?', (label, stamp, conversation))
            self.record(db, ident, 'Routage', request['route']['reason'], request['route'])
            self.record(db, ident, 'Estimation', f"{request['tokens']} tokens environ pour le prompt",
                        {'estimated_input_tokens': request['tokens']})
        self.notify()
        return ident

    def upload(self, ident):
        with self.db() as db:
            row = db.execute('SELECT a.name,a.mime,b.data FROM attachments a JOIN blobs b ON a.digest=b.digest '
                             'WHERE a.id=?', (ident,)).fetchone()
        if row is None:
            raise ValueError('Pièce jointe introuvable.')
        return dict(row)

    def uploads(self, turn):
        with self.db() as db:
            return [dict(row) for row in db.execute('SELECT a.*,b.data FROM attachments a '
                    'JOIN blobs b ON a.digest=b.digest WHERE a.turn=? ORDER BY a.rowid', (turn,))]

    @staticmethod
    def record(db, turn, kind, detail, data=None):
        db.execute('INSERT INTO events(turn,created,kind,detail,data) VALUES (?,?,?,?,?)',
                   (turn, now(), kind, str(detail), encode(data) if data is not None else None))

    def event(self, turn, kind, detail, data=None):
        with self.db() as db:
            self.record(db, turn, kind, detail, data)
        self.notify()

    def events(self, turn, after=0, wait=0):
        def read():
            with self.db() as db:
                return [{**r, 'data': json.loads(r['data']) if r['data'] else None} for r in
                        db.execute('SELECT * FROM events WHERE turn=? AND id>? ORDER BY id LIMIT 300', (turn, after))]
        with self.changed:
            result = read()
            if not result and wait:
                self.changed.wait(wait)
                result = read()
        return result

    def thread(self, turn, ident):
        try:
            ident = str(uuid.UUID(ident))
        except (ValueError, AttributeError, TypeError):
            return
        with self.db() as db:
            db.execute('UPDATE turns SET thread_id=? WHERE id=?', (ident, turn))
            self.record(db, turn, 'Session Codex', ident, {'thread_id': ident})
        self.notify()

    def authorize(self, turn, cancel=False, open_native=False):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            status = 'cancelled' if cancel else 'queued'
            rows = db.execute("UPDATE turns SET status=?,approved=?,updated=? WHERE id=? "
                              "AND status IN ('approval_required','waiting_quota')",
                              (status, int(not cancel), now(), turn)).rowcount
            if not rows:
                raise ValueError('Cette demande ne peut plus être autorisée ou annulée.')
            if not cancel:
                db.execute("UPDATE turns SET request=json_set(request,'$.open_native',?) WHERE id=?",
                           (int(open_native), turn))
            self.record(db, turn, 'Autorisation', 'Annulée' if cancel else 'Accordée pour cette demande')
        self.notify()

    def cancel_queued(self, turn):
        with self.db() as db:
            if not db.execute("UPDATE turns SET status='cancelled',approved=0,updated=? "
                              "WHERE id=? AND status='queued'", (now(),turn)).rowcount:
                return False
            self.record(db, turn, 'Statut', 'cancelled')
        self.notify()
        return True

    def claim(self):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT rowid AS ordinal,* FROM turns WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if row:
                db.execute("UPDATE turns SET status='running',updated=? WHERE id=?", (now(), row['id']))
                self.record(db, row['id'], 'Exécution', 'Démarrée')
                return turn_view(row)
        return None

    def finish(self, turn, status, result):
        stamp = now()
        with self.db() as db:
            db.execute('UPDATE turns SET status=?,result=?,approved=0,updated=? WHERE id=?',
                       (status, encode(result), stamp, turn))
            db.execute('UPDATE conversations SET updated=? WHERE id=(SELECT conversation FROM turns WHERE id=?)',
                       (stamp, turn))
            self.record(db, turn, 'Statut', status, {'status': status})
        self.notify()

    def recover(self):
        with self.db() as db:
            for row in db.execute("SELECT id FROM turns WHERE status='running'").fetchall():
                result = {'reason': 'Exécution interrompue. Vérifiez le journal avant une nouvelle demande.'}
                fragments = db.execute("SELECT data FROM events WHERE turn=? AND kind='Réponse partielle' ORDER BY id",
                                       (row['id'],))
                partial = partial_text(json.loads(event['data']) for event in fragments if event['data'])
                if partial:
                    result['partial_answer'] = partial
                db.execute("UPDATE turns SET status='interrupted',approved=0,updated=?,result=? WHERE id=?",
                           (now(), encode(result), row['id']))
                self.record(db, row['id'], 'Statut', 'interrupted', result)
            # A queued but unstarted cloud request needs fresh consent after restart.
            for row in db.execute("SELECT id FROM turns WHERE status='queued' AND approved=1").fetchall():
                self.record(db, row['id'], 'Autorisation', 'Nouvelle autorisation requise après redémarrage')
            db.execute("UPDATE turns SET status='approval_required',approved=0 WHERE status='queued' AND approved=1")
        self.notify()

    def memory(self, ident, value, through):
        with self.db() as db:
            db.execute('UPDATE conversations SET memory=?,memory_through=? WHERE id=?', (value, through, ident))

    def cached(self, conversation, key, value=None):
        with self.db() as db:
            if value is not None:
                db.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?)', (conversation, key, encode(value)))
                return value
            row = db.execute('SELECT value FROM cache WHERE conversation=? AND key=?', (conversation, key)).fetchone()
            return json.loads(row['value']) if row else None

    def worker_lock(self):
        lock = sqlite3.connect(self.path.with_suffix('.worker.sqlite3'), timeout=0, check_same_thread=False)
        try:
            lock.execute('BEGIN EXCLUSIVE')
        except sqlite3.OperationalError:
            lock.close()
            raise ValueError('Une autre instance AIEOS utilise déjà cette base.') from None
        return lock
