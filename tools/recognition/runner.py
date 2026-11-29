"""Run the existing face pipeline offline on an explicitly supplied labeled fixture."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import time

from tools.recognition.scorecard import match_faces, observations


def run(truth, manifest_path, models, threshold=.5):
    import numpy as np
    from PIL import Image

    from server import face_matching, people_history
    from server.faces import MODEL_VERSION, MODELS, FaceEncoder, People

    images = observations(truth, True)
    base = Path(manifest_path).resolve().parent
    directory = Path(models).resolve(strict=True)
    if not directory.is_dir():
        raise ValueError('Choose an existing face-model directory.')
    # Verify before invoking the loader: no download or model-directory creation.
    for _, name, checksum, _ in MODELS:
        with (directory / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
                raise ValueError('Existing face model checksum does not match the shipped model.')
    paths = {}
    hashes = {'enrollment': set(), 'evaluation': set()}
    for key, item in images.items():
        path = item.get('path')
        if not isinstance(path, str) or Path(path).is_absolute():
            raise ValueError('Fixture paths must be relative to the manifest directory.')
        resolved = (base / path).resolve(strict=True)
        if not resolved.is_relative_to(base):
            raise ValueError('Fixture paths must stay inside the manifest directory.')
        with resolved.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        hashes[item['split']].add(digest)
        paths[key] = resolved
    if hashes['enrollment'] & hashes['evaluation']:
        raise ValueError('Enrollment/evaluation contain identical image bytes; use held-out photos.')
    encoder = FaceEncoder(directory)
    previous = os.environ.get('HF_HUB_OFFLINE')
    os.environ['HF_HUB_OFFLINE'] = '1'
    try:
        encoder.load(lambda: False)
    finally:
        if previous is None:
            os.environ.pop('HF_HUB_OFFLINE', None)
        else:
            os.environ['HF_HUB_OFFLINE'] = previous
    predictions = []
    duration, missing_enrollment = 0., 0
    enrolled = {identity: f'{index:016x}' for index, identity in enumerate(truth['enrolled'], 1)}
    reverse = {value: key for key, value in enrolled.items()}
    with closing(sqlite3.connect(':memory:')) as db:
        people_history.setup(db)
        db.executescript('''CREATE TABLE images(id TEXT PRIMARY KEY);
            CREATE TABLE people(id TEXT PRIMARY KEY,name TEXT);
            CREATE TABLE faces(id TEXT PRIMARY KEY,image_id TEXT,person TEXT,box TEXT,vector BLOB,crop BLOB,ignored INTEGER);''')
        db.execute('CREATE TABLE people_separations(first TEXT,second TEXT,PRIMARY KEY(first,second))')
        face_matching.setup(db)
        db.executemany('INSERT INTO people VALUES (?,?)', ((person, person) for person in enrolled.values()))
        # Enroll first, preserving evaluation order. Evaluation labels are never used to assign identities.
        ordered = [item for item in images.values() if item['split'] == 'enrollment'] + [item for item in images.values() if item['split'] == 'evaluation']
        for item in ordered:
            start = time.monotonic()
            with Image.open(paths[item['id']]) as image:
                image.draft('RGB', (1280, 1280))
                found = encoder.encode(image)
            duration += time.monotonic() - start
            db.execute('INSERT INTO images VALUES (?)', (item['id'],))
            if item['split'] == 'enrollment':
                paired = match_faces(item['faces'], [{'box': b} for _, b, _ in found], threshold)
                missing_enrollment += len(item['faces']) - len(paired)
                for index, detection in paired:
                    identity = item['faces'][index]['identity']
                    if identity in enrolled:
                        vector, rect, _ = found[detection]
                        db.execute('INSERT INTO faces VALUES (?,?,?,?,?,?,0)',
                                   (f'enroll-{item["id"]}-{index}', item['id'], enrolled[identity], str(rect), np.asarray(vector, dtype='<f4').tobytes(), b''))
            else:
                faces = []
                for vector, rect, _ in found:
                    # Use the actual production grouping routine in a disposable in-memory catalog.
                    People._store(db, item['id'], vector, rect, b'')
                    group = db.execute('SELECT person FROM faces ORDER BY rowid DESC LIMIT 1').fetchone()[0]
                    faces.append({'box': rect, 'identity': reverse.get(group), 'group': group})
                predictions.append({'id': item['id'], 'faces': faces})
    return {'version': 1, 'images': predictions}, {'model': MODEL_VERSION, 'processingSeconds': round(duration, 4),
                                               'undetectedEnrollmentFaces': missing_enrollment,
                                               'limits': 'Uses existing detector/alignment and People._store, not suggestion/merge UI. '
                                                         'Timing excludes model load and file hashing; image order affects incremental grouping.'}
