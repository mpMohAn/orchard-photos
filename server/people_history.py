"""Transactional, bounded row deltas for local People corrections."""
import hashlib
import json

TABLES = {
    'people': ('id', 'name'),
    'faces': ('id', 'image_id', 'person', 'ignored'),
    'face_decisions': ('id', 'state'),
    'people_separations': ('first', 'second'),
    'people_deferred': ('target', 'source', 'evidence'),
}
KEYS = {'people': 1, 'faces': 1, 'face_decisions': 1, 'people_separations': 2, 'people_deferred': 2}
LIMIT = 8 * 1024 * 1024


def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS face_decisions(id TEXT PRIMARY KEY,state TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS people_deferred(target TEXT,source TEXT,evidence TEXT,PRIMARY KEY(target,source))')
    db.execute('CREATE TABLE IF NOT EXISTS people_history(id INTEGER PRIMARY KEY AUTOINCREMENT,action TEXT,payload TEXT)')


def evidence(db, target, source, model):
    digest = hashlib.sha256(model.encode())
    for row in db.execute('''SELECT f.id,f.image_id,f.person,f.vector,coalesce(d.state,'saved')
            FROM faces f LEFT JOIN face_decisions d ON d.id=f.id
            JOIN images i ON i.id=f.image_id WHERE f.person IN (?,?) AND f.ignored=0 ORDER BY f.id''', (target, source)):
        for value in row:
            raw = value if isinstance(value, bytes) else str(value).encode()
            digest.update(len(raw).to_bytes(8, 'big'))
            digest.update(raw)
    return digest.hexdigest()


def begin(db):
    # Capture only rows touched by this command, never the complete catalog.
    db.execute('CREATE TEMP TABLE changes(seq INTEGER PRIMARY KEY,t TEXT,b TEXT,a TEXT)')
    for table, columns in TABLES.items():
        def encode(prefix, columns=columns):
            return 'json_array(' + ','.join(f'{prefix}.{column}' for column in columns) + ')'
        for event, before, after in [('INSERT', 'NULL', encode('NEW')), ('DELETE', encode('OLD'), 'NULL'),
                                     ('UPDATE', encode('OLD'), encode('NEW'))]:
            db.execute(f'''CREATE TEMP TRIGGER track_{table}_{event} AFTER {event} ON main.{table}
                BEGIN INSERT INTO changes(t,b,a) VALUES ('{table}',{before},{after}); END''')
    # Crops and vectors are copied only when dismissing a detection, not on group moves.
    db.execute('''CREATE TEMP TRIGGER track_artifacts AFTER UPDATE OF vector,crop ON main.faces
        WHEN OLD.vector IS NOT NEW.vector OR OLD.crop IS NOT NEW.crop
        BEGIN INSERT INTO changes(t,b,a) VALUES ('artifacts',
        json_array(OLD.id,CASE WHEN OLD.vector IS NULL THEN NULL ELSE hex(OLD.vector) END,CASE WHEN OLD.crop IS NULL THEN NULL ELSE hex(OLD.crop) END),
        json_array(NEW.id,CASE WHEN NEW.vector IS NULL THEN NULL ELSE hex(NEW.vector) END,CASE WHEN NEW.crop IS NULL THEN NULL ELSE hex(NEW.crop) END)); END''')


def memberships(db, groups):
    result = {}
    for group in sorted(groups):
        digest = hashlib.sha256()
        for row in db.execute("""SELECT f.id,f.image_id,f.ignored,f.box,f.vector,coalesce(d.state,'saved'),i.id
                FROM faces f LEFT JOIN face_decisions d ON d.id=f.id LEFT JOIN images i ON i.id=f.image_id
                WHERE f.person=? ORDER BY f.id""", (group,)):
            for value in row:
                raw = value if isinstance(value, bytes) else str(value).encode()
                digest.update(len(raw).to_bytes(8, 'big'))
                digest.update(raw)
        result[group] = digest.hexdigest()
    return result


def finish(db, action):
    changes = {}
    groups = set()
    for table, before, after in db.execute('SELECT t,b,a FROM changes ORDER BY seq'):
        before, after = json.loads(before) if before else None, json.loads(after) if after else None
        count = KEYS.get(table, 1)
        key = (table, tuple((before or after)[:count]))
        if key not in changes:
            changes[key] = [table, before, after]
        else:
            changes[key][2] = after
        for row in (before, after):
            if row and table == 'people':
                groups.add(row[0])
            elif row and table == 'faces':
                groups.add(row[2])
    rows = [row for row in changes.values() if row[1] != row[2]]
    if not rows:
        return
    payload = json.dumps({'rows': rows, 'memberships': memberships(db, groups)}, separators=(',', ':'))
    if len(payload.encode()) > LIMIT:
        raise ValueError('This correction is too large to undo safely. Choose a smaller group.')
    db.execute('INSERT INTO people_history(action,payload) VALUES (?,?)', (action, payload))
    # Keep separate manual/automatic stacks under one byte budget.
    for automatic in (False, True):
        while db.execute("SELECT count(*) FROM people_history WHERE (action='automatic')=?", (automatic,)).fetchone()[0] > 20:
            db.execute("DELETE FROM people_history WHERE id=(SELECT min(id) FROM people_history WHERE (action='automatic')=?)", (automatic,))
    while db.execute('SELECT coalesce(sum(length(CAST(payload AS BLOB))),0) FROM people_history').fetchone()[0] > LIMIT:
        db.execute('DELETE FROM people_history WHERE id=(SELECT min(id) FROM people_history)')


def latest(db, automatic=False):
    row = db.execute("SELECT id,action FROM people_history WHERE (action='automatic')=? ORDER BY id DESC LIMIT 1", (automatic,)).fetchone()
    return {'id': row[0], 'action': row[1]} if row else None


def undo(db, expected, automatic=False):
    row = db.execute("SELECT id,payload FROM people_history WHERE (action='automatic')=? ORDER BY id DESC LIMIT 1", (automatic,)).fetchone()
    if not row or type(expected) is not int or row[0] != expected:
        raise ValueError('The latest correction changed. Refresh People before undoing.')
    payload = json.loads(row[1])
    conflict = 'These faces or groups changed after this correction. Undo would overwrite newer work.'
    if memberships(db, payload['memberships']) != payload['memberships']:
        raise ValueError(conflict)
    for table, before, after in payload['rows']:
        columns = TABLES.get(table, ('id', 'vector', 'crop'))
        key = (before or after)[:KEYS.get(table, 1)]
        where = ' AND '.join(f'{column}=?' for column in columns[:len(key)])
        current = db.execute(f'SELECT {",".join(columns)} FROM {"faces" if table == "artifacts" else table} WHERE {where}', key).fetchone()
        if table == 'artifacts' and current:
            current = (current[0], *(value.hex().upper() if value is not None else None for value in current[1:]))
        if (list(current) if current else None) != after:
            raise ValueError(conflict)
        if table == 'faces' and before and not db.execute('SELECT 1 FROM images WHERE id=?', (before[1],)).fetchone():
            raise ValueError('The original photo was removed. This correction cannot be undone.')
    # Validation precedes every write. Failure rolls back the entire command.
    for table, before, after in reversed(payload['rows']):
        columns = TABLES.get(table, ('id', 'vector', 'crop'))
        actual = 'faces' if table == 'artifacts' else table
        key = (before or after)[:KEYS.get(table, 1)]
        where = ' AND '.join(f'{column}=?' for column in columns[:len(key)])
        if before is None:
            db.execute(f'DELETE FROM {actual} WHERE {where}', key)
        elif table in {'faces', 'artifacts'}:
            values = before[1:]
            if table == 'artifacts':
                values = [bytes.fromhex(value) if value is not None else None for value in values]
            db.execute(f'UPDATE faces SET {",".join(f"{column}=?" for column in columns[1:])} WHERE {where}', (*values, *key))
        else:
            db.execute(f'INSERT OR REPLACE INTO {actual}({",".join(columns)}) VALUES ({",".join("?" for _ in columns)})', before)
    db.execute('DELETE FROM people_history WHERE id=?', (row[0],))
    return list(payload['memberships'])
