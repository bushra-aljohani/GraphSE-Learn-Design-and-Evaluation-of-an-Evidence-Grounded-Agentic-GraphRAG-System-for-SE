"""Small transparent agreement helpers for two independent reviewers."""

def cohens_kappa(left, right):
    if len(left) != len(right) or not left:
        raise ValueError('Two equal non-empty rating lists are required')
    labels = set(left) | set(right)
    n = len(left)
    observed = sum((a == b for a, b in zip(left, right))) / n
    expected = sum((left.count(label) / n * (right.count(label) / n) for label in labels))
    return 1.0 if expected == 1 and observed == 1 else (observed - expected) / (1 - expected)

def raw_agreement(left, right):
    if len(left) != len(right) or not left:
        raise ValueError('Two equal non-empty rating lists are required')
    return sum((a == b for a, b in zip(left, right))) / len(left)
