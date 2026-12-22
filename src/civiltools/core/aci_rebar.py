"""ACI 318-19 tension development, standard hook and lap-splice lengths (SI units).

Pure equations of ACI 318-19 Sections 25.4 and 25.5, all lengths in
millimetres and stresses in megapascals:

* straight deformed bar in tension, simplified Table 25.4.2.3::

      ld = fy * psi_t * psi_e * psi_g / (C * lam * sqrt(fc)) * db

  with ``C = 2.1`` for No. 19 and smaller bars (``db <= 19.1``) and
  ``C = 1.7`` for larger bars when the clear spacing / cover conditions
  of 25.4.2.2 are met, and ``C = 1.4`` / ``C = 1.1`` otherwise;
  minimum 300 mm.
* standard 90-degree hook in tension, eq. 25.4.3.1a::

      ldh = fy * psi_e * psi_r * psi_o * psi_c / (23 * lam * sqrt(fc)) * db**1.5

  with ``psi_c = fc / 105 + 0.6`` for ``fc < 40 MPa`` and 1.0 above;
  at least ``8 db`` and 150 mm.  The tail after the bend is ``12 db``
  (Table 25.3.1).
* tension lap splice, 25.5.2.1: Class A = ``1.0 ld``, Class B = ``1.3 ld``,
  at least 300 mm.

``sqrt(fc)`` is limited to 8.3 MPa (25.4.1.4) and the product
``psi_t * psi_e`` is limited to 1.7 (Table 25.4.2.5).

No DXF/COM/Qt imports: this module is pure calculation.
"""

from __future__ import annotations

import math

__all__ = [
    "grade_factor",
    "hook_tail_length",
    "hooked_development_length",
    "lap_splice_length",
    "tension_development_length",
]

_MAX_SQRT_FC_MPA = 8.3
_MAX_PSI_T_E = 1.7
_MIN_DEVELOPMENT_MM = 300.0
_MIN_HOOK_TAIL_DB = 12.0
_MIN_HOOK_LENGTH_MM = 150.0
_MIN_HOOK_LENGTH_DB = 8.0
_LARGE_BAR_DB = 19.1
_HUGE_BAR_DB = 36.0
_HOOK_CONSTANT_SI = 23.0
# Table 25.4.2.3: C for "No. 19 and smaller" / "No. 22 and larger", keyed by
# whether the clear spacing and cover conditions of 25.4.2.2 are met
_SMALL_BAR_C = {True: 2.1, False: 1.4}
_LARGE_BAR_C = {True: 1.7, False: 1.1}


def _check_materials(fy: float, fc: float, db: float) -> None:
    if fy <= 0:
        raise ValueError("fy must be positive.")
    if fc <= 0:
        raise ValueError("fc must be positive.")
    if db <= 0:
        raise ValueError("Bar diameter db must be positive.")


def _check_factor(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive.")


def grade_factor(fy: float) -> float:
    """``psi_g``, reinforcement grade factor of Table 25.4.2.5.

    1.0 for Grade 280 and 420, 1.15 for Grade 550 and 1.3 for Grade 690;
    a strength between grades takes the next grade up.
    """
    if fy <= 0:
        raise ValueError("fy must be positive.")
    for upper, factor in ((420.0, 1.0), (550.0, 1.15)):
        if fy <= upper:
            return factor
    return 1.3


def tension_development_length(
    fy: float,
    fc: float,
    db: float,
    *,
    psi_t: float = 1.0,
    psi_e: float = 1.0,
    psi_g: float | None = None,
    lam: float = 1.0,
    cover_spacing_ok: bool = True,
) -> float:
    """Straight deformed bar in tension, ACI 318-19 Table 25.4.2.3 (mm).

    *psi_t* is 1.3 for top bars (more than 300 mm of fresh concrete below),
    *psi_e* is 1.0 for uncoated or galvanized bars, *psi_g* defaults to
    :func:`grade_factor` of *fy*, *lam* is 1.0 for normalweight concrete and
    *cover_spacing_ok* says whether the clear spacing / cover conditions of
    25.4.2.2 are met.
    """
    _check_materials(fy, fc, db)
    _check_factor("psi_t", psi_t)
    _check_factor("psi_e", psi_e)
    _check_factor("lam", lam)
    if psi_g is None:
        psi_g = grade_factor(fy)
    _check_factor("psi_g", psi_g)

    table = _SMALL_BAR_C if db <= _LARGE_BAR_DB else _LARGE_BAR_C
    c = table[bool(cover_spacing_ok)]
    psi_te = min(psi_t * psi_e, _MAX_PSI_T_E)
    root_fc = min(math.sqrt(fc), _MAX_SQRT_FC_MPA)
    ld = fy * psi_te * psi_g / (c * lam * root_fc) * db
    return max(ld, _MIN_DEVELOPMENT_MM)


def hooked_development_length(
    fy: float,
    fc: float,
    db: float,
    *,
    psi_e: float = 1.0,
    psi_r: float = 1.0,
    psi_o: float = 1.25,
    lam: float = 1.0,
) -> float:
    """Standard 90-degree hook in tension, ACI 318-19 eq. 25.4.3.1a (mm).

    *psi_r* is 1.0 where the hooked bars are spaced at least ``6 db`` apart
    (or confined), otherwise 1.6; *psi_o* is 1.0 inside a column core or with
    a side cover of at least ``6 db``, otherwise 1.25.  For bars larger than
    No. 36 (36 mm) both are raised to 1.6 and 1.25.
    """
    _check_materials(fy, fc, db)
    _check_factor("psi_e", psi_e)
    _check_factor("psi_r", psi_r)
    _check_factor("psi_o", psi_o)
    _check_factor("lam", lam)

    if db > _HUGE_BAR_DB:
        psi_r = max(psi_r, 1.6)
        psi_o = max(psi_o, 1.25)
    psi_c = fc / 105.0 + 0.6 if fc < 40.0 else 1.0
    root_fc = min(math.sqrt(fc), _MAX_SQRT_FC_MPA)
    ldh = fy * psi_e * psi_r * psi_o * psi_c / (_HOOK_CONSTANT_SI * lam * root_fc) * db**1.5
    return max(ldh, _MIN_HOOK_LENGTH_DB * db, _MIN_HOOK_LENGTH_MM)


def hook_tail_length(db: float) -> float:
    """Straight tail after a standard 90-degree hook: ``12 db`` (Table 25.3.1)."""
    if db <= 0:
        raise ValueError("Bar diameter db must be positive.")
    return _MIN_HOOK_TAIL_DB * db


def lap_splice_length(
    fy: float,
    fc: float,
    db: float,
    *,
    splice_class: str = "B",
    psi_t: float = 1.0,
    psi_e: float = 1.0,
    psi_g: float | None = None,
    lam: float = 1.0,
    cover_spacing_ok: bool = True,
) -> float:
    """Tension lap splice length, ACI 318-19 25.5.2.1 (mm).

    Class A is ``1.0 ld`` (at most half the bars spliced within the lap and
    twice the required steel provided); Class B is ``1.3 ld`` in all other
    cases.  Both are at least 300 mm.  ``ld`` is the tension development
    length of Table 25.4.2.3 without the excess-reinforcement reduction.
    """
    if splice_class not in ("A", "B"):
        raise ValueError("splice_class must be 'A' or 'B'.")
    ld = tension_development_length(
        fy,
        fc,
        db,
        psi_t=psi_t,
        psi_e=psi_e,
        psi_g=psi_g,
        lam=lam,
        cover_spacing_ok=cover_spacing_ok,
    )
    factor = 1.0 if splice_class == "A" else 1.3
    return max(factor * ld, _MIN_DEVELOPMENT_MM)
