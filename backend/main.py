from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .chaos import apply_disruptions_to_schedule, build_disruption_event
from .dataset import (
    get_baseline_trains,
    get_connection_pairs,
    get_stations,
    get_track_sections,
)
from .engine import (
    compute_connection_alerts,
    compute_kpis,
    compute_platform_predictions,
    detect_conflicts,
    generate_explanations,
    generate_recovery_options,
)
from .models import (
    ApplyOptionRequest,
    ChaosTriggerRequest,
    DisruptionEvent,
    RecoveryOption,
    SystemStateResponse,
    Train,
    TrainExplanation,
)

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_PATH = BASE_DIR / "frontend" / "index.html"
SCENARIOS_PATH = BASE_DIR / "scenarios" / "sample_scenarios.json"

app = FastAPI(
    title="RailPulse AI — Smart Railway Schedule & Resilience Engine",
    version="1.0.0",
    description="Deterministic conflict resolution, Chaos Simulator, and passenger resilience engine for Indian Railways.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class EngineState:
    def __init__(self) -> None:
        self.stations = get_stations()
        self.sections = get_track_sections()
        self.baseline_trains = get_baseline_trains()
        self.connection_pairs = get_connection_pairs()
        self.active_disruptions: List[DisruptionEvent] = []
        self.current_trains: List[Train] = get_baseline_trains()
        self.recovery_options: List[RecoveryOption] = []
        self.applied_option_id: Optional[str] = None
        self._recompute(keep_applied=False)

    def reset(self) -> None:
        self.active_disruptions = []
        self.current_trains = get_baseline_trains()
        self.recovery_options = []
        self.applied_option_id = None
        self._recompute(keep_applied=False)

    def trigger_disruption(self, req: ChaosTriggerRequest) -> None:
        event = build_disruption_event(req, len(self.active_disruptions) + 1)
        self.active_disruptions.append(event)
        self.applied_option_id = None
        self._recompute(keep_applied=False)

    def apply_recovery_option(self, option_id: str) -> None:
        opt = next((o for o in self.recovery_options if o.id == option_id), None)
        if not opt:
            raise HTTPException(status_code=404, detail=f"Recovery option '{option_id}' not found.")
        self.current_trains = opt.trains
        self.applied_option_id = option_id

    def _recompute(self, keep_applied: bool = False) -> None:
        if not keep_applied:
            self.current_trains = apply_disruptions_to_schedule(
                self.baseline_trains, self.active_disruptions, self.sections
            )
            self.recovery_options = generate_recovery_options(
                self.current_trains,
                self.baseline_trains,
                self.stations,
                self.sections,
                self.active_disruptions,
                self.connection_pairs,
            )

    def build_response(self) -> SystemStateResponse:
        conflicts = detect_conflicts(
            self.current_trains, self.stations, self.sections, self.active_disruptions
        )
        conn_alerts = compute_connection_alerts(self.current_trains, self.connection_pairs)
        kpis = compute_kpis(self.current_trains, self.baseline_trains, conflicts, conn_alerts)
        plat_preds = compute_platform_predictions(
            self.current_trains, self.baseline_trains, self.stations, conflicts
        )
        explanations = generate_explanations(
            self.current_trains,
            self.baseline_trains,
            self.active_disruptions,
            plat_preds,
            conn_alerts,
            self.applied_option_id,
        )
        return SystemStateResponse(
            stations=self.stations,
            sections=self.sections,
            baseline_trains=self.baseline_trains,
            current_trains=self.current_trains,
            active_disruptions=self.active_disruptions,
            conflicts=conflicts,
            kpis=kpis,
            recovery_options=self.recovery_options,
            applied_option_id=self.applied_option_id,
            connection_alerts=conn_alerts,
            explanations=explanations,
        )


STATE = EngineState()


@app.get("/", include_in_schema=False)
def serve_dashboard():
    if FRONTEND_PATH.exists():
        return FileResponse(FRONTEND_PATH)
    return {"message": "RailPulse AI API running. Frontend not found."}


@app.get("/api/health")
def health_check() -> Dict[str, str]:
    return {"status": "ok", "engine": "RailPulse AI v1.0"}


@app.get("/api/state", response_model=SystemStateResponse)
def get_state() -> SystemStateResponse:
    return STATE.build_response()


@app.post("/api/chaos/trigger", response_model=SystemStateResponse)
def trigger_chaos(req: ChaosTriggerRequest) -> SystemStateResponse:
    STATE.trigger_disruption(req)
    return STATE.build_response()


@app.post("/api/chaos/reset", response_model=SystemStateResponse)
def reset_chaos() -> SystemStateResponse:
    STATE.reset()
    return STATE.build_response()


@app.post("/api/reschedule/apply", response_model=SystemStateResponse)
def apply_reschedule(req: ApplyOptionRequest) -> SystemStateResponse:
    STATE.apply_recovery_option(req.option_id)
    return STATE.build_response()


@app.get("/api/passenger/explain/{train_id}", response_model=TrainExplanation)
def explain_train(train_id: str) -> TrainExplanation:
    state = STATE.build_response()
    exp = state.explanations.get(train_id)
    if not exp:
        raise HTTPException(status_code=404, detail=f"Train '{train_id}' not found.")
    return exp


@app.get("/api/scenarios")
def list_scenarios() -> List[Dict]:
    if not SCENARIOS_PATH.exists():
        return []
    return json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))


@app.post("/api/scenarios/{scenario_id}/load", response_model=SystemStateResponse)
def load_scenario(scenario_id: str) -> SystemStateResponse:
    scenarios = list_scenarios()
    target = next((s for s in scenarios if s.get("id") == scenario_id), None)
    if not target:
        raise HTTPException(status_code=404, detail=f"Scenario '{scenario_id}' not found.")
    STATE.reset()
    for dis in target.get("disruptions", []):
        STATE.trigger_disruption(ChaosTriggerRequest(**dis))
    return STATE.build_response()
