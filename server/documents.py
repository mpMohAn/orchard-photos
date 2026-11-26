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
