"""Disk-backed diverse face references and bounded automatic matching work."""
from contextlib import nullcontext
import itertools

import numpy as np

from server import people_history

VERSION = 'diverse-references-v2'
REFERENCES = 16
BATCH = 128
AUTO_MATCH = .75
CONFIRMED_MATCH = .50
AUTO_MARGIN = .12
UNNAMED_MATCH = .90


class Cancelled(Exception):
    pass


def vector(value):
    if not value or len(value) != 512:
        return None
    result = np.frombuffer(value, dtype='<f4')
    norm = np.linalg.norm(result)
    return result / norm if np.isfinite(result).all() and norm > .001 else None


def setup(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS face_references(id TEXT PRIMARY KEY,person TEXT,vector BLOB,trust INTEGER);
        CREATE INDEX IF NOT EXISTS face_references_person ON face_references(person,id);
        CREATE TABLE IF NOT EXISTS face_reference_dirty(person TEXT PRIMARY KEY,cursor TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS people_group_jobs(person TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS people_auto_hold(person TEXT PRIMARY KEY,evidence TEXT);
        CREATE TABLE IF NOT EXISTS face_matching_version(id INTEGER PRIMARY KEY,version TEXT);
        CREATE TABLE IF NOT EXISTS face_match_revision(id INTEGER PRIMARY KEY,value INTEGER);
        INSERT OR IGNORE INTO face_match_revision VALUES (1,0);''')
    old = db.execute('SELECT version FROM face_matching_version WHERE id=1').fetchone()
    if not old or old[0] != VERSION:
        db.execute('DELETE FROM face_references')
        db.execute('INSERT OR REPLACE INTO face_reference_dirty SELECT id,\'\' FROM people')
        schedule(db)
        db.execute('INSERT OR REPLACE INTO face_matching_version VALUES (1,?)', (VERSION,))
    for table in ('faces', 'people', 'face_decisions', 'people_separations', 'people_deferred', 'people_auto_hold'):
        for event in ('INSERT', 'UPDATE', 'DELETE'):
            db.execute(f'CREATE TRIGGER IF NOT EXISTS face_epoch_{table}_{event} AFTER {event} ON {table} BEGIN UPDATE face_match_revision SET value=value+1 WHERE id=1; END')
    db.execute("""CREATE TRIGGER IF NOT EXISTS face_image_removed AFTER DELETE ON images BEGIN
        INSERT INTO face_reference_dirty(person) SELECT person FROM faces WHERE image_id=OLD.id GROUP BY person
        ON CONFLICT(person) DO UPDATE SET cursor='';
        UPDATE face_match_revision SET value=value+1 WHERE id=1; END""")
    # Database triggers cover manual edits, Undo, removed photos and independent writers.
    for event, identities in [('INSERT', ['NEW.person']), ('DELETE', ['OLD.person']), ('UPDATE', ['OLD.person', 'NEW.person'])]:
        statements = ''.join(f"INSERT INTO face_reference_dirty(person) VALUES ({identity}) ON CONFLICT(person) DO UPDATE SET cursor=''; INSERT OR IGNORE INTO people_group_jobs VALUES ({identity});" for identity in identities)
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS face_reference_{event} AFTER {event} ON faces
            BEGIN {statements} END''')
    for event, identity in [('INSERT', 'NEW.id'), ('UPDATE', 'NEW.id'), ('DELETE', 'OLD.id')]:
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS face_decision_reference_{event} AFTER {event} ON face_decisions
            BEGIN INSERT INTO face_reference_dirty(person) SELECT person FROM faces WHERE id={identity}
            ON CONFLICT(person) DO UPDATE SET cursor=''; END''')


def schedule(db):
    db.execute("INSERT OR IGNORE INTO people_group_jobs SELECT id FROM people WHERE trim(name)=''")


def choose(bank, item):
    """Prefer confirmed examples, then keep diverse directions rather than copies."""
    candidates = [entry for entry in bank if entry[0] != item[0]] + [item]
    if len(candidates) <= REFERENCES:
        return sorted(candidates, key=lambda entry: entry[0])
    matrix = np.stack([entry[1] for entry in candidates])
    similarities = matrix @ matrix.T
    np.fill_diagonal(similarities, -np.inf)
    # Unconfirmed examples cannot evict a confirmed reference.
    lowest = min(entry[2] for entry in candidates)
    eligible = [index for index, entry in enumerate(candidates) if entry[2] == lowest]
    remove = max(eligible, key=lambda index: (float(similarities[index].max()), candidates[index][0]))
    return [entry for index, entry in enumerate(candidates) if index != remove]


def load_bank(db, person):
    return [(face, np.frombuffer(stored, dtype='<f4'), confirmed) for face, stored, confirmed in
            db.execute('SELECT id,vector,trust FROM face_references WHERE person=? ORDER BY id', (person,))]


def save_bank(db, person, bank):
    db.execute('DELETE FROM face_references WHERE person=?', (person,))
    db.executemany('INSERT OR REPLACE INTO face_references VALUES (?,?,?,?)',
                   ((face, person, feature.astype('<f4').tobytes(), confirmed) for face, feature, confirmed in bank))


def refresh(db, cancelled=lambda: False):
    """One resumable identity page; callers commit and yield between pages."""
    row = db.execute('SELECT person,cursor FROM face_reference_dirty ORDER BY person LIMIT 1').fetchone()
    if not row:
        return False
    person, cursor = row
    bank = load_bank(db, person) if cursor else []
    rows = db.execute('''SELECT f.id,f.vector,coalesce(d.state,'saved') FROM faces f
        JOIN images i ON i.id=f.image_id LEFT JOIN face_decisions d ON d.id=f.id
        WHERE f.person=? AND f.id>? AND f.ignored=0 ORDER BY f.id LIMIT ?''', (person, cursor, BATCH)).fetchall()
    for face, stored, state in rows:
        if cancelled():
            raise Cancelled
        feature = vector(stored)
        if feature is not None:
            bank = choose(bank, (face, feature, 2 if state == 'confirmed' else 1 if state == 'saved' else 0))
    save_bank(db, person, bank)
    if len(rows) < BATCH:
        db.execute('DELETE FROM face_reference_dirty WHERE person=?', (person,))
    else:
        db.execute('UPDATE face_reference_dirty SET cursor=? WHERE person=?', (rows[-1][0], person))
    return True


def remember(db, face, person, feature):
    """Incremental insertion after an otherwise clean reference index."""
    bank = load_bank(db, person)
    selected = choose(bank, (face, feature, 0))
    save_bank(db, person, selected)
    db.execute('DELETE FROM face_reference_dirty WHERE person=?', (person,))


def winners(db, queries, exclude=None, cancelled=lambda: False, resource=None, named=None, confirmed=False):
    """Exact comparison against the reference bank, not an approximate ANN lookup.

    At most 128 queries x 128 references enter a cosine matrix. Only two best
    identities per query are retained, so identities do not accumulate in RAM.
    """
    if len(queries) > BATCH:
        raise ValueError('Compare at most one face batch.')
    best = np.full(len(queries), -1.)
    second = best.copy()
    identities = [None] * len(queries)
    condition = " AND trim(p.name)<>'' AND r.trust>0" if named is True else " AND trim(p.name)=''" if named is False else ''
    if confirmed:
        condition += ' AND r.trust=2'
    rows = db.execute('SELECT r.person,r.vector FROM face_references r JOIN people p ON p.id=r.person WHERE r.person IS NOT ?' + condition + ' ORDER BY r.person,r.id', (exclude,))
    groups = itertools.groupby(rows, key=lambda row: row[0])
    while True:
        chunk = []
        for person, entries in groups:
            chunk.append((person, [np.frombuffer(row[1], dtype='<f4') for row in entries]))
            if len(chunk) == 8:
                break
        if not chunk:
            break
        if cancelled():
            raise Cancelled
        with resource.turn(cancelled) if resource else nullcontext(True) as active:
            if not active:
                raise Cancelled
            references = np.stack([feature for _, bank in chunk for feature in bank])
            compared = queries @ references.T
            offset = 0
            for person, bank in chunk:
                scores = compared[:, offset:offset + len(bank)].max(axis=1)
                offset += len(bank)
                better = scores > best
                second = np.where(better, best, np.maximum(second, scores))
                best = np.maximum(best, scores)
                identities = [person if better[index] else identity for index, identity in enumerate(identities)]
    return identities, best, best - second


def candidates(db, features, exclude=None, cancelled=lambda: False, resource=None):
    # Unnamed fragments are not competing *known* identities of the same person.
    identities, scores, margins = winners(db, features, exclude, cancelled, resource, named=True)
    result = [identity if score >= AUTO_MATCH and margin >= AUTO_MARGIN else None
              for identity, score, margin in zip(identities, scores, margins)]
    unknown = [index for index, score in enumerate(scores) if score < AUTO_MATCH]
    if unknown:
        trusted, strengths_named, gaps_named = winners(db, features[unknown], exclude, cancelled, resource,
                                                       named=True, confirmed=True)
        others, strengths, differences = winners(db, features[unknown], exclude, cancelled, resource, named=False)
        for index, identity, strength, difference, named_identity, named_score, named_gap in zip(
                unknown, others, strengths, differences, trusted, strengths_named, gaps_named):
            if strength >= UNNAMED_MATCH and difference >= AUTO_MARGIN:
                bank = load_bank(db, identity)
                # Unknown groups cannot grow through a chain of progressively weaker bridges.
                with resource.turn(cancelled) if resource else nullcontext(True) as active:
                    if not active:
                        raise Cancelled
                    if bank and float((features[index] @ np.stack([item[1] for item in bank]).T).min()) >= AUTO_MATCH:
                        result[index] = identity
                # Preserve coherent unnamed evidence; regrouping can inspect the
                # whole fragment before transferring it to a confirmed name.
                continue
            if (named_identity is not None and named_identity == identities[index]
                    and named_score >= CONFIRMED_MATCH and named_gap >= AUTO_MARGIN
                    and margins[index] >= AUTO_MARGIN):
                result[index] = named_identity
    return result


def allowed(db, source, target):
    if source == target:
        return False
    if db.execute('SELECT 1 FROM people_separations WHERE first=? AND second=?', tuple(sorted((source, target)))).fetchone():
        return False
    return not db.execute('''SELECT 1 FROM faces s JOIN faces t ON s.image_id=t.image_id
        WHERE s.person=? AND t.person=? AND s.ignored=0 AND t.ignored=0 LIMIT 1''', (source, target)).fetchone()


def hold(db, groups):
    for group, fingerprint in people_history.memberships(db, groups).items():
        if db.execute("SELECT 1 FROM people WHERE id=? AND trim(name)=''", (group,)).fetchone():
            db.execute('INSERT INTO people_auto_hold VALUES (?,?) ON CONFLICT(person) DO UPDATE SET evidence=excluded.evidence', (group, fingerprint))


def destination(db, source, cancelled=lambda: False, resource=None):
    """Every active face must agree; one favorable exemplar cannot merge a group."""
    saved = db.execute('SELECT evidence FROM people_auto_hold WHERE person=?', (source,)).fetchone()
    if saved and saved[0] == people_history.memberships(db, [source])[source]:
        return None
    if db.execute("SELECT 1 FROM faces f JOIN face_decisions d ON d.id=f.id WHERE f.person=? AND d.state='confirmed' AND f.ignored=0 LIMIT 1", (source,)).fetchone():
        return None
    rows = db.execute('''SELECT f.vector FROM faces f JOIN images i ON i.id=f.image_id
        WHERE f.person=? AND f.ignored=0 ORDER BY f.id''', (source,))
    target = None
    while batch := rows.fetchmany(BATCH):
        features = [vector(row[0]) for row in batch]
        if any(feature is None for feature in features):
            return None
        identities = candidates(db, np.stack(features), source, cancelled, resource)
        for identity in identities:
            if identity is None or target not in (None, identity):
                return None
            target = identity
    return target if target and allowed(db, source, target) else None


def merged_references(db, source, target):
    """Merge at most two banks instead of rebuilding a large destination group."""
    bank = load_bank(db, target)
    for face, feature, _ in load_bank(db, source):
        bank = choose(bank, (face, feature, 0))
    save_bank(db, target, bank)
    db.execute('DELETE FROM face_references WHERE person=?', (source,))
    db.execute('DELETE FROM face_reference_dirty WHERE person IN (?,?)', (source, target))
