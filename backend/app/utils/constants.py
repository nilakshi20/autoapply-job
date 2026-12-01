"""Tunable thresholds for duplicate detection (0-100 scales unless noted).

Bias: when unsure, treat as a duplicate and SKIP. Skipping a real opening
costs little; applying twice to the same company/role is what we must avoid.
"""

# Company names are considered the same above this rapidfuzz ratio
COMPANY_MATCH_MIN = 90

# Titles at or above this token_sort_ratio are the same role
TITLE_MATCH_STRONG = 92
# Titles in [BORDERLINE, STRONG) need similar descriptions to count as the same
TITLE_MATCH_BORDERLINE = 80
# Completely reworded title, but the same company and a near-identical description
TITLE_MATCH_WITH_IDENTICAL_DESC = 60

# Description cosine similarity (0-1)
DESC_SIMILAR = 0.80
DESC_NEAR_IDENTICAL = 0.95
