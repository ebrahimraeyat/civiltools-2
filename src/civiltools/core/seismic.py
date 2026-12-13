"""
Seismic design checks per Standard 2800 (4th edition), as pure functions.

No Qt and no COM imports: these functions take plain numbers so they stay
testable headless and usable from dialogs, commands, and the report layer.

Ported from the drift limit rule in ``etabs_api/etabs_obj.py::get_drifts``
and the original civilTools ``py_widget/drift.py``.
"""

from __future__ import annotations

# Standard 2800, 4th ed., Table 3-3 note: the story-drift limit depends on the
# number of stories above the base. Buildings of five stories or fewer get the
# relaxed limit.
SHORT_BUILDING_MAX_STORIES = 5
DRIFT_LIMIT_SHORT = 0.025
DRIFT_LIMIT_TALL = 0.02


class SeismicInputError(ValueError):
    """A required seismic input is missing or physically meaningless."""


def drift_limit(no_story: int) -> float:
    """Return the unamplified story-drift limit for a building of *no_story* stories.

    ``0.025`` for five stories or fewer, ``0.02`` above that. This is the limit
    *before* dividing by the deflection amplification factor ``Cd``.
    """
    if no_story is None:
        raise SeismicInputError(
            "Number of stories is required to pick the allowable drift. "
            "Run Project Settings first."
        )
    try:
        stories = int(no_story)
    except (TypeError, ValueError) as exc:
        raise SeismicInputError(f"Number of stories must be an integer, got {no_story!r}.") from exc
    if stories < 1:
        raise SeismicInputError(f"Number of stories must be at least 1, got {stories}.")
    return DRIFT_LIMIT_SHORT if stories <= SHORT_BUILDING_MAX_STORIES else DRIFT_LIMIT_TALL


def allowable_drift(no_story: int, cd: float) -> float:
    """Return the allowable story drift: ``drift_limit(no_story) / cd``.

    *cd* is the deflection amplification factor of the lateral system in the
    direction being checked.
    """
    if cd is None:
        raise SeismicInputError(
            "Deflection amplification factor Cd is required. Run Project Settings first."
        )
    try:
        cd_value = float(cd)
    except (TypeError, ValueError) as exc:
        raise SeismicInputError(f"Cd must be a number, got {cd!r}.") from exc
    if cd_value <= 0:
        raise SeismicInputError(f"Cd must be positive, got {cd_value}.")
    return drift_limit(no_story) / cd_value
