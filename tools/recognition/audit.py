"""Read-only catalog/API identity checks. Never call People.status(), which performs cleanup."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import unicodedata
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('Redirects are not allowed.')


def local_client(url):
    parsed = urlparse(url)
    if (parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}
            or parsed.username or parsed.password or parsed.path not in {'', '/'} or parsed.query or parsed.fragment):
        raise ValueError('Use a local http://127.0.0.1:PORT address without a path or credentials.')
    opener = build_opener(ProxyHandler({}), NoRedirect)

    def get(path, params=None):
        query = '?' + urlencode(params) if params else ''
        with opener.open(url.rstrip('/') + path + query, timeout=10) as response:
            payload = response.read(8 * 1024 * 1024 + 1)
            if len(payload) > 8 * 1024 * 1024:
                raise ValueError('API response exceeds 8 MiB.')
            return json.loads(payload)
    return get


def name_key(name):
    return unicodedata.normalize('NFKC', ' '.join(name.split())).casefold()


def snapshot(database):
    """Read one consistent metadata snapshot; no vectors, crops or originals are read."""
    path = Path(database).resolve(strict=True)
    if not path.is_file():
        raise ValueError('Choose an existing library.sqlite file.')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        people = list(db.execute('SELECT id,name FROM people ORDER BY id'))
        assignments = list(db.execute('''SELECT DISTINCT f.person,f.image_id FROM faces f
            JOIN images i ON i.id=f.image_id JOIN people p ON p.id=f.person
            WHERE f.ignored=0 AND EXISTS(SELECT 1 FROM files a WHERE a.image_id=f.image_id)
            ORDER BY f.person,f.image_id'''))
        orphaned = db.execute('''SELECT count(*) FROM faces f WHERE f.ignored=0 AND
            (NOT EXISTS(SELECT 1 FROM people p WHERE p.id=f.person) OR
             NOT EXISTS(SELECT 1 FROM images i WHERE i.id=f.image_id))''').fetchone()[0]
        payload = [people, assignments, orphaned]
        fingerprint = hashlib.sha256(json.dumps(payload, ensure_ascii=False).encode()).hexdigest()
    groups = {person: {'name': name, 'ids': set()} for person, name in people}
    for person, image in assignments:
        groups[person]['ids'].add(image)
    return groups, orphaned, fingerprint


def pages(get, params, page_size=80, max_pages=10000):
    ids, offset, total = set(), 0, None
    for _ in range(max_pages):
        result = get('/api/images', {**params, 'offset': offset, 'limit': page_size})
        if not isinstance(result, dict):
            raise ValueError('Invalid collection response.')
        items = result.get('items')
        count = result.get('total')
        if (not isinstance(items, list) or type(count) is not int or count < 0
                or type(result.get('hasMore')) is not bool or type(result.get('offset')) is not int
                or result.get('offset') != offset or len(items) > page_size):
            raise ValueError('Invalid collection response.')
        if total is not None and count != total:
            raise ValueError('Collection changed while reading pages.')
        total = count
        if not items and result['hasMore']:
            raise ValueError('Pagination did not make progress.')
        for item in items:
            image = item.get('id') if isinstance(item, dict) else None
            if not isinstance(image, str) or not image:
                raise ValueError('Invalid image identity.')
            if image in ids:
                raise ValueError('Duplicate image across collection pages.')
            ids.add(image)
        offset += len(items)
        if offset > total:
            raise ValueError('Collection contains more items than its total.')
        if not result['hasMore']:
            if offset != total:
                raise ValueError('Collection ended before all items were returned.')
            return ids
    raise ValueError('Collection exceeded the configured page limit.')


def status_key(status):
    if not isinstance(status, dict):
        raise ValueError('Invalid API status.')
    if status.get('app') != 'Orchard' or not isinstance(status.get('folder'), dict) or not isinstance(status.get('library'), dict):
        raise ValueError('This address does not serve an open Orchard library.')
    library = status['library']
    if not isinstance(status['folder'].get('id'), str) or type(library.get('revision')) is not int:
        raise ValueError('Invalid library identity/revision.')
    return status['folder']['id'], library.get('revision'), library.get('counts')


def audit(database, get=None, library_id=None, page_size=80, max_pages=10000):
    before = status_key(get('/api/status')) if get else None
    groups, orphaned, fingerprint = snapshot(database)
    if get and before[0] != (library_id or Path(database).resolve().parent.name):
        raise ValueError('API and catalog library identities differ.')
    checks, issues = 0, []
    if orphaned:
        issues.append({'kind': 'orphaned_active_faces', 'count': orphaned})
    failure = None
    if get:
        try:
            for index, (person, group) in enumerate(groups.items(), 1):
                if not group['name'].strip() or not group['ids']:
                    continue
                actual = pages(get, {'person': person}, page_size, max_pages)
                checks += 1
                if actual != group['ids']:
                    issues.append({'kind': 'person_gallery', 'group': index,
                                   'missing': len(group['ids'] - actual), 'unexpected': len(actual - group['ids'])})
            names = {}
            for group in groups.values():
                if group['name'].strip():
                    key = name_key(group['name'])
                    entry = names.setdefault(key, {'query': group['name'], 'ids': set()})
                    entry['ids'].update(group['ids'])
            for index, entry in enumerate(names.values(), 1):
                actual = pages(get, {'q': entry['query']}, page_size, max_pages)
                checks += 1
                if actual != entry['ids']:
                    issues.append({'kind': 'saved_name_search', 'name': index,
                                   'missing': len(entry['ids'] - actual), 'unexpected': len(actual - entry['ids'])})
        except (OSError, ValueError, KeyError, TypeError) as error:
            failure = type(error).__name__
        after = status_key(get('/api/status'))
        if before != after or snapshot(database)[2] != fingerprint:
            return {'state': 'inconclusive', 'reason': 'Library changed during the check; retry when settled.', 'checks': checks}
    if failure:
        issues.append({'kind': 'collection_read', 'errorType': failure})
    return {'state': 'fail' if issues else 'pass', 'mode': 'catalog-and-api' if get else 'catalog-only',
            'groups': len(groups), 'namedGroups': sum(bool(g['name'].strip()) for g in groups.values()),
            'checks': checks, 'issues': issues,
            'limits': 'Catalog-only checks cannot validate API or rendered UI. Detection accuracy is not checked.'}
