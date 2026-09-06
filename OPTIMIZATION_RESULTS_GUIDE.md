# Concrete Optimization Results — Column Guide

## Overview

The Concrete Optimization results table displays the performance of each evaluated candidate design across multiple engineering controls. All values are **ratios** (actual value ÷ limit) expressed as percentages.

---

## Column Explanations

### Primary Result Columns

| Column | What It Represents | Value Range | Status Indicator |
|--------|-------------------|-------------|------------------|
| **Price** | Objective function value (cost) | Varies | Lower is better |
| **Feasible** | Whether all hard constraints passed | Yes/No | Green: Yes, Red: No |
| **Rebar (kg)** | Total reinforcement quantity | ≥ 0 | Lower is better |
| **Concrete (m³)** | Total concrete volume | ≥ 0 | Lower is better |
| **Cost** | Material cost (if configured) | Varies | Lower is better |

### Control Ratio Columns

Each control ratio is displayed as **Actual Value ÷ Allowable Limit × 100%**.

#### 1. **Column Pmm** (Column PMM Ratio)
- **Measures**: Biaxial bending and axial load interaction in columns (Pressure-Moment-Moment)
- **Limit**: User-configurable (default: 1.0)
- **Range**: 0–200%+
- **Status**:
  - **≤ 100%** ✓ PASS (green) — Column can resist applied loads
  - **> 100%** ✗ FAIL (red) — Column is overstressed
- **Context**: Hard constraint; failed candidates are infeasible

#### 2. **Design Results**
- **Measures**: General concrete design compliance (concrete stress, rebar placement checks)
- **Limit**: ETABS design code (e.g., ACI 318)
- **Range**: 0–200%+
- **Status**:
  - **≤ 100%** ✓ PASS (green) — Design complies with code
  - **> 100%** ✗ FAIL (red) — Code violation
- **Context**: Hard constraint; always evaluated first

#### 3. **Drift** (Story Drift Ratio)
- **Measures**: Maximum lateral displacement per story height (Δ/h)
- **Limit**: Building code limit (typically 1/50 = 2%, or 1/100 = 1%)
- **Range**: 0–200%+
- **Status**:
  - **≤ 100%** ✓ PASS (green) — Drift within allowable
  - **> 100%** ✗ FAIL (red) — Excessive sway
- **Context**: Hard constraint; prevents slender, flexible structures
- **Note**: Uses maximum or average drift depending on torsion severity

#### 4. **Joint Shear** (Joint Shear Ratio)
- **Measures**: Shear stress at beam-column joints (maximum major/minor ratio)
- **Limit**: User-configurable (default: 1.0 per ACI 352)
- **Range**: 0–200%+
- **Status**:
  - **≤ 100%** ✓ PASS (green) — Joint shear acceptable
  - **> 100%** ✗ FAIL (red) — Joint shear overstressed
- **Context**: Hard constraint; protects connection zones

#### 5. **Torsion** (Torsional Irregularity Ratio)
- **Measures**: Maximum to average drift ratio (Max/Avg)
- **Limit**: User-configurable (default: 1.2 = 20% irregularity threshold)
- **Range**: 1.0–300%+
- **Status**:
  - **≤ 120%** ✓ PASS (green) — Regular building; torsion acceptable
  - **120%–140%** ⚠ WARNING (yellow background, soft penalty) — Moderately irregular
  - **> 140%** ✗ SEVERE (red) — Highly irregular; heavy penalty
- **Context**: Soft constraint; penalizes irregular designs but does not fail them
- **Note**: Evaluated before drift; if torsion exceeds threshold, drift uses "Max" instead of "Avg"

---

## What the Percentages Mean

### Example 1: Column Pmm = 144%
- Column PMM limit: 1.0
- Actual PMM ratio: 1.44
- **Interpretation**: Column experiences 44% more stress than allowed → **INFEASIBLE** (hard constraint violated)

### Example 2: Torsion = 99%
- Torsion limit: 1.2 (20% irregularity)
- Actual Max/Avg drift ratio: 1.19
- **Interpretation**: Building is regular; torsion is acceptable → **PASS** (soft constraint, no penalty)

### Example 3: Drift = 89%
- Code drift limit: 2% (0.02 × height/story)
- Actual average drift: 0.89 × 0.02 = 1.78%
- **Interpretation**: Story drift is within limit → **PASS** (no penalty)

### Example 4: Joint Shear = 107%
- Joint shear limit: 1.0
- Actual joint shear ratio: 1.07
- **Interpretation**: Joint shear exceeds limit by 7% → **INFEASIBLE** (hard constraint violated)

---

## Color Coding

| Color | Meaning | Impact |
|-------|---------|--------|
| 🟢 **Green** | Ratio ≤ 100% OR torsion ≤ 1.2 | Hard constraint passed; no penalty |
| 🔴 **Red** | Ratio > 100% (hard) or > 1.4 (severe torsion) | Constraint violation; candidate is infeasible or penalized |
| 🟡 **Yellow** | Torsion 1.2–1.4 (moderately irregular) | Soft penalty applied; candidate remains feasible |

---

## Evaluation Order

Controls are evaluated in this order (important for shared resources):

1. **Design Results** — ETABS code compliance
2. **Column PMM** — Column biaxial bending
3. **Torsion** — Torsional regularity (shares drift dataset with next check)
4. **Drift** — Story drift (uses Max if torsion severe, else Avg)
5. **Joint Shear** — Connection shear

---

## Hard vs. Soft Constraints

| Constraint | Type | Effect | Candidates |
|------------|------|--------|-----------|
| Design Results, Column PMM, Drift, Joint Shear | **Hard** | Violating candidate is **infeasible** (rejected) | Only feasible candidates ranked by cost |
| Torsion | **Soft** | Violating candidate is **penalized** (cost increases) | All candidates ranked; irregular designs have higher cost |

---

## How to Interpret the Full Table

**Row = One Candidate Design Evaluation**

- If any hard constraint ratio > 100%, the **Feasible** column shows **No** (red)
- If all hard constraints ≤ 100%, **Feasible** shows **Yes** (green)
- Soft constraints (torsion) are always included but only penalize infeasible/cost

**Best Design**

- Selected from candidates where Feasible = **Yes**
- Among feasible candidates, the one with lowest **Price**
- Price = Material Cost (if configured) OR (rebar weight × $/kg + concrete volume × $/m³)

---

## Configuration in CivilTools UI

All control ratios are configured in **Optimization Dialog → Controls & Constraints** tab:

- ✓ **Enabled**: Turn control on/off
- **Ratio Limit**: Target threshold (default varies by control)
- **Penalty Weight** (torsion only): How severely to penalize violations

---

## Integration with etabs_api

Each control is built via `make_*_control()` in `etabs_api.optimization`:

```python
# From optimization_builder.py
make_column_pmm_control(limit, ratio_column)
make_drift_control(torsion_limit, analysis_mode, drift_columns, torsion_ratio_column)
make_joint_shear_control(limit, ratio_columns)
make_torsion_control(torsion_limit, severe_limit, penalty_factors)
```

The ratio column names are internal constants (not user-editable):

- Column PMM: `"PMMRatio"`
- Drift: `"Avg Drift"`, `"Max Drift"`, `"Allowable Drift"`
- Joint Shear: `"JSMajRatio"`, `"JSMinRatio"`
- Torsion: `"Ratio"` (Max/Avg drift)

---

## Example Interpretation

**Row from the image:**

```
Column Pmm: 144% | Design Results: 2000% | Drift: 85% | Joint Shear: 114% | Torsion: 99%
```

- ❌ **Column Pmm = 144%** → Infeasible (hard constraint: 44% overstressed)
- ❌ **Design Results = 2000%** → Infeasible (massive code violation)
- ✓ **Drift = 85%** → Would pass if hard constraints were met
- ❌ **Joint Shear = 114%** → Infeasible (14% overstressed)
- ✓ **Torsion = 99%** → Regular (below 120% threshold)

**Result**: Candidate is **infeasible** (red in Feasible column). Multiple hard constraints failed.

---

## Updates for etabs_api Compatibility

This guide reflects the current `etabs_api.optimization` module structure:

- ✓ Baseline evaluation support (`evaluate_current_model`, `baseline_record`)
- ✓ Seed design initialization (`seed_design` parameter)
- ✓ Best overall record tracking (baseline + all optimized candidates)
- ✓ Control-aware evaluation (`EvaluatedControl.result`, soft/hard policy)
- ✓ DGBM algorithm support (ML-assisted screening)

All ratio column mappings are now internal to `optimization_builder.py` and not user-configurable via UI.
