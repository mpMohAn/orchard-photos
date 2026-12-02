"""Offline crop-detail comparison. Never opens a catalog or downloads models."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageOps

from server.faces import MODELS, FaceEncoder
from server.scanner import DECODING, PIXEL_BYTES, refuse_oversized
from tools.recognition.scorecard import match_faces, observations

MODES = ('current', 'draft', 'original')


@contextmanager
def source_image(path, mode, max_pixels):
    if mode == 'current':
        yield None
        return
    with Image.open(path) as image:
        refuse_oversized(image)
        if mode == 'draft':
            image.draft('RGB', (1280, 1280))
        if image.width * image.height > max_pixels:
            raise ValueError('Crop source exceeds the experiment pixel budget.')
        with DECODING.hold(image.width * image.height * PIXEL_BYTES):
            upright = ImageOps.exif_transpose(image).convert('RGB')
        try:
            yield upright
        finally:
            upright.close()


def encode_path(encoder, path, mode, max_pixels):
    # Always reproduce the worker's original draft+640 detection input.
    with source_image(path, mode, max_pixels) as source, Image.open(path) as image:
        refuse_oversized(image)
        image.draft('RGB', (1280, 1280))
        return encoder.encode(image, alignment_source=source)


def distribution(values):
    return {'count': len(values), 'minimum': float(min(values)), 'median': float(np.median(values)),
            'maximum': float(max(values))} if values else {'count': 0}


def compare(truth, manifest, models, repeats=3, max_pixels=24_000_000):
    if type(repeats) is not int or not 1 <= repeats <= 10:
        raise ValueError('Use 1–10 repetitions.')
    if type(max_pixels) is not int or not 1 <= max_pixels <= 24_000_000:
        raise ValueError('Pixel budget must be between 1 and 24 million.')
    images = observations(truth, True)
    if not 1 <= len(images) <= 200:
        raise ValueError('Use a small independently labeled slice of at most 200 images.')
    base = Path(manifest).resolve().parent
    paths, hashes = {}, {'enrollment': set(), 'evaluation': set()}
    for key, item in images.items():
        relative = item.get('path')
        if not isinstance(relative, str) or Path(relative).is_absolute():
            raise ValueError('Image paths must be relative to the manifest directory.')
        path = (base / relative).resolve(strict=True)
        if not path.is_relative_to(base) or not path.is_file():
            raise ValueError('Images must stay inside the fixture directory.')
        with path.open('rb') as stream:
            hashes[item['split']].add(hashlib.file_digest(stream, 'sha256').hexdigest())
        # Check headers before any expensive decode or model initialization.
        with Image.open(path) as image:
            refuse_oversized(image)
            if image.width * image.height > max_pixels:
                raise ValueError('Original exceeds the experiment pixel budget; use a smaller fixture.')
        paths[key] = path
    if hashes['enrollment'] & hashes['evaluation']:
        raise ValueError('Identical image bytes cross enrollment and evaluation.')
    directory = Path(models).resolve(strict=True)
    for _, name, checksum, _ in MODELS:
        with (directory / name).open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
                raise ValueError('Existing model checksum mismatch.')
    # Offline mode also blocks a download if files change after verification.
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
    captures = {mode: {} for mode in MODES}
    durations = {mode: [] for mode in MODES}
    drift = {mode: [] for mode in MODES[1:]}
    for turn in range(repeats):
        # Rotate order to reduce systematic filesystem-cache/order bias.
        modes = MODES[turn % 3:] + MODES[:turn % 3]
        for mode in modes:
            start = time.perf_counter()
            for key in images:
                found = encode_path(encoder, paths[key], mode, max_pixels)
                if turn == 0:
                    # Do not retain encoded face crops, even in development.
                    captures[mode][key] = [(vector, box) for vector, box, _ in found]
            durations[mode].append(time.perf_counter() - start)
    baseline = captures['current']
    result = {}
    for mode in MODES:
        annotated, detected, matched, entries = 0, 0, 0, []
        for key, item in images.items():
            found = captures[mode][key]
            current = baseline[key]
            if [box for _, box in found] != [box for _, box in current]:
                raise RuntimeError('Detection changed between crop modes; comparison is invalid.')
            if mode != 'current':
                drift[mode].extend(float(np.dot(a[0], b[0])) for a, b in zip(current, found))
            pairs = match_faces(item['faces'], [{'box': box} for _, box in found], .5)
            annotated += len(item['faces'])
            detected += len(found)
            matched += len(pairs)
            entries.extend((item['split'], key, item['faces'][i]['identity'], found[j][0]) for i, j in pairs)
        same, different = [], []
        enrollment = [row for row in entries if row[0] == 'enrollment']
        evaluation = [row for row in entries if row[0] == 'evaluation']
        if len(enrollment) * len(evaluation) > 100_000:
            raise ValueError('Use a smaller slice: at most 100,000 cross-split face comparisons.')
        for _, _, identity, vector in enrollment:
            for _, _, other, candidate in evaluation:
                (same if identity == other else different).append(float(np.dot(vector, candidate)))
        result[mode] = {'seconds': durations[mode], 'medianSeconds': float(np.median(durations[mode])),
                        'annotatedFaces': annotated, 'detectedFaces': detected, 'matchedBoxes': matched,
                        'genuineCosine': distribution(same), 'impostorCosine': distribution(different)}
        if mode != 'current':
            result[mode]['cosineToCurrent'] = distribution(drift[mode])
    return {'version': 1, 'modes': result, 'maxOriginalPixels': max_pixels,
            'limits': 'Component experiment only; no automatic identity assignment, full-worker replay or accuracy claim. '
                      'Pairs share photos/identities and are correlated. Use independent events and lookalikes, '
                      'calibrate separately, and measure foreground latency/memory before promotion. '
                      'Timing includes repeated decode/detection/crop/embedding; excludes model load and hashing. '
                      'Draft mode uses the actual JPEG draft size, not a guaranteed 1280-pixel bound. '
                      'No photos, names, crops or vectors are written to output.'}


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--truth', required=True, type=Path)
    parser.add_argument('--models', required=True, type=Path)
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    try:
        if args.truth.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('Manifest is too large.')
        result = compare(json.loads(args.truth.read_text()), args.truth, args.models, args.repeats)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        print(json.dumps({'state': 'error', 'reason': 'Invalid fixture, pixel budget or existing models. No catalog changed.'}))
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
