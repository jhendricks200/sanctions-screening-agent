"""Risk-appetite profiles: the gate's loose, standard and strict levels under plain names."""

PROFILES = (
    {"id": "aggressive", "label": "Aggressive", "strictness": "loose",
     "description": "Fewer uncertainty holds. A missing birth date can be resolved by a clear nationality mismatch."},
    {"id": "balanced", "label": "Balanced", "strictness": "standard",
     "description": "Default policy. Hold close identities with missing birth dates; a definite birth-date mismatch can rule out a candidate."},
    {"id": "conservative", "label": "Conservative", "strictness": "strict",
     "description": "More uncertainty holds. A close name with matching nationality remains held even when birth dates differ."},
)
PROFILE_BY_ID = {p["id"]: p for p in PROFILES}


def profile_for(value):
    if not isinstance(value, str) or value not in PROFILE_BY_ID:
        raise ValueError("Choose aggressive, balanced, or conservative.")
    return PROFILE_BY_ID[value]
