from __future__ import annotations

from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class TrainCategory(str, Enum):
    EXPRESS = "Express"
    MAIL = "Mail"
    PASSENGER = "Passenger"
    FREIGHT = "Freight"


class LineType(str, Enum):
    DOUBLE = "double"
    SINGLE = "single"


class DisruptionType(str, Enum):
    SIGNAL_FAULT = "signal_fault"
    HEAVY_RAIN = "heavy_rain"
    LOCO_BREAKDOWN = "loco_breakdown"
    FESTIVAL_SURGE = "festival_surge"
    TRACK_MAINTENANCE = "track_maintenance"


class Station(BaseModel):
    code: str
    name: str
    km_marker: float
    platforms: int
    has_loop_line: bool = True
    historical_delay_factor: float = Field(
        default=1.0, description="Multiplier for typical station congestion delay"
    )
    is_junction: bool = False


class TrackSection(BaseModel):
    id: str
    from_station: str
    to_station: str
    distance_km: float
    line_type: LineType
    max_speed_kmph: int
    min_headway_min: int = 6
    monsoon_sensitive: bool = False


class ScheduleStop(BaseModel):
    station_code: str
    arrival_min: int  # Minutes from 06:00 AM baseline (e.g., 0 = 06:00, 90 = 07:30)
    departure_min: int
    platform: int
    min_dwell_min: int = 2
    buffer_min: int = 3
    status_note: str = "On Schedule"


class Train(BaseModel):
    id: str
    name: str
    category: TrainCategory
    priority: int = Field(
        description="1=Express (highest), 2=Mail, 3=Passenger, 4=Freight (lowest)"
    )
    passenger_load: int
    coaches: int
    incoming_rake_id: Optional[str] = None
    incoming_rake_delay_min: int = 0
    stops: List[ScheduleStop]


class DisruptionEvent(BaseModel):
    id: str
    type: DisruptionType
    title: str
    description: str
    section_id: Optional[str] = None
    station_code: Optional[str] = None
    train_id: Optional[str] = None
    delay_minutes: int = 0
    speed_reduction_pct: float = 0.0
    extra_dwell_min: int = 0
    passenger_surge_pct: float = 0.0
    start_min: int = 30
    duration_min: int = 60


class ConflictItem(BaseModel):
    id: str
    conflict_type: str  # "track_headway" | "single_line_overlap" | "platform_overlap"
    location: str
    train_a: str
    train_b: str
    time_window: str
    overlap_minutes: int
    severity: str  # "HIGH" | "MEDIUM"


class ConnectionPair(BaseModel):
    id: str
    feeder_train_id: str
    connecting_train_id: str
    station_code: str
    transferring_passengers: int
    min_transfer_min: int = 10


class ConnectionRiskAlert(BaseModel):
    connection_id: str
    feeder_train_id: str
    feeder_train_name: str
    connecting_train_id: str
    connecting_train_name: str
    station_code: str
    transferring_passengers: int
    available_transfer_min: int
    required_transfer_min: int
    risk_level: str  # "SAFE" | "TIGHT" | "MISSED"
    next_viable_train_id: Optional[str] = None
    next_viable_train_name: Optional[str] = None
    next_viable_departure: Optional[str] = None
    message: str


class PlatformPrediction(BaseModel):
    train_id: str
    train_name: str
    station_code: str
    predicted_platform: int
    scheduled_platform: int
    confidence_pct: int
    coach_guidance: str
    rationale: str


class TrainExplanation(BaseModel):
    train_id: str
    train_name: str
    category: TrainCategory
    total_delay_min: int
    status_badge: str
    why_changed: str
    passenger_action: str
    platform_predictions: List[PlatformPrediction]
    connection_alerts: List[ConnectionRiskAlert]


class RecoveryOption(BaseModel):
    id: str
    strategy_key: str
    title: str
    summary: str
    actions_taken: List[str]
    avg_delay_min: float
    on_time_pct: float
    affected_passengers: int
    conflicts_resolved: int
    remaining_conflicts: int
    missed_connections: int
    trade_off_note: str
    trains: List[Train]
    conflicts: List[ConflictItem]


class DashboardKPIs(BaseModel):
    avg_delay_min: float
    on_time_pct: float
    missed_connections: int
    platform_conflicts: int
    track_conflicts: int
    total_affected_passengers: int


class ChaosTriggerRequest(BaseModel):
    type: DisruptionType
    section_id: Optional[str] = None
    station_code: Optional[str] = None
    train_id: Optional[str] = None
    severity_minutes: int = 45


class ApplyOptionRequest(BaseModel):
    option_id: str


class SystemStateResponse(BaseModel):
    stations: List[Station]
    sections: List[TrackSection]
    baseline_trains: List[Train]
    current_trains: List[Train]
    active_disruptions: List[DisruptionEvent]
    conflicts: List[ConflictItem]
    kpis: DashboardKPIs
    recovery_options: List[RecoveryOption]
    applied_option_id: Optional[str] = None
    connection_alerts: List[ConnectionRiskAlert]
    explanations: Dict[str, TrainExplanation]
