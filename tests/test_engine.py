from fastapi.testclient import TestClient

from backend.chaos import apply_disruptions_to_schedule, build_disruption_event
from backend.dataset import (
    get_baseline_trains,
    get_connection_pairs,
    get_stations,
    get_track_sections,
)
from backend.engine import (
    compute_connection_alerts,
    compute_platform_predictions,
    detect_conflicts,
    generate_recovery_options,
)
from backend.main import app
from backend.models import ChaosTriggerRequest, DisruptionType


def test_baseline_has_zero_conflicts():
    stations = get_stations()
    sections = get_track_sections()
    trains = get_baseline_trains()
    conflicts = detect_conflicts(trains, stations, sections, [])
    assert conflicts == []


def test_signal_fault_generates_recovery_options_and_reduces_conflicts():
    stations = get_stations()
    sections = get_track_sections()
    baseline = get_baseline_trains()
    pairs = get_connection_pairs()

    disruption = build_disruption_event(
        ChaosTriggerRequest(
            type=DisruptionType.SIGNAL_FAULT,
            section_id="KJT-LNL",
            severity_minutes=45,
        ),
        index=1,
    )
    disrupted = apply_disruptions_to_schedule(baseline, [disruption], sections)
    raw_conflicts = detect_conflicts(disrupted, stations, sections, [disruption])
    options = generate_recovery_options(
        disrupted, baseline, stations, sections, [disruption], pairs
    )

    assert len(options) == 3
    assert all(opt.remaining_conflicts <= len(raw_conflicts) for opt in options)
    # Express priority should remain faster than Freight in Hold & Loop
    hold_opt = next(o for o in options if o.strategy_key == "hold_and_loop")
    express_12123 = next(t for t in hold_opt.trains if t.id == "12123")
    freight_59001 = next(t for t in hold_opt.trains if t.id == "59001")
    base_exp = next(t for t in baseline if t.id == "12123")
    base_frt = next(t for t in baseline if t.id == "59001")
    exp_delay = express_12123.stops[-1].arrival_min - base_exp.stops[-1].arrival_min
    frt_delay = freight_59001.stops[-1].arrival_min - base_frt.stops[-1].arrival_min
    assert exp_delay <= frt_delay


def test_platform_predictions_and_connection_alerts():
    stations = get_stations()
    sections = get_track_sections()
    baseline = get_baseline_trains()
    pairs = get_connection_pairs()

    disruption = build_disruption_event(
        ChaosTriggerRequest(
            type=DisruptionType.HEAVY_RAIN,
            section_id="KJT-LNL",
            severity_minutes=40,
        ),
        index=1,
    )
    disrupted = apply_disruptions_to_schedule(baseline, [disruption], sections)
    conflicts = detect_conflicts(disrupted, stations, sections, [disruption])
    preds = compute_platform_predictions(disrupted, baseline, stations, conflicts)
    alerts = compute_connection_alerts(disrupted, pairs)

    assert "12123" in preds
    assert all(40 <= p.confidence_pct <= 99 for p in preds["12123"])
    assert len(alerts) == len(pairs)
    assert any(a.risk_level in ("TIGHT", "MISSED", "SAFE") for a in alerts)


def test_api_lifecycle_chaos_and_apply():
    client = TestClient(app)

    r_reset = client.post("/api/chaos/reset")
    assert r_reset.status_code == 200
    assert r_reset.json()["kpis"]["avg_delay_min"] == 0.0

    r_scen = client.get("/api/scenarios")
    assert r_scen.status_code == 200
    scenarios = r_scen.json()
    assert len(scenarios) >= 3

    r_load = client.post(f"/api/scenarios/{scenarios[0]['id']}/load")
    assert r_load.status_code == 200
    data = r_load.json()
    assert len(data["active_disruptions"]) >= 1
    assert len(data["recovery_options"]) == 3

    opt_id = data["recovery_options"][0]["id"]
    r_apply = client.post("/api/reschedule/apply", json={"option_id": opt_id})
    assert r_apply.status_code == 200
    assert r_apply.json()["applied_option_id"] == opt_id

    r_exp = client.get("/api/passenger/explain/11007")
    assert r_exp.status_code == 200
    assert "why_changed" in r_exp.json()
