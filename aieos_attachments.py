"""Bounded local attachment processing and project snapshots."""
import base64
import binascii
import csv
import hashlib
import io
import re
import shutil
import stat
import subprocess
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PureWindowsPath

from aieos_dashboard import SECRET
from aieos_local_agent import ToolRegistry

MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 20 * 1024 * 1024
MAX_FILES = 8
MAX_TEXT = 160_000
TEXT = {'.txt', '.md', '.csv', '.tsv', '.log', '.rst', '.json', '.yaml', '.yml',
        '.toml', '.xml', '.py', '.js', '.ts', '.tsx', '.jsx', '.css', '.html',
        '.sql', '.ps1', '.sh', '.bat', '.java', '.c', '.cpp', '.h', '.go', '.rs'}
IMAGES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
TYPES = TEXT | set(IMAGES) | {'.pdf', '.docx', '.xlsx', '.zip'}
PRIVATE_DIRS = {'coding_jobs', 'mission_receipts', 'mission_plans', '__pycache__',
                'node_modules', 'venv', 'dist', 'build', 'backups'}
SECRET_DATA = re.compile(
    rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}'
    rb'|\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'
    rb'|\b(?:api[_-]?key|password|client[_-]?secret|access[_-]?token)[\x22\x27]?\s*[:=]\s*[\x22\x27][^\x22\x27\r\n]{12,}[\x22\x27]',
    re.I,
)


def safe_name(name):
    if (not isinstance(name, str) or not 0 < len(name) <= 180
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.startswith('.') or name.rstrip(' .') != name
            or PureWindowsPath(name).is_reserved() or SECRET.search(name)):
        raise ValueError('Nom de fichier sensible ou non admissible.')
    return name


def cloud_check(raw, label):
    if SECRET_DATA.search(raw.replace(b'\x00', b'')):
        raise ValueError(f'Transfert Codex refusé. Secret probable dans {label}.')


def fingerprint(raw):
    return hashlib.sha256(raw).hexdigest()


def read_uploads(items):
    if not isinstance(items, list) or len(items) > MAX_FILES:
        raise ValueError(f'{MAX_FILES} pièces jointes maximum par demande.')
    uploads, seen, total = [], set(), 0
    for item in items:
        name = safe_name(item['name'])
        ext = Path(name).suffix.lower()
        if ext not in TYPES or name.casefold() in seen:
            raise ValueError(f'Type non pris en charge ou fichier en double. {name}')
        encoded = item['data']
        if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_FILE + 2) // 3):
            raise ValueError(f'Pièce jointe trop volumineuse. {name}')
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise ValueError(f'Encodage invalide. {name}') from None
        total += len(raw)
        if not 0 < len(raw) <= MAX_FILE or total > MAX_TOTAL:
            raise ValueError('Limite de 8 Mio par fichier et de 20 Mio par demande.')
        if ext in IMAGES and not raw.startswith(b'\x89PNG\r\n\x1a\n' if ext == '.png' else b'\xff\xd8\xff'):
            raise ValueError(f'Signature de l’image invalide. {name}')
        uploads.append((name, fingerprint(raw), IMAGES.get(ext), raw))
        seen.add(name.casefold())
    return uploads


def project_files(root, names):
    if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
        raise ValueError('Liste de fichiers projet invalide.')
    normalized = [name.replace('\\', '/') for name in names]
    if len(normalized) > 20 or len(set(n.casefold() for n in normalized)) != len(normalized):
        raise ValueError('20 fichiers projet distincts maximum.')
    for name in normalized:
        for part in name.split('/'):
            safe_name(part)
            if part.lower() in PRIVATE_DIRS:
                raise ValueError('Dossier interne exclu du contexte.')
    registry = ToolRegistry(root, normalized)
    for name, path in registry.files.items():
        original = registry.root / name
        if path != original or any(p.is_symlink() or p.is_junction()
                                   for p in (original, *original.parents) if p != registry.root and p.is_relative_to(registry.root)):
            raise ValueError(f'Lien ou redirection refusé. {name}')
    return registry


def snapshot(path, limit=MAX_FILE):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError(f'Fichier déplacé ou invalide. {path.name}')
    with path.open('rb') as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f'Fichier trop volumineux. {path.name}')
    return raw


def bounded_text(value):
    if len(value.encode('utf-8')) > MAX_TEXT:
        raise ValueError('Le texte extrait dépasse 160 Ko. Joignez un extrait ciblé.')
    return value


def archive_members(archive):
    members = archive.infolist()
    if len(members) > 150 or sum(m.file_size for m in members) > 16 * 1024 * 1024:
        raise ValueError('Archive trop volumineuse après décompression.')
    seen = set()
    for entry in members:
        name = entry.orig_filename.rstrip('/')
        for part in name.split('/'):
            safe_name(part)
        if (name.casefold() in seen or stat.S_ISLNK(entry.external_attr >> 16)
                or entry.flag_bits & 1 or entry.file_size > MAX_FILE
                or entry.file_size > 1024 * max(entry.compress_size, 1)):
            raise ValueError('Entrée ZIP en double, chiffrée, liée ou hors limites.')
        seen.add(name.casefold())
    return {entry.filename: entry for entry in members if not entry.is_dir()}


def xml_document(raw):
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)\b', raw.replace(b'\x00', b''), re.I):
        raise ValueError('Déclarations XML non autorisées.')
    return ET.fromstring(raw)


def spreadsheet(archive, members):
    def xml(name):
        return xml_document(archive.read(members[name]))

    workbook = xml('xl/workbook.xml')
    relations = xml('xl/_rels/workbook.xml.rels')
    targets = {rel.get('Id'): rel.get('Target', '') for rel in relations
               if rel.get('TargetMode') != 'External' and rel.get('Type', '').endswith('/worksheet')}
    shared = []
    if 'xl/sharedStrings.xml' in members:
        shared = [''.join(t.text or '' for t in cell.iterfind('.//{*}t'))
                  for cell in xml('xl/sharedStrings.xml').findall('{*}si')]
    output = io.StringIO()
    for sheet in workbook.findall('.//{*}sheet'):
        relation = next((value for key, value in sheet.attrib.items() if key.endswith('}id')), None)
        target = targets.get(relation, '')
        name = target.lstrip('/') if target.startswith('/') else 'xl/' + target
        if not re.fullmatch(r'xl/worksheets/[^/]+\.xml', name) or name not in members:
            raise ValueError('Relation de feuille XLSX non admissible.')
        output.write(f"Feuille {sheet.get('name', '')}\n")
        for row in xml(name).findall('.//{*}row'):
            cells = []
            for cell in row.findall('{*}c'):
                value = cell.findtext('{*}v', '')
                kind = cell.get('t')
                if kind == 's':
                    index = int(value)
                    if not 0 <= index < len(shared):
                        raise ValueError('Index XLSX invalide.')
                    value = shared[index]
                elif kind == 'inlineStr':
                    value = ''.join(t.text or '' for t in cell.iterfind('.//{*}t'))
                formula = cell.findtext('{*}f')
                cells.append(f"{cell.get('r', '')}={value}" + (f" [formule {formula}]" if formula else ''))
            output.write('\t'.join(cells) + '\n')
            if output.tell() > MAX_TEXT:
                raise ValueError('Le classeur extrait dépasse le budget local.')
    return bounded_text(output.getvalue())


def extract(name, raw):
    suffix = Path(name).suffix.lower()
    if suffix in TEXT:
        try:
            return bounded_text(raw.decode('utf-8-sig'))
        except UnicodeDecodeError:
            raise ValueError('Texte UTF-8 requis.') from None
    if suffix == '.pdf':
        executable = shutil.which('pdftotext')
        if not executable:
            raise ValueError('Extraction PDF indisponible. Installez ou activez pdftotext sur le PATH.')
        if not raw.startswith(b'%PDF-'):
            raise ValueError('Signature PDF invalide.')
        output = []
        with subprocess.Popen([executable, '-q', '-enc', 'UTF-8', '-', '-'], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            def write_pdf():
                try:
                    with process.stdin:
                        process.stdin.write(raw)
                except OSError:
                    pass

            writer = threading.Thread(target=write_pdf, daemon=True)
            reader = threading.Thread(target=lambda: output.append(process.stdout.read(MAX_TEXT + 1)), daemon=True)
            writer.start()
            reader.start()
            try:
                reader.join(timeout=20)
                if reader.is_alive() or not output:
                    raise ValueError('Extraction PDF interrompue après 20 secondes.')
                if len(output[0]) > MAX_TEXT:
                    raise ValueError('Le texte PDF dépasse 160 Ko. Joignez un extrait ciblé.')
                code = process.wait(timeout=2)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                writer.join()
                reader.join()
        if code:
            raise ValueError(f'pdftotext a échoué (code {code}). Vérifiez le PDF et l’installation de l’extracteur.')
        if not output[0].strip(b'\r\n\x0c '):
            raise ValueError('Ce PDF n’a pas de couche texte accessible. Joignez du texte ou une image.')
        return output[0].decode('utf-8')
    if suffix in {'.zip', '.xlsx', '.docx'}:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = archive_members(archive)
            if suffix == '.xlsx':
                return spreadsheet(archive, members)
            if suffix == '.docx':
                document = xml_document(archive.read(members['word/document.xml']))
                return bounded_text('\n'.join(''.join(t.text or '' for t in p.iterfind('.//{*}t'))
                                              for p in document.findall('.//{*}p')))
            parts, size = [], 0
            for path, entry in members.items():
                part = (extract(path, archive.read(entry)) if Path(path).suffix.lower() in TEXT
                        else '[entrée inventoriée, contenu non analysé]')
                value = f'Entrée {path}\n{part}'
                size += len(value.encode('utf-8'))
                if size > MAX_TEXT:
                    raise ValueError('Le texte de l’archive dépasse le budget local.')
                parts.append(value)
            return bounded_text('\n\n'.join(parts))
    raise ValueError('Pièce jointe sans extracteur texte.')


def tabular_summary(name, text):
    if not text.strip():
        raise ValueError('Tableau vide.')
    try:
        delimiter = '\t' if name.lower().endswith('.tsv') else csv.Sniffer().sniff(text[:4096], delimiters=',;\t').delimiter
    except csv.Error:
        delimiter = ';' if ';' in text.splitlines()[0] else ','
    rows = csv.reader(io.StringIO(text), delimiter=delimiter, strict=True)
    headers = next(rows, None)
    if not headers:
        raise ValueError('Tableau vide.')
    count = sum(1 for row in rows if row)
    return f'{name}\n{count} lignes de données, {len(headers)} colonnes\n' + ', '.join(headers)
