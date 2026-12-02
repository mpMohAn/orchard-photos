"""Opt-in local face detection, embeddings, and editable per-workspace people."""
from contextlib import nullcontext
import hashlib
import io
import json
import os
import secrets
import threading
import unicodedata
import urllib.request

import numpy as np
from PIL import Image

from server import face_matching, people_history
from server.cache import connect
from server.scanner import refuse_oversized, scaled

MODELS = (
    ('face_detection_yunet', 'face_detection_yunet_2023mar.onnx', '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4', 232589),
    ('face_recognition_sface', 'face_recognition_sface_2021dec.onnx', '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79', 38696353),
)
MODEL_VERSION = 'yunet-2023mar-sface-2021dec-v1'
MATCH = .55


class FaceEncoder:
    def __init__(self, directory):
        self.directory = directory
        self.detector = self.recognizer = None

    def load(self, cancelled, resource=None):
        import onnxruntime as ort

        self.directory.mkdir(parents=True, exist_ok=True)
        paths = []
        for family, name, checksum, limit in MODELS:
            path = self.directory / name
            if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
                if cancelled():
                    return False
                if os.environ.get('HF_HUB_OFFLINE') == '1':
                    raise RuntimeError('Face models are unavailable in offline mode.')
                temporary = path.with_suffix('.' + secrets.token_hex(6) + '.part')
                try:
                    url = f'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/{family}/{name}'
                    digest = hashlib.sha256()
                    received = 0
                    with urllib.request.urlopen(url, timeout=30) as response, temporary.open('wb') as output:
                        while chunk := response.read(262144):
                            if cancelled():
                                return False
                            received += len(chunk)
                            if received > limit:
                                raise RuntimeError('The face model download was larger than expected.')
                            digest.update(chunk)
                            output.write(chunk)
                    if received != limit or digest.hexdigest() != checksum:
                        raise RuntimeError('Face model verification failed. Retry setup.')
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            paths.append(path)
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        options.add_session_config_entry('session.intra_op.allow_spinning', '0')
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        with resource.turn(cancelled) if resource else nullcontext(True) as active:
            if not active:
                return False
            self.detector, self.recognizer = [ort.InferenceSession(str(path), options, providers=['CPUExecutionProvider']) for path in paths]
        return True

    def encode(self, original, cancelled=lambda: False, resource=None, *, alignment_source=None):
        # An explicit upright source is used only by the offline crop experiment.
        # Normal indexing retains its existing pixels and model version.
        refuse_oversized(original)
        image = scaled(original, 640).convert('RGB')
        width, height = image.size
        canvas = np.zeros((640, 640, 3), np.float32)
        canvas[:height, :width] = np.asarray(image)[:, :, ::-1]
        with resource.turn(cancelled) if resource else nullcontext(not cancelled()) as active:
            if not active:
                raise face_matching.Cancelled
            outputs = self.detector.run(None, {self.detector.get_inputs()[0].name: canvas.transpose(2, 0, 1)[None]})
        data = dict(zip([value.name for value in self.detector.get_outputs()], outputs))
        candidates = []
        for stride in (8, 16, 32):
            scores = np.sqrt(np.clip(data[f'cls_{stride}'].reshape(-1), 0, 1) * np.clip(data[f'obj_{stride}'].reshape(-1), 0, 1))
            for index in np.flatnonzero(scores >= .85):
                grid = np.array([index % (640 // stride), index // (640 // stride)])
                box = data[f'bbox_{stride}'].reshape(-1, 4)[index]
                centre = (box[:2] + grid) * stride
                size = np.exp(np.clip(box[2:], -10, 10)) * stride
                rect = np.r_[centre - size / 2, centre + size / 2]
                if min(size) < 20 or centre[0] >= width or centre[1] >= height:
                    continue
                landmarks = (data[f'kps_{stride}'].reshape(-1, 5, 2)[index] + grid) * stride
                candidates.append((float(scores[index]), rect, landmarks))
        kept = []
        for score, rect, landmarks in sorted(candidates, key=lambda value: -value[0])[:500]:
            area = np.prod(rect[2:] - rect[:2])
            if any(self.overlap(rect, previous[1], area) > .3 for previous in kept):
                continue
            kept.append((score, rect, landmarks))
            if len(kept) == 100:
                break
        result = []
        target = np.array([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]])
        for _, rect, source in kept:
            if cancelled():
                raise face_matching.Cancelled
            # Inverse similarity transform maps aligned output pixels to source pixels.
            src = source - source.mean(0)
            dst = target - target.mean(0)
            u, singular, vt = np.linalg.svd(dst.T @ src / 5)
            sign = np.diag([1, np.sign(np.linalg.det(u @ vt))])
            rotation = u @ sign @ vt
            scale = (singular * np.diag(sign)).sum() / (src * src).sum() * 5
            if not np.isfinite(scale) or scale <= 0:
                continue
            inverse = np.linalg.inv(scale * rotation)
            offset = source.mean(0) - inverse @ target.mean(0)
            sampling = image if alignment_source is None else alignment_source
            affine = np.column_stack((inverse, offset))
            if alignment_source is not None:
                # Each axis uses its actual decoded size, including resize rounding.
                affine = affine * np.array([sampling.width / width, sampling.height / height])[:, None]
            aligned = sampling.transform((112, 112), Image.Transform.AFFINE, affine.reshape(-1), Image.Resampling.BILINEAR)
            pixels = np.asarray(aligned, dtype=np.float32).transpose(2, 0, 1)[None]
            with resource.turn(cancelled) if resource else nullcontext(not cancelled()) as active:
                if not active:
                    raise face_matching.Cancelled
                vector = self.recognizer.run(None, {self.recognizer.get_inputs()[0].name: pixels})[0].reshape(-1).astype('<f4')
            norm = np.linalg.norm(vector)
            if not np.isfinite(norm) or norm == 0:
                continue
            crop = io.BytesIO()
            aligned.save(crop, 'WEBP', quality=85)
            result.append((vector / norm, (rect / [width, height, width, height]).clip(0, 1).tolist(), crop.getvalue()))
        return result

    @staticmethod
    def overlap(first, second, area):
        intersection = np.maximum(0, np.minimum(first[2:], second[2:]) - np.maximum(first[:2], second[:2])).prod()
        return intersection / max(1, area + np.prod(second[2:] - second[:2]) - intersection)


class People:
    def __init__(self, library):
        self.library = library
        self.lock = threading.RLock()
        self.worker_lock = threading.Lock()
        self.generation = 0
        self.state = 'off'
        self.error = ''
        with connect(library.directory) as db:
            db.execute('CREATE TABLE IF NOT EXISTS people_settings (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER, paused INTEGER, version TEXT)')
            db.execute('INSERT OR IGNORE INTO people_settings VALUES (1,0,0,?)', (MODEL_VERSION,))
            db.execute('CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT "")')
            db.execute('CREATE TABLE IF NOT EXISTS faces (id TEXT PRIMARY KEY, image_id TEXT, person TEXT, box TEXT, vector BLOB, crop BLOB, ignored INTEGER DEFAULT 0)')
            db.execute('CREATE INDEX IF NOT EXISTS faces_person ON faces(person)')
            db.execute('CREATE INDEX IF NOT EXISTS faces_image ON faces(image_id)')
            db.execute('CREATE TABLE IF NOT EXISTS faces_processed (image_id TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE IF NOT EXISTS people_separations (first TEXT, second TEXT, PRIMARY KEY(first,second))')
            people_history.setup(db)
            face_matching.setup(db)
            settings = db.execute('SELECT enabled,paused,version FROM people_settings').fetchone()
        self.enabled, self.paused = map(bool, settings[:2])
        self.compatible = settings[2] == MODEL_VERSION
        if not self.compatible:
            self.enabled = False
            self.state, self.error = 'error', 'Existing face data uses another model version. Clear face data explicitly before setting up this version.'

    def status(self):
        with self.lock, connect(self.library.directory, rows=True) as db:
            db.execute('DELETE FROM faces WHERE image_id NOT IN (SELECT id FROM images)')
            db.execute('DELETE FROM faces_processed WHERE image_id NOT IN (SELECT id FROM images)')
            db.execute('DELETE FROM face_decisions WHERE id NOT IN (SELECT id FROM faces)')
            processed = db.execute('SELECT count(*) FROM faces_processed').fetchone()[0]
            total = db.execute('SELECT count(*) FROM images').fetchone()[0]
            groups = [dict(row) for row in db.execute('''SELECT p.id,p.name,count(DISTINCT f.image_id) AS photos,min(f.id) AS cover
                FROM people p JOIN faces f ON f.person=p.id WHERE f.ignored=0 GROUP BY p.id ORDER BY photos DESC,p.id''')]
            groups.sort(key=lambda person: (not bool(person['name'].strip()), person['name'].casefold(), -person['photos'], person['id']))
            return {'enabled': self.enabled, 'paused': self.paused, 'state': self.state, 'error': self.error, 'processed': processed, 'total': total, 'people': groups, 'undo': people_history.latest(db), 'autoUndo': people_history.latest(db, automatic=True)}

    def start(self):
        if self.compatible and self.enabled and not self.paused and not self.library.closed.is_set() and self.worker_lock.acquire(blocking=False):
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        generation = self.generation
        def cancelled():
            return self.library.closed.is_set() or not self.enabled or self.paused or self.generation != generation
        encoder = FaceEncoder(self.library.semantic.encoder.cache / 'faces')
        interrupted = True
        try:
            with connect(self.library.directory) as db:
                pending = db.execute('SELECT 1 FROM images WHERE id NOT IN (SELECT image_id FROM faces_processed) LIMIT 1').fetchone()
            if not pending:
                self._regroup(cancelled)
                self.state, self.error = 'ready', ''
                interrupted = False
                return
            self.state, self.error = 'loading', ''
            if not encoder.load(cancelled, self.library.inference) or cancelled():
                return
            self.state = 'indexing'
            while not cancelled():
                if self.library.scan_lock.locked() or self.library.layout.status()['state'] == 'computing':
                    self.state = 'waiting'
                    self.library.closed.wait(.1)
                    continue
                with connect(self.library.directory) as db:
                    row = db.execute('SELECT id FROM images WHERE id NOT IN (SELECT image_id FROM faces_processed) ORDER BY id LIMIT 1').fetchone()
                if not row:
                    break
                self._references(cancelled)
                image_id = row[0]
                path = self.library.original(image_id)
                if path is None:
                    raise RuntimeError('A photo is unavailable. Reconnect its folder and resume.')
                with path.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != image_id:
                        raise RuntimeError('A photo changed. Rescan the library before resuming People indexing.')
                    stream.seek(0)
                    with Image.open(stream) as image:
                        image.draft('RGB', (1280, 1280))
                        self.state = 'waiting'
                        self.state = 'indexing'
                        found = encoder.encode(image, cancelled=cancelled, resource=self.library.inference)
                choices, epoch = self._photo_matches(found, cancelled)
                with self.lock, connect(self.library.directory) as db:
                    db.execute('BEGIN IMMEDIATE')
                    if cancelled():
                        break
                    if db.execute('SELECT value FROM face_match_revision WHERE id=1').fetchone()[0] != epoch:
                        choices = [None] * len(found)
                    for (vector, box, crop), choice in zip(found, choices):
                        self._store(db, image_id, vector, box, crop, prepared=True, choice=choice)
                    db.execute('INSERT OR IGNORE INTO faces_processed VALUES (?)', (image_id,))
                if found:
                    self.library.revision += 1
            if not cancelled():
                self._regroup(cancelled)
                self.state = 'ready'
                interrupted = False
        except face_matching.Cancelled:
            pass
        except Exception:
            self.state, self.error = 'error', 'People indexing stopped. Check that the folder is available and resume. Model setup needs an internet connection once.'
        finally:
            del encoder
            self.worker_lock.release()
            if cancelled():
                self.state = 'paused' if self.enabled else 'off'
            if interrupted and self.state != 'error' and self.enabled and not self.paused and not self.library.closed.is_set():
                self.start()

    def _photo_matches(self, found, cancelled):
        with connect(self.library.directory) as db:
            db.execute('BEGIN')
            epoch = db.execute('SELECT value FROM face_match_revision WHERE id=1').fetchone()[0]
            if not found or db.execute('SELECT 1 FROM face_reference_dirty LIMIT 1').fetchone():
                return [None] * len(found), epoch
            return face_matching.candidates(db, np.stack([item[0] for item in found]),
                                            cancelled=cancelled, resource=self.library.inference), epoch

    def _references(self, cancelled):
        with connect(self.library.directory) as db:
            if not db.execute('SELECT 1 FROM face_reference_dirty LIMIT 1').fetchone():
                return
        self.state = 'grouping'
        while not cancelled():
            with self.library.inference.turn(cancelled) as active:
                if not active:
                    raise face_matching.Cancelled
                with self.lock, connect(self.library.directory) as db:
                    if not face_matching.refresh(db, cancelled):
                        return
            self.library.closed.wait(.01)
        raise face_matching.Cancelled

    def _regroup(self, cancelled):
        while not cancelled():
            self._references(cancelled)
            self.state = 'grouping'
            # Compute in a read snapshot without the People lock or a write reservation.
            with connect(self.library.directory) as db:
                db.execute('BEGIN')
                if db.execute('SELECT 1 FROM face_reference_dirty LIMIT 1').fetchone():
                    continue
                epoch = db.execute('SELECT value FROM face_match_revision WHERE id=1').fetchone()[0]
                row = db.execute("SELECT j.person FROM people_group_jobs j LEFT JOIN people p ON p.id=j.person ORDER BY j.person LIMIT 1").fetchone()
                if not row:
                    return
                source = row[0]
                named = db.execute('SELECT name FROM people WHERE id=?', (source,)).fetchone()
                target = face_matching.destination(db, source, cancelled, self.library.inference) if named and not named[0].strip() else None
                if target:
                    deferred = db.execute('SELECT evidence FROM people_deferred WHERE target=? AND source=?', (target, source)).fetchone()
                    if deferred and deferred[0] == people_history.evidence(db, target, source, MODEL_VERSION):
                        target = None
            with self.lock, connect(self.library.directory) as db:
                db.execute('BEGIN IMMEDIATE')
                if cancelled():
                    return
                if db.execute('SELECT value FROM face_match_revision WHERE id=1').fetchone()[0] != epoch:
                    continue
                if target:
                    db.execute('PRAGMA secure_delete=ON')
                    # Automatic decisions remain reversible without hiding manual Undo.
                    db.execute('SAVEPOINT grouping')
                    people_history.begin(db)
                    db.execute("INSERT INTO face_decisions SELECT id,'automatic' FROM faces WHERE person=? AND ignored=0 ON CONFLICT(id) DO UPDATE SET state='automatic'", (source,))
                    self._merge_groups(db, source, target)
                    face_matching.merged_references(db, source, target)
                    try:
                        people_history.finish(db, 'automatic')
                    except ValueError:
                        db.execute('ROLLBACK TO grouping')
                        target = None  # Leave an oversized group for explicit review.
                    db.execute('RELEASE grouping')
                db.execute('DELETE FROM people_group_jobs WHERE person=?', (source,))
            if target:
                self.library.revision += 1
            self.library.closed.wait(.02)

    @staticmethod
    def _store(db, image_id, vector, box, crop, prepared=False, choice=False):
        # Offline callers can prepare synchronously. The worker commits/yields per page.
        if not prepared:
            while face_matching.refresh(db):
                pass
        feature = face_matching.vector(vector.astype('<f4').tobytes())
        person = choice if isinstance(choice, str) else None
        if choice is False and feature is not None and not db.execute('SELECT 1 FROM face_reference_dirty LIMIT 1').fetchone():
            candidate = face_matching.candidates(db, feature[None, :])[0]
            occupied = db.execute('SELECT 1 FROM faces WHERE image_id=? AND person=? AND ignored=0', (image_id, candidate)).fetchone()
            if candidate and not occupied:
                person = candidate
        if person and db.execute('SELECT 1 FROM faces WHERE image_id=? AND person=? AND ignored=0', (image_id, person)).fetchone():
            person = None
        person = person or secrets.token_hex(8)
        db.execute('INSERT OR IGNORE INTO people(id) VALUES (?)', (person,))
        face = secrets.token_hex(12)
        db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)', (face, image_id, person, json.dumps(box), vector.astype('<f4').tobytes(), crop))
        db.execute('INSERT INTO face_decisions VALUES (?,?)', (face, 'automatic'))
        if feature is not None:
            face_matching.remember(db, face, person, feature)
        if db.execute("SELECT 1 FROM people WHERE id=? AND trim(name)<>''", (person,)).fetchone():
            face_matching.schedule(db)

    def members(self, person):
        with self.lock, connect(self.library.directory, rows=True) as db:
            return [dict(row) for row in db.execute('''SELECT f.id,f.image_id,f.box,f.person,p.name,coalesce(d.state,'saved') AS decision FROM faces f JOIN people p ON p.id=f.person LEFT JOIN face_decisions d ON d.id=f.id
                WHERE f.person=? AND f.ignored=0 AND f.image_id IN (SELECT id FROM images) ORDER BY f.image_id,f.id''', (person,))]

    @staticmethod
    def _similarities(features, references):
        """Bound temporary cosine matrices while comparing every saved exemplar."""
        scores = np.full(len(features), -1.)
        for start in range(0, len(features), 128):
            batch = features[start:start + 128]
            best = np.full(len(batch), -1.)
            for offset in range(0, len(references), 256):
                best = np.maximum(best, (batch @ references[offset:offset + 256].T).max(axis=1))
            scores[start:start + len(batch)] = best
        return scores

    def suggestions(self, person):
        """Review uses all exemplars, streamed without holding the mutation lock."""
        def features(db, identity):
            return db.execute('''SELECT f.id,f.vector FROM faces f JOIN images i ON i.id=f.image_id
                WHERE f.person=? AND f.ignored=0 ORDER BY f.id''', (identity,))

        def valid(db, identity):
            found = False
            for _, stored in features(db, identity):
                if face_matching.vector(stored) is None:
                    return False
                found = True
            return found

        def compare(db, queries, identity):
            best = np.full(len(queries), -1.)
            cursor = features(db, identity)
            while rows := cursor.fetchmany(256):
                references = np.stack([face_matching.vector(row[1]) for row in rows])
                with self.library.inference.turn(self.library.closed.is_set, foreground=True) as active:
                    if not active:
                        raise ValueError('This library was closed. Open People in the current library.')
                    best = np.maximum(best, (queries @ references.T).max(axis=1))
            return best

        with connect(self.library.directory) as db:
            db.execute('BEGIN')
            target = db.execute('SELECT name FROM people WHERE id=?', (person,)).fetchone()
            if not target or not target[0].strip():
                raise ValueError('Choose a named person.')
            named = [identity for identity, in db.execute("SELECT id FROM people WHERE trim(name)<>'' ORDER BY id") if valid(db, identity)]
            if person not in named:
                return {'items': [], 'total': 0}
            items, total = [], 0
            for source, in db.execute("SELECT id FROM people WHERE trim(name)='' ORDER BY id"):
                if not face_matching.allowed(db, source, person):
                    continue
                deferred = db.execute('SELECT evidence FROM people_deferred WHERE target=? AND source=?', (person, source)).fetchone()
                if deferred and deferred[0] == people_history.evidence(db, person, source, MODEL_VERSION):
                    continue
                cursor = features(db, source)
                confidence, preview, acceptable = 1., [], False
                while rows := cursor.fetchmany(128):
                    vectors = [face_matching.vector(row[1]) for row in rows]
                    if any(vector is None for vector in vectors):
                        acceptable = False
                        break
                    queries = np.stack(vectors)
                    scores = compare(db, queries, person)
                    rivals = np.full(len(queries), -1.)
                    for identity in named:
                        if identity != person:
                            rivals = np.maximum(rivals, compare(db, queries, identity))
                    if float(scores.min()) < MATCH or float((scores - rivals).min()) < .06:
                        acceptable = False
                        break
                    acceptable = True
                    confidence = min(confidence, float(scores.min()))
                    preview = sorted([*preview, *((float(score), row[0]) for row, score in zip(rows, scores))])[:3]
                if acceptable:
                    total += 1
                    photos = db.execute('''SELECT count(DISTINCT f.image_id) FROM faces f JOIN images i ON i.id=f.image_id
                        WHERE f.person=? AND f.ignored=0''', (source,)).fetchone()[0]
                    items.append({'id': source, 'photos': photos, 'cover': preview[0][1],
                                  'faces': [face for _, face in preview], 'score': confidence})
                    items = sorted(items, key=lambda item: (-item['score'], item['id']))[:24]
            return {'items': items, 'total': total}

    def crop(self, face):
        with self.lock, connect(self.library.directory) as db:
            row = db.execute('SELECT crop FROM faces WHERE id=? AND ignored=0', (face,)).fetchone()
            return row[0] if row else None


    @staticmethod
    def _merge_groups(db, source, target):
        if source != target:
            blocked = db.execute('SELECT first,second FROM people_separations WHERE first=? OR second=?', (source, source)).fetchall()
            db.execute('DELETE FROM people_separations WHERE first=? OR second=?', (source, source))
            for first, second in blocked:
                other = second if first == source else first
                if other != target:
                    db.execute('INSERT OR IGNORE INTO people_separations VALUES (?,?)', tuple(sorted((target, other))))
            db.execute('UPDATE faces SET person=? WHERE person=?', (target, source))
            db.execute('DELETE FROM people WHERE id=?', (source,))

    def named(self, value):
        """Resolve a complete saved name using the same normalization as naming."""
        if not 1 <= len(' '.join(value.split())) <= 80:
            return []
        with self.lock, connect(self.library.directory) as db:
            return self._named_groups(db, value)[1]

    @staticmethod
    def _named_groups(db, value):
        if not isinstance(value, str):
            raise ValueError('Use a name of 1–80 characters.')
        name = ' '.join(value.split())
        if not 1 <= len(name) <= 80:
            raise ValueError('Use a name of 1–80 characters.')
        key = unicodedata.normalize('NFKC', name).casefold()
        matches = [person for person, stored in db.execute('SELECT id,name FROM people ORDER BY id')
                   if unicodedata.normalize('NFKC', ' '.join(stored.split())).casefold() == key]
        return name, matches

    @classmethod
    def _name_group(cls, db, source, value):
        if not isinstance(source, str) or not db.execute('SELECT 1 FROM people WHERE id=?', (source,)).fetchone():
            raise ValueError('Choose an existing person.')
        name, matches = cls._named_groups(db, value)
        target = source if source in matches or not matches else matches[0]
        if target == source:
            db.execute('UPDATE people SET name=? WHERE id=?', (name, target))
        for group in set([source, *matches]):
            cls._merge_groups(db, group, target)
        return target

    def update(self, values):
        if not isinstance(values, dict):
            raise ValueError('Choose a supported People action.')
        action = values.get('action')
        selected_person = None
        if action in {'enable', 'resume'} and not self.compatible:
            raise ValueError('Clear the older face data explicitly before enabling this model version.')
        with self.lock, connect(self.library.directory) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('PRAGMA secure_delete=ON')
            manual = action in {'name', 'match', 'reject', 'defer', 'merge', 'assign', 'separate', 'ignore'}
            confirmed = []
            if manual:
                people_history.begin(db)
                sources = ([values.get('person')] if action == 'name' else [values.get('source')] if action == 'merge'
                           else values.get('sources', []) if action == 'match' else [])
                if isinstance(sources, list) and all(isinstance(source, str) for source in sources):
                    for source in sources:
                        confirmed.extend(row[0] for row in db.execute('SELECT id FROM faces WHERE person=? AND ignored=0', (source,)))
                if action == 'assign' and isinstance(values.get('face'), str):
                    row = db.execute('SELECT person FROM faces WHERE id=?', (values.get('face'),)).fetchone()
                    if row:
                        confirmed = [item[0] for item in db.execute('SELECT id FROM faces WHERE person=? AND ignored=0', (row[0],))] if values.get('scope') == 'group' else [values.get('face')]
                elif action == 'separate':
                    confirmed = [values.get('face')]
            enabled, paused = self.enabled, self.paused
            if action == 'undo':
                restored = people_history.undo(db, values.get('id'), automatic=values.get('automatic') is True)
                face_matching.hold(db, restored)
            elif action == 'enable':
                if values.get('consent') is not True:
                    raise ValueError('Confirm local face processing before enabling People.')
                enabled, paused = True, False
            elif action == 'pause':
                paused = True
            elif action == 'resume':
                if not self.enabled:
                    raise ValueError('Enable People first.')
                paused = False
            elif action == 'clear':
                if values.get('confirmed') is not True:
                    raise ValueError('Confirm clearing face data.')
                db.execute('PRAGMA secure_delete=ON')
                enabled, paused = False, False
                db.execute('UPDATE people_settings SET version=? WHERE id=1', (MODEL_VERSION,))
                for table in ('faces', 'people', 'faces_processed', 'people_separations', 'face_decisions', 'people_deferred', 'people_history', 'face_references', 'face_reference_dirty', 'people_group_jobs', 'people_auto_hold'):
                    db.execute(f'DELETE FROM {table}')
            elif action == 'name':
                selected_person = self._name_group(db, values.get('person'), values.get('name'))
            elif action in {'match', 'reject', 'defer'}:
                target = values.get('target')
                sources = values.get('sources')
                if not isinstance(target, str) or not isinstance(sources, list) or not 1 <= len(sources) <= 24 or any(not isinstance(source, str) for source in sources):
                    raise ValueError('Choose up to 24 possible matches.')
                sources = list(dict.fromkeys(sources))
                named = db.execute('SELECT name FROM people WHERE id=?', (target,)).fetchone()
                if not named or not named[0].strip():
                    raise ValueError('Choose a named person.')
                for source in sources:
                    row = db.execute('SELECT name FROM people WHERE id=?', (source,)).fetchone()
                    if source == target or not row or row[0].strip():
                        raise ValueError('A group changed. Review the possible matches again.')
                for source in sources:
                    if action == 'match':
                        self._merge_groups(db, source, target)
                    elif action == 'defer':
                        db.execute('INSERT INTO people_deferred VALUES (?,?,?) ON CONFLICT(target,source) DO UPDATE SET evidence=excluded.evidence', (target, source, people_history.evidence(db, target, source, MODEL_VERSION)))
                    else:
                        db.execute('INSERT OR IGNORE INTO people_separations VALUES (?,?)', tuple(sorted((source, target))))
                selected_person = target
            elif action == 'merge':
                source, target = values.get('source'), values.get('target')
                if source == target or db.execute('SELECT count(*) FROM people WHERE id IN (?,?)', (source, target)).fetchone()[0] != 2:
                    raise ValueError('Choose two different people.')
                if not db.execute('SELECT name FROM people WHERE id=?', (target,)).fetchone()[0].strip():
                    raise ValueError('Choose a named person to merge into.')
                self._merge_groups(db, source, target)
                selected_person = target
            elif action in {'separate', 'ignore', 'assign'}:
                face = values.get('face')
                if not isinstance(face, str) or not db.execute('SELECT 1 FROM faces WHERE id=? AND ignored=0', (face,)).fetchone():
                    raise ValueError('Choose a detected face.')
                if action == 'assign':
                    scope = values.get('scope', 'face')
                    if not isinstance(scope, str) or scope not in {'face', 'group'}:
                        raise ValueError('Choose whether to apply this to a face or its group.')
                    source = db.execute('SELECT person FROM faces WHERE id=?', (face,)).fetchone()[0]
                    person = values.get('person')
                    if person:
                        if not isinstance(person, str) or not db.execute('SELECT 1 FROM people WHERE id=?', (person,)).fetchone():
                            raise ValueError('Choose an existing person.')
                        if scope == 'group':
                            self._merge_groups(db, source, person)
                    elif scope == 'group':
                        person = self._name_group(db, source, values.get('name'))
                    else:
                        name, matches = self._named_groups(db, values.get('name'))
                        if matches:
                            person = self._name_group(db, matches[0], name)
                        else:
                            person = secrets.token_hex(8)
                            db.execute('INSERT INTO people(id,name) VALUES (?,?)', (person, name))
                    if scope == 'face':
                        db.execute('UPDATE faces SET person=? WHERE id=?', (person, face))
                    selected_person = person
                elif action == 'ignore':
                    db.execute('UPDATE faces SET ignored=1,vector=NULL,crop=NULL WHERE id=?', (face,))
                else:
                    source = db.execute('SELECT person FROM faces WHERE id=?', (face,)).fetchone()[0]
                    person = secrets.token_hex(8)
                    db.execute('INSERT INTO people(id) VALUES (?)', (person,))
                    db.execute('UPDATE faces SET person=? WHERE id=?', (person, face))
                    blocked = db.execute('SELECT first,second FROM people_separations WHERE first=? OR second=?', (source, source)).fetchall()
                    db.execute('INSERT OR IGNORE INTO people_separations VALUES (?,?)', tuple(sorted((source, person))))
                    for first, second in blocked:
                        other = second if first == source else first
                        db.execute('INSERT OR IGNORE INTO people_separations VALUES (?,?)', tuple(sorted((other, person))))
            else:
                raise ValueError('Choose a supported People action.')
            for face in confirmed:
                db.execute('INSERT INTO face_decisions VALUES (?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state', (face, 'confirmed'))
            if manual:
                people_history.finish(db, action)
                face_matching.schedule(db)
            db.execute('UPDATE people_settings SET enabled=?,paused=? WHERE id=1', (enabled, paused))
            db.commit()
            self.enabled, self.paused = enabled, paused
            if action == 'clear':
                self.state, self.error = 'off', ''
                self.compatible = True
                self.generation += 1
        self.library.revision += 1
        if action in {'enable', 'resume'} or (self.enabled and not self.paused and (manual or action == 'undo')):
            self.start()
        result = self.status()
        if selected_person:
            result['selectedPerson'] = selected_person
        return result
