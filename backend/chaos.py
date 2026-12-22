from __future__ import annotations

import copy
from typing import Dict, List
from .models import (
    ChaosTriggerRequest,
    DisruptionEvent,
    DisruptionType,
    TrackSection,
    Train,
)


def build_disruption_event(req: ChaosTriggerRequest, index: int) -> DisruptionEvent:
    sev = max(10, min(120, req.severity_minutes))
    if req.type == DisruptionType.SIGNAL_FAULT:
        section = req.section_id or "KJT-LNL"
        return DisruptionEvent(
            id=f"DIS-{index}",
            type=DisruptionType.SIGNAL_FAULT,
            title=f"{sev}-Min Signal Fault on {section}",
            description=f"Interlocking & axle-counter failure on {section} forcing manual block working.",
            section_id=section,
            delay_minutes=sev,
            start_min=45,
            duration_min=sev,
        )
    if req.type == DisruptionType.HEAVY_RAIN:
        section = req.section_id or "KJT-LNL"
        return DisruptionEvent(
            id=f"DIS-{index}",
            type=DisruptionType.HEAVY_RAIN,
            title=f"Monsoon Red Alert ({section})",
            description=f"Heavy rain (>95mm/hr) on {section}; 40% speed restriction & +6m station dwell.",
            section_id=section,
            delay_minutes=max(15, sev // 2),
            speed_reduction_pct=40.0,
            extra_dwell_min=6,
            start_min=20,
            duration_min=150,
        )
    if req.type == DisruptionType.LOCO_BREAKDOWN:
        target_train = req.train_id or "59001"
        section = req.section_id or "KJT-LNL"
        return DisruptionEvent(
            id=f"DIS-{index}",
            type=DisruptionType.LOCO_BREAKDOWN,
            title=f"Loco Breakdown: Train {target_train}",
            description=f"Traction motor failure on Train {target_train} stalling line on {section} for {sev}m.",
            train_id=target_train,
            section_id=section,
            delay_minutes=sev,
            start_min=50,
            duration_min=sev,
        )
    if req.type == DisruptionType.FESTIVAL_SURGE:
        station = req.station_code or "PUNE"
        return DisruptionEvent(
            id=f"DIS-{index}",
            type=DisruptionType.FESTIVAL_SURGE,
            title=f"Festival Crowd Surge at {station}",
            description=f"+35% passenger volume & +{max(6, sev // 5)}m boarding dwell at {station} and upstream hubs.",
            station_code=station,
            delay_minutes=max(8, sev // 4),
            extra_dwell_min=max(6, sev // 5),
            passenger_surge_pct=35.0,
            start_min=30,
            duration_min=180,
        )
    # TRACK_MAINTENANCE
    section = req.section_id or "LNL-PUNE"
    return DisruptionEvent(
        id=f"DIS-{index}",
        type=DisruptionType.TRACK_MAINTENANCE,
        title=f"Track Maintenance Block ({section})",
        description=f"Unplanned rail-weld repair on {section}; single-line working with {sev}m speed/block penalty.",
        section_id=section,
        delay_minutes=max(18, sev // 2),
        speed_reduction_pct=30.0,
        start_min=60,
        duration_min=120,
    )


def apply_disruptions_to_schedule(
    baseline_trains: List[Train],
    disruptions: List[DisruptionEvent],
    sections: List[TrackSection],
) -> List[Train]:
    """Propagates raw disruption impacts onto the baseline schedule before optimization."""
    trains = copy.deepcopy(baseline_trains)
    if not disruptions:
        return trains

    section_map: Dict[str, TrackSection] = {s.id: s for s in sections}

    for train in trains:
        cumulative_delay = train.incoming_rake_delay_min
        passenger_multiplier = 1.0

        for idx, stop in enumerate(train.stops):
            prev_station = train.stops[idx - 1].station_code if idx > 0 else None
            section_id = f"{prev_station}-{stop.station_code}" if prev_station else None

            for dis in disruptions:
                # Section-level disruption
                if section_id and dis.section_id == section_id:
                    sec = section_map.get(section_id)
                    if dis.type == DisruptionType.SIGNAL_FAULT:
                        if stop.arrival_min >= dis.start_min - 15:
                            cumulative_delay += dis.delay_minutes
                            stop.status_note = f"Delayed +{dis.delay_minutes}m ({dis.title})"
                    elif dis.type == DisruptionType.HEAVY_RAIN:
                        if sec and (sec.monsoon_sensitive or dis.section_id == section_id):
                            rain_delay = int(round((stop.arrival_min - train.stops[idx - 1].departure_min) * (dis.speed_reduction_pct / 100.0)))
                            cumulative_delay += max(10, rain_delay)
                            stop.status_note = f"Monsoon Caution +{max(10, rain_delay)}m"
                    elif dis.type == DisruptionType.LOCO_BREAKDOWN:
                        if dis.train_id == train.id:
                            cumulative_delay += dis.delay_minutes
                            stop.status_note = f"Loco Failure +{dis.delay_minutes}m"
                        elif stop.arrival_min >= dis.start_min - 10:
                            # Trailing train blocked behind stalled train
                            cascade = max(15, dis.delay_minutes - 10)
                            cumulative_delay += cascade
                            stop.status_note = f"Blocked behind {dis.train_id} (+{cascade}m)"
                    elif dis.type == DisruptionType.TRACK_MAINTENANCE:
                        maint_delay = max(12, dis.delay_minutes)
                        cumulative_delay += maint_delay
                        stop.status_note = f"Single-Line Caution +{maint_delay}m"

                # Station-level disruption (Festival Surge)
                if dis.type == DisruptionType.FESTIVAL_SURGE:
                    if dis.station_code == stop.station_code or dis.station_code is None:
                        cumulative_delay += dis.extra_dwell_min
                        passenger_multiplier = max(passenger_multiplier, 1.0 + dis.passenger_surge_pct / 100.0)
                        stop.status_note = f"Crowd Surge Dwell +{dis.extra_dwell_min}m"

            stop.arrival_min += cumulative_delay
            stop.departure_min += cumulative_delay

        if train.passenger_load > 0 and passenger_multiplier > 1.0:
            train.passenger_load = int(round(train.passenger_load * passenger_multiplier))

    return trains
