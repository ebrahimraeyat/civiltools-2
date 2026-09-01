"""Transfer support reactions between matching joints in two ETABS models."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def _get_transfer_function() -> Callable[..., list[tuple[str, str]]]:
    """Load the ETABS implementation only when a transfer is requested."""
    from etabs_api.points_functions import transfer_loads_between_two_models

    return transfer_loads_between_two_models


def transfer_loads_between_models(
    source_etabs: Any,
    target_etabs: Any,
    source_level: float,
    target_level: float,
    load_case_map: dict[str, str],
    replace: bool = False,
    multiplier: float = 1.0,
) -> list[tuple[str, str]]:
    """Transfer source joint reactions as target point loads."""
    transfer_function = _get_transfer_function()
    return transfer_function(
        source_etabs,
        target_etabs,
        source_level,
        target_level,
        load_case_map,
        replace=replace,
        multiply=multiplier,
    )
