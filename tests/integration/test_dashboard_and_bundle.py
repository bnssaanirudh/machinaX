"""Headless Streamlit AppTest verifying all dashboard modes including interactive AI4I (C19, C35, C47)."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_dashboard_all_modes_render_without_exception() -> None:
    dash_path = Path(__file__).resolve().parents[2] / "app" / "dashboard.py"
    at = AppTest.from_file(str(dash_path), default_timeout=30)
    at.run()
    assert not at.exception
    assert len(at.warning) >= 1
    assert "ADVISORY ONLY" in at.warning[0].value

    # Switch to interactive AI4I 2020 (SYNTHETIC) mode — verifies C35 interactive predictor!
    at.sidebar.radio[0].set_value("AI4I 2020 Tabular (SYNTHETIC)").run()
    assert not at.exception
    assert any("SYNTHETIC TABULAR" in info.value for info in at.info)
    assert any("Estimated Failure Probability" in m.label for m in at.metric)

    # Switch to NASA C-MAPSS RUL (SIMULATED) mode
    at.sidebar.radio[0].set_value("NASA C-MAPSS RUL (SIMULATED)").run()
    assert not at.exception
    assert any("SIMULATED TRAJECTORY RUL" in info.value for info in at.info)

    # Switch to CWRU 12 kHz Bearing mode
    at.sidebar.radio[0].set_value("CWRU 12 kHz Bearing (Cross-Domain)").run()
    assert not at.exception
    assert any("CWRU" in info.value for info in at.info)

    # Switch to Synthetic Fixture Demo mode
    at.sidebar.radio[0].set_value("Synthetic Fixture Demo").run()
    assert not at.exception
    assert any("SYNTHETIC FIXTURE" in info.value for info in at.info)
