"""Specification of UCI Hydraulic Systems (dataset 447) channels and targets."""

from __future__ import annotations

from machinasense.schemas import ChannelSpec

HYDRAULIC_DATASET_ID = "uci_hydraulic_447"
HYDRAULIC_FIXTURE_ID = "fixture_hydraulic"
HYDRAULIC_SOURCE_URL = (
    "https://archive.ics.uci.edu/static/public/447/"
    "condition+monitoring+of+hydraulic+systems.zip"
)
HYDRAULIC_LANDING_URL = (
    "https://archive.ics.uci.edu/dataset/447/condition%2Bmonitoring%2Bof%2Bhydraulic%2Bsystems"
)
HYDRAULIC_LICENSE = "CC BY 4.0 (verify on UCI landing page upon download)"
HYDRAULIC_CYCLE_SECONDS = 60.0
HYDRAULIC_EXPECTED_CYCLES = 2205

# Sensor specs at native acquisition rates (17 channels total)
HYDRAULIC_CHANNELS: dict[str, ChannelSpec] = {
    **{
        f"PS{i}": ChannelSpec(
            name=f"PS{i}",
            unit="bar",
            sampling_rate_hz=100.0,
            expected_length=6000,
            description=f"Pressure sensor PS{i} (100 Hz)",
        )
        for i in range(1, 7)
    },
    "EPS1": ChannelSpec(
        name="EPS1",
        unit="W",
        sampling_rate_hz=100.0,
        expected_length=6000,
        description="Motor power EPS1 (100 Hz)",
    ),
    "FS1": ChannelSpec(
        name="FS1",
        unit="l/min",
        sampling_rate_hz=10.0,
        expected_length=600,
        description="Volume flow FS1 (10 Hz)",
    ),
    "FS2": ChannelSpec(
        name="FS2",
        unit="l/min",
        sampling_rate_hz=10.0,
        expected_length=600,
        description="Volume flow FS2 (10 Hz)",
    ),
    **{
        f"TS{i}": ChannelSpec(
            name=f"TS{i}",
            unit="C",
            sampling_rate_hz=1.0,
            expected_length=60,
            description=f"Temperature sensor TS{i} (1 Hz)",
        )
        for i in range(1, 5)
    },
    "VS1": ChannelSpec(
        name="VS1",
        unit="mm/s",
        sampling_rate_hz=1.0,
        expected_length=60,
        description="Vibration sensor VS1 (1 Hz)",
    ),
    "CE": ChannelSpec(
        name="CE",
        unit="%",
        sampling_rate_hz=1.0,
        expected_length=60,
        description="Cooling efficiency CE (virtual, 1 Hz)",
    ),
    "CP": ChannelSpec(
        name="CP",
        unit="kW",
        sampling_rate_hz=1.0,
        expected_length=60,
        description="Cooling power CP (virtual, 1 Hz)",
    ),
    "SE": ChannelSpec(
        name="SE",
        unit="%",
        sampling_rate_hz=1.0,
        expected_length=60,
        description="Efficiency factor SE (virtual, 1 Hz)",
    ),
}

HYDRAULIC_CHANNEL_ORDER: tuple[str, ...] = tuple(HYDRAULIC_CHANNELS.keys())

HYDRAULIC_PROFILE_COLUMNS: tuple[str, ...] = (
    "cooler_condition",
    "valve_condition",
    "pump_leakage",
    "hydraulic_accumulator",
    "stable_flag",
)

# Legal severity class maps (string keys in sorted numeric order for canonical mapping)
# stable_flag is strictly target-side metadata — NEVER a prediction target shortcut or input feature.
HYDRAULIC_CLASS_MAP: dict[str, list[str]] = {
    "cooler_condition": ["3", "20", "100"],
    "valve_condition": ["73", "80", "90", "100"],
    "pump_leakage": ["0", "1", "2"],
    "hydraulic_accumulator": ["90", "100", "115", "130"],
}

HYDRAULIC_CLASS_SEMANTICS: dict[str, dict[str, str]] = {
    "cooler_condition": {
        "3": "close_to_total_failure",
        "20": "reduced_efficiency",
        "100": "full_efficiency",
    },
    "valve_condition": {
        "73": "close_to_total_failure",
        "80": "severe_lag",
        "90": "small_lag",
        "100": "optimal_switching",
    },
    "pump_leakage": {
        "0": "no_leakage",
        "1": "weak_leakage",
        "2": "severe_leakage",
    },
    "hydraulic_accumulator": {
        "90": "close_to_total_failure",
        "100": "severely_reduced_pressure",
        "115": "slightly_reduced_pressure",
        "130": "optimal_pressure",
    },
}

HYDRAULIC_COMPONENTS: tuple[str, ...] = tuple(HYDRAULIC_CLASS_MAP.keys())

# Heuristic topological groups for sensor-graph experiments (C66) — explicitly documented as
# domain-informed rig subsystem grouping, NOT proven causal graph.
HYDRAULIC_SUBSYSTEM_GROUPS: dict[str, str] = {
    "PS1": "pressure_main",
    "PS2": "pressure_main",
    "PS3": "pressure_main",
    "PS4": "pressure_aux",
    "PS5": "pressure_cooling",
    "PS6": "pressure_cooling",
    "EPS1": "drive_motor",
    "FS1": "flow_main",
    "FS2": "flow_cooling",
    "TS1": "thermal",
    "TS2": "thermal",
    "TS3": "thermal",
    "TS4": "thermal",
    "VS1": "vibration",
    "CE": "cooling_virtual",
    "CP": "cooling_virtual",
    "SE": "efficiency_virtual",
}

# Physical-ish ranges for synthetic fixture generation only (never hard-coded thresholds for real data)
FIXTURE_CHANNEL_BASE: dict[str, tuple[float, float]] = {
    "PS1": (160.0, 12.0),
    "PS2": (109.0, 10.0),
    "PS3": (1.8, 0.3),
    "PS4": (2.6, 0.8),
    "PS5": (9.2, 0.4),
    "PS6": (9.1, 0.4),
    "EPS1": (2495.0, 180.0),
    "FS1": (6.2, 1.0),
    "FS2": (9.6, 0.6),
    "TS1": (45.0, 3.0),
    "TS2": (50.0, 3.0),
    "TS3": (48.0, 3.0),
    "TS4": (41.0, 3.0),
    "VS1": (0.61, 0.08),
    "CE": (31.0, 6.0),
    "CP": (1.8, 0.3),
    "SE": (55.0, 8.0),
}
