"""Conservative paperwork classification using the existing local visual embeddings."""

# Contrast paperwork with ordinary pictures, rather than returning the nearest pictures for a text query.
PAPERWORK = (
    'a scanned document with printed text',
    'a photograph of a receipt',
    'a photograph of an invoice or bill',
    'a photograph of a certificate',
    'a photograph of an identity card or passport',
    'a photograph of a printed form or letter',
    'a photograph of handwritten notes on paper',
    'a photograph of a ticket or boarding pass',
)
OTHER = (
    'a photograph of people', 'a photograph of a landscape or building',
    'a photograph of an animal', 'a photograph of food',
    'a screenshot of a website or app', 'an illustration or logo',
    'a screenshot of a video game', 'a photograph of a product or object',
)


def classify(matrix, prompts):
    """Bound temporary scores; uncertain images stay outside the collection."""
    import numpy as np

    selected = []
    for start in range(0, len(matrix), 256):
        scores = matrix[start:start + 256] @ prompts.T
        positive = scores[:, :len(PAPERWORK)].max(axis=1)
        negative = scores[:, len(PAPERWORK):].max(axis=1)
        selected.extend((start + int(index)) for index in np.flatnonzero(
            np.isfinite(scores).all(axis=1) & (positive >= .09) & (positive - negative >= .01)))
    return selected


def text_features(encoder, model_key, dimensions):
    """Persist only fixed public prompt vectors; never cache personal image data here."""
    from contextlib import nullcontext
    import hashlib
    import json
    import os
    from pathlib import Path
    import tempfile

    import numpy as np

    prompts = [*PAPERWORK, *OTHER]
    key = hashlib.sha256(json.dumps([model_key, prompts], sort_keys=True).encode()).hexdigest()
    directory = Path(encoder.cache) / 'document-prompts'
    path = directory / f'{key}.json'

    def valid(values):
        return values.shape == (len(prompts), dimensions) and np.isfinite(values).all() and np.allclose(np.linalg.norm(values, axis=1), 1, atol=.001)

    def read():
        try:
            if path.stat().st_size <= len(prompts) * dimensions * 32 + 4096:
                values = np.asarray(json.loads(path.read_text()), dtype=np.float32)
                if valid(values):
                    return values
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        return None

    values = read()
    if values is not None:
        return values
    resource = getattr(encoder, 'inference', None)
    with resource.turn(lambda: False, foreground=True) if resource else nullcontext(True), encoder.lock:
        values = read()
        if values is not None:
            return values
        values = np.asarray(encoder.features(text=prompts), dtype=np.float32)
        if not valid(values):
            raise ValueError('The document model returned invalid text features.')
        temporary = None
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', dir=directory, suffix='.tmp', delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(values.tolist(), stream)
            os.replace(temporary, path)
        except OSError:
            pass  # A read-only model cache still supports classification for this session.
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return values
