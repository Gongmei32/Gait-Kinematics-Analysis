
"""
AEGIS-GAIT | GNDD Reference Dataset Loader
------------------------------------------
Loads GNDD participant metadata and gait time-series data.

Dataset:
Gait in Neurodegenerative Disease Database (GNDD), v1.0.0

This module is independent of the live camera and MediaPipe pipeline.
"""

from pathlib import Path
from functools import lru_cache

import numpy as np


# =========================================================
# DATASET CONFIGURATION
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[2]

DATASET_ROOT = (
    PROJECT_ROOT
    / "DATASET"
    / "gait-in-neurodegenerative-disease-database-1.0.0"
)

METADATA_FILE = DATASET_ROOT / "subject-description.txt"

DATASET_NAME = "Gait in Neurodegenerative Disease Database"
DATASET_VERSION = "1.0.0"

# Exact column order of the headerless GNDD .ts files.
TS_COLUMNS = [
    "elapsed_time_s",
    "left_stride_s",
    "right_stride_s",
    "left_swing_s",
    "right_swing_s",
    "left_swing_pct",
    "right_swing_pct",
    "left_stance_s",
    "right_stance_s",
    "left_stance_pct",
    "right_stance_pct",
    "double_support_s",
    "double_support_pct",
]

COHORTS = {
    "control",
    "hunt",
    "park",
    "als",
}


# =========================================================
# NUMERICAL SUMMARY
# =========================================================

def summarise_values(values):
    """Calculate descriptive statistics for finite observations."""

    values = np.asarray(values, dtype=np.float64)
    values = values[np.isfinite(values)]

    if values.size == 0:
        return {
            "mean": None,
            "std": None,
            "min": None,
            "max": None,
        }

    return {
        "mean": round(float(np.mean(values)), 4),
        "std": round(float(np.std(values)), 4),
        "min": round(float(np.min(values)), 4),
        "max": round(float(np.max(values)), 4),
    }


def summarise_gait_data(data):
    """Summarise all GNDD temporal gait measurements."""

    summary = {}

    for index, column in enumerate(TS_COLUMNS):
        if column == "elapsed_time_s":
            continue

        summary[column] = summarise_values(data[:, index])

    return summary


# =========================================================
# PARTICIPANT METADATA
# =========================================================

def load_subject_metadata():
    """
    Read subject-description.txt.

    Expected data layout:
    subject_id group age height weight gender gait_speed duration
    """

    if not METADATA_FILE.is_file():
        raise FileNotFoundError(
            f"GNDD metadata file not found: {METADATA_FILE}"
        )

    subjects = {}

    with METADATA_FILE.open(
        "r",
        encoding="utf-8-sig"
    ) as file:

        for line_number, line in enumerate(file, start=1):

            line = line.strip()

            if not line:
                continue

            # Preserve the final duration/severity field.
            parts = line.split(maxsplit=7)

            # Skip the header and non-data lines.
            if len(parts) < 7:
                continue

            subject_id = parts[0]
            group = parts[1].lower()

            if group not in COHORTS:
                continue

            try:
                metadata = {
                    "subject_id": subject_id,
                    "group": group,
                    "age_years": float(parts[2]),
                    "height_m": float(parts[3]),
                    "weight_kg": float(parts[4]),
                    "gender": parts[5].lower(),
                    "gait_speed_m_s": float(parts[6]),
                    "duration_severity": (
                        parts[7] if len(parts) > 7 else None
                    ),
                }

            except (ValueError, IndexError):
                print(
                    f"[GNDD] Skipping invalid metadata "
                    f"at line {line_number}"
                )
                continue

            subjects[subject_id] = metadata

    if not subjects:
        raise ValueError(
            "No valid GNDD participant metadata was found."
        )

    return subjects


# =========================================================
# TIME-SERIES LOADER
# =========================================================

def load_subject_timeseries(subject_id):
    """
    Load one participant's headerless 13-column .ts file.

    Returns:
        numpy.ndarray with shape (samples, 13)
    """

    file_path = DATASET_ROOT / f"{subject_id}.ts"

    if not file_path.is_file():
        return None

    try:
        data = np.genfromtxt(
            file_path,
            dtype=np.float64,
            delimiter=None,
            comments="#",
            invalid_raise=False,
            encoding="utf-8",
            ndmin=2,
        )

    except (OSError, ValueError) as error:
        raise ValueError(
            f"Could not read {subject_id}.ts: {error}"
        ) from error

    if data.size == 0:
        return None

    if data.ndim != 2 or data.shape[1] != len(TS_COLUMNS):
        raise ValueError(
            f"Invalid GNDD schema in {file_path.name}. "
            f"Expected 13 columns, received shape {data.shape}."
        )

    # Remove malformed rows and infinite values.
    data = data[np.all(np.isfinite(data), axis=1)]

    if data.shape[0] == 0:
        return None

    return data


# =========================================================
# COHORT AGGREGATION
# =========================================================

def build_cohort_summaries(subjects):
    """Aggregate participant measurements by disease cohort."""

    groups = {}

    for cohort in sorted(COHORTS):

        members = [
            subject
            for subject in subjects
            if subject["group"] == cohort
        ]

        if not members:
            continue

        groups[cohort] = {
            "participant_count": len(members),
            "mean_age_years": summarise_values([
                item["age_years"] for item in members
            ]),
            "mean_height_m": summarise_values([
                item["height_m"] for item in members
            ]),
            "mean_weight_kg": summarise_values([
                item["weight_kg"] for item in members
            ]),
            "mean_gait_speed_m_s": summarise_values([
                item["gait_speed_m_s"] for item in members
            ]),
            "gait_measurements": {},
        }

        for column in TS_COLUMNS:
            if column == "elapsed_time_s":
                continue

            cohort_values = []

            for member in members:
                cohort_values.extend(
                    member["gait_measurements"][column]["mean"]
                    for _ in [0]
                    if member["gait_measurements"][column]["mean"]
                    is not None
                )

            groups[cohort]["gait_measurements"][column] = (
                summarise_values(cohort_values)
            )

    return groups


# =========================================================
# MAIN REFERENCE LOADER
# =========================================================

@lru_cache(maxsize=1)
def _load_gndd_reference_cached():
    """
    Load and cache the complete GNDD reference dataset.

    The dataset is static, so it is loaded once rather than
    repeatedly during dashboard API requests.
    """

    print("[GNDD] Initialising reference dataset...")

    if not DATASET_ROOT.is_dir():
        raise FileNotFoundError(
            f"GNDD dataset directory not found: {DATASET_ROOT}"
        )

    metadata = load_subject_metadata()

    loaded_subjects = []
    missing_subjects = []

    for subject_id, subject_info in sorted(metadata.items()):

        data = load_subject_timeseries(subject_id)

        if data is None:
            missing_subjects.append(subject_id)
            continue

        subject_record = subject_info.copy()

        subject_record.update({
            "sample_count": int(data.shape[0]),
            "recording_duration_s": round(
                float(data[-1, 0] - data[0, 0]), 3
            ),
            "gait_measurements": summarise_gait_data(data),
        })

        loaded_subjects.append(subject_record)

    if not loaded_subjects:
        raise ValueError(
            "No GNDD time-series participants could be loaded."
        )

    groups = build_cohort_summaries(loaded_subjects)

    reference = {
        "dataset": DATASET_NAME,
        "version": DATASET_VERSION,
        "source": "GNDD 1.0.0 | Local research dataset",
        "total_metadata_subjects": len(metadata),
        "loaded_subjects": len(loaded_subjects),
        "missing_subjects": missing_subjects,
        "groups": groups,
        "subjects": loaded_subjects,
    }

    print(
        f"[GNDD] Loaded {len(loaded_subjects)} / "
        f"{len(metadata)} participants."
    )

    return reference


def load_gndd_reference(force_reload=False):
    """
    Public API used by server.py.

    Args:
        force_reload: Reload the dataset instead of using cache.

    Returns:
        Dictionary containing participant and cohort statistics.
    """

    if force_reload:
        _load_gndd_reference_cached.cache_clear()

    return _load_gndd_reference_cached()
