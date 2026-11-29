"""Evaluate annotated face observations without loading models or altering a catalog."""
from collections import Counter, defaultdict
import math


def box(value):
    if (not isinstance(value, list) or len(value) != 4
            or any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 1 for v in value)
            or value[0] >= value[2] or value[1] >= value[3]):
        raise ValueError('Boxes must be normalized [left,top,right,bottom] in upright image coordinates.')
    return value


def iou(left, right):
    width = max(0, min(left[2], right[2]) - max(left[0], right[0]))
    height = max(0, min(left[3], right[3]) - max(left[1], right[1]))
    intersection = width * height
    def area(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    return intersection / (area(left) + area(right) - intersection)


def match_faces(expected, actual, threshold):
    """Rectangular Hungarian assignment: maximum cardinality, then maximum IoU.

    A dummy column for every truth face permits unmatched faces. The cardinality
    bonus exceeds all possible IoU gains, so a greedy overlap cannot hide a miss.
    """
    if not expected or not actual:
        return []
    weights = [[iou(a['box'], b['box']) for b in actual] for a in expected]
    n, m = len(expected), len(actual) + len(expected)
    bonus = n + 1
    costs = [[-bonus - overlap if overlap >= threshold else 0 for overlap in row] + [0] * n for row in weights]
    u, v, p, way = [0.] * (n + 1), [0.] * (m + 1), [0] * (m + 1), [0] * (m + 1)
    for row in range(1, n + 1):
        p[0] = row
        column = 0
        minimum, used = [float('inf')] * (m + 1), [False] * (m + 1)
        while True:
            used[column] = True
            current = p[column]
            delta, next_column = float('inf'), 0
            for candidate in range(1, m + 1):
                if not used[candidate]:
                    cost = costs[current - 1][candidate - 1] - u[current] - v[candidate]
                    if cost < minimum[candidate]:
                        minimum[candidate], way[candidate] = cost, column
                    if minimum[candidate] < delta:
                        delta, next_column = minimum[candidate], candidate
            for candidate in range(m + 1):
                if used[candidate]:
                    u[p[candidate]] += delta
                    v[candidate] -= delta
                else:
                    minimum[candidate] -= delta
            column = next_column
            if p[column] == 0:
                break
        while column:
            previous = way[column]
            p[column] = p[previous]
            column = previous
    return [(p[c] - 1, c - 1) for c in range(1, len(actual) + 1)
            if p[c] and weights[p[c] - 1][c - 1] >= threshold]


def observations(data, truth=False):
    if not isinstance(data, dict) or type(data.get('version')) is not int or data.get('version') != 1 or not isinstance(data.get('images'), list):
        raise ValueError('Use a version 1 object with an images array.')
    images = {}
    for item in data['images']:
        if not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id'] or item['id'] in images:
            raise ValueError('Every image needs a unique nonempty ID.')
        if not isinstance(item.get('faces'), list) or len(item['faces']) > 200:
            raise ValueError('Each image needs a faces array of at most 200 observations.')
        if truth and item.get('split') not in {'enrollment', 'evaluation'}:
            raise ValueError('Truth images need an enrollment or evaluation split.')
        for face in item['faces']:
            if not isinstance(face, dict):
                raise ValueError('Invalid face observation.')
            box(face.get('box'))
            identity = face.get('identity')
            if truth and (not isinstance(identity, str) or not identity):
                raise ValueError('Truth faces require pseudonymous identities.')
            if not truth:
                for field in ('identity', 'group'):
                    if face.get(field) is not None and (not isinstance(face[field], str) or not face[field]):
                        raise ValueError('Predicted identity/group must be a nonempty string or null.')
            if truth and face.get('size', 'unspecified') not in {'small', 'medium', 'large', 'unspecified'}:
                raise ValueError('Use small, medium or large size labels.')
        images[item['id']] = item
    return images


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def score(truth, predictions, threshold=.5):
    if not 0 < threshold <= 1:
        raise ValueError('IoU threshold must be greater than zero and at most one.')
    expected, actual = observations(truth, True), observations(predictions)
    enrolled = truth.get('enrolled')
    if not isinstance(enrolled, list) or any(not isinstance(x, str) or not x for x in enrolled) or len(set(enrolled)) != len(enrolled):
        raise ValueError('Truth requires unique enrolled pseudonymous identities.')
    enrollment_ids = {f['identity'] for item in expected.values() if item['split'] == 'enrollment' for f in item['faces']}
    if not set(enrolled) <= enrollment_ids:
        raise ValueError('Every enrolled identity requires an enrollment annotation.')
    evaluation = {key: item for key, item in expected.items() if item['split'] == 'evaluation'}
    if not evaluation or set(actual) != set(evaluation):
        raise ValueError('Predictions must cover exactly the evaluation image IDs, including zero-face results.')
    detection = Counter(dict.fromkeys(('expected', 'detected', 'matched', 'missed', 'falseDetections'), 0))
    identities = Counter(dict.fromkeys(('expectedKnown', 'detectedKnown', 'correctKnown', 'wrongKnown',
                                       'unassignedKnown', 'unknownNamed', 'unknownRejected', 'spuriousNamedFaces'), 0))
    sizes = defaultdict(Counter)
    truth_counts, group_counts, cells = Counter(), Counter(), Counter()
    fragments, mixed = defaultdict(set), defaultdict(set)
    for key, item in evaluation.items():
        faces, found = item['faces'], actual[key]['faces']
        matched = match_faces(faces, found, threshold)
        detection.update(expected=len(faces), detected=len(found), matched=len(matched),
                         missed=len(faces) - len(matched), falseDetections=len(found) - len(matched))
        paired = dict(matched)
        matched_actual = {b for _, b in matched}
        identities['spuriousNamedFaces'] += sum(bool(f.get('identity')) for i, f in enumerate(found) if i not in matched_actual)
        for index, face in enumerate(faces):
            size = sizes[face.get('size', 'unspecified')]
            size['expected'] += 1
            known = face['identity'] in enrolled
            if known:
                identities['expectedKnown'] += 1
            if index not in paired:
                continue
            size['matched'] += 1
            prediction = found[paired[index]]
            assigned = prediction.get('identity')
            if known:
                identities['detectedKnown'] += 1
                identities['correctKnown' if assigned == face['identity'] else 'wrongKnown' if assigned else 'unassignedKnown'] += 1
            else:
                identities['unknownNamed' if assigned else 'unknownRejected'] += 1
            # Ungrouped predictions are singletons, never one shared 'unknown' cluster.
            group = ('group', prediction['group']) if prediction.get('group') else ('singleton', key, paired[index])
            identity = face['identity']
            truth_counts[identity] += 1
            group_counts[group] += 1
            cells[identity, group] += 1
            fragments[identity].add(group)
            mixed[group].add(identity)
    def pairs(n):
        return n * (n - 1) // 2
    together = sum(pairs(n) for n in cells.values())
    truth_pairs = sum(pairs(n) for n in truth_counts.values())
    predicted_pairs = sum(pairs(n) for n in group_counts.values())
    assigned = identities['correctKnown'] + identities['wrongKnown'] + identities['unknownNamed'] + identities['spuriousNamedFaces']
    return {'version': 1, 'evaluationImages': len(evaluation), 'iouThreshold': threshold,
            'detection': {**detection, 'precision': ratio(detection['matched'], detection['detected']),
                          'recall': ratio(detection['matched'], detection['expected']),
                          'bySize': {key: {'expected': value['expected'], 'matched': value['matched'], 'recall': ratio(value['matched'], value['expected'])} for key, value in sorted(sizes.items())}},
            'identity': {**identities, 'assignmentPrecision': ratio(identities['correctKnown'], assigned),
                         'knownRecallEndToEnd': ratio(identities['correctKnown'], identities['expectedKnown'])},
            'groupingDetectedFacesOnly': {'trueSamePairs': truth_pairs, 'predictedSamePairs': predicted_pairs,
                                         'correctSamePairs': together, 'precision': ratio(together, predicted_pairs),
                                         'recall': ratio(together, truth_pairs),
                                         'fragmentedIdentities': sum(len(x) > 1 for x in fragments.values()),
                                         'mixedGroups': sum(len(x) > 1 for x in mixed.values())},
            'limits': 'Aggregate observations only; null means no denominator. Grouping excludes undetected faces. '
                      'External predictions do not prove preprocessing parity or model accuracy. Keep evaluation events out of enrollment.'}
