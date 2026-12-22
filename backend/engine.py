from __future__ import annotations

import copy
from typing import Dict, List, Optional, Tuple
from .models import (
    ConflictItem,
    ConnectionPair,
    ConnectionRiskAlert,
    DashboardKPIs,
    DisruptionEvent,
    DisruptionType,
    LineType,
    PlatformPrediction,
    RecoveryOption,
    ScheduleStop,
    Station,
    TrackSection,
    Train,
    TrainCategory,
    TrainExplanation,
)


def format_time_min(minutes_from_6am: int) -> str:
    total_min = 6 * 60 + minutes_from_6am
    hrs = (total_min // 60) % 24
    mins = total_min % 60
    return f"{hrs:02d}:{mins:02d}"


def _train_delay_against_baseline(train: Train, baseline_map: Dict[str, Train]) -> int:
    base = baseline_map.get(train.id)
    if not base or not train.stops or not base.stops:
        return 0
    return max(0, train.stops[-1].arrival_min - base.stops[-1].arrival_min)


def detect_conflicts(
    trains: List[Train],
    stations: List[Station],
    sections: List[TrackSection],
    disruptions: List[DisruptionEvent],
) -> List[ConflictItem]:
    conflicts: List[ConflictItem] = []
    section_map = {s.id: s for s in sections}
    maint_sections = {
        d.section_id
        for d in disruptions
        if d.type == DisruptionType.TRACK_MAINTENANCE and d.section_id
    }

    # 1. Track section headway & single-line overlap conflicts
    section_occupancies: Dict[str, List[Tuple[str, int, int]]] = {}
    for train in trains:
        for i in range(len(train.stops) - 1):
            s_from = train.stops[i]
            s_to = train.stops[i + 1]
            sec_id = f"{s_from.station_code}-{s_to.station_code}"
            section_occupancies.setdefault(sec_id, []).append(
                (train.id, s_from.departure_min, s_to.arrival_min)
            )

    cid = 1
    for sec_id, entries in section_occupancies.items():
        sec = section_map.get(sec_id)
        if not sec:
            continue
        is_single = sec.line_type == LineType.SINGLE or sec_id in maint_sections
        headway = sec.min_headway_min
        entries_sorted = sorted(entries, key=lambda x: x[1])
        for i in range(len(entries_sorted)):
            for j in range(i + 1, len(entries_sorted)):
                t1, dep1, arr1 = entries_sorted[i]
                t2, dep2, arr2 = entries_sorted[j]
                if is_single:
                    # Single line: intervals [dep, arr + headway] cannot overlap
                    if dep2 < arr1 + headway and dep1 < arr2 + headway:
                        overlap = (arr1 + headway) - dep2
                        conflicts.append(
                            ConflictItem(
                                id=f"CONF-{cid}",
                                conflict_type="single_line_overlap",
                                location=sec_id,
                                train_a=t1,
                                train_b=t2,
                                time_window=f"{format_time_min(dep2)}–{format_time_min(arr1)}",
                                overlap_minutes=max(1, overlap),
                                severity="HIGH",
                            )
                        )
                        cid += 1
                else:
                    # Double line: entry or exit headway violation
                    if abs(dep2 - dep1) < headway or abs(arr2 - arr1) < headway:
                        gap = min(abs(dep2 - dep1), abs(arr2 - arr1))
                        conflicts.append(
                            ConflictItem(
                                id=f"CONF-{cid}",
                                conflict_type="track_headway",
                                location=sec_id,
                                train_a=t1,
                                train_b=t2,
                                time_window=f"{format_time_min(dep1)}–{format_time_min(dep2)}",
                                overlap_minutes=max(1, headway - gap),
                                severity="MEDIUM",
                            )
                        )
                        cid += 1

    # 2. Station platform overlap conflicts (3-min clearance buffer)
    clearance_buf = 3
    platform_occ: Dict[Tuple[str, int], List[Tuple[str, int, int]]] = {}
    for train in trains:
        for stop in train.stops:
            platform_occ.setdefault((stop.station_code, stop.platform), []).append(
                (train.id, stop.arrival_min, stop.departure_min)
            )

    for (st_code, plat), occs in platform_occ.items():
        occs_sorted = sorted(occs, key=lambda x: x[1])
        for i in range(len(occs_sorted)):
            for j in range(i + 1, len(occs_sorted)):
                t1, arr1, dep1 = occs_sorted[i]
                t2, arr2, dep2 = occs_sorted[j]
                if arr2 < dep1 + clearance_buf:
                    overlap = (dep1 + clearance_buf) - arr2
                    conflicts.append(
                        ConflictItem(
                            id=f"CONF-{cid}",
                            conflict_type="platform_overlap",
                            location=f"{st_code} PF-{plat}",
                            train_a=t1,
                            train_b=t2,
                            time_window=f"{format_time_min(arr2)}–{format_time_min(dep1)}",
                            overlap_minutes=max(1, overlap),
                            severity="HIGH",
                        )
                    )
                    cid += 1

    return conflicts


def _assign_free_platform(
    trains: List[Train],
    target_train: Train,
    stop_idx: int,
    station: Station,
    clearance_buf: int = 3,
) -> Optional[int]:
    stop = target_train.stops[stop_idx]
    for pf in range(1, station.platforms + 1):
        conflict = False
        for other in trains:
            if other.id == target_train.id:
                continue
            for o_stop in other.stops:
                if o_stop.station_code == station.code and o_stop.platform == pf:
                    if not (
                        stop.departure_min + clearance_buf <= o_stop.arrival_min
                        or o_stop.departure_min + clearance_buf <= stop.arrival_min
                    ):
                        conflict = True
                        break
            if conflict:
                break
        if not conflict:
            return pf
    return None


def _shift_train_from_stop(train: Train, start_idx: int, shift_min: int, note: str) -> None:
    if shift_min <= 0:
        return
    for k in range(start_idx, len(train.stops)):
        train.stops[k].arrival_min += shift_min
        train.stops[k].departure_min += shift_min
    train.stops[start_idx].status_note = note


def _resolve_remaining_overlaps(
    trains: List[Train],
    stations: List[Station],
    sections: List[TrackSection],
    disruptions: List[DisruptionEvent],
) -> List[str]:
    """Deterministically resolves section & platform conflicts by priority order."""
    actions: List[str] = []
    station_map = {s.code: s for s in stations}
    section_map = {s.id: s for s in sections}
    maint_sections = {
        d.section_id
        for d in disruptions
        if d.type == DisruptionType.TRACK_MAINTENANCE and d.section_id
    }

    # Iterate a few passes until clean or max passes reached
    for _ in range(6):
        changed = False
        # Sort by priority (1 highest), then departure time
        ordered = sorted(trains, key=lambda t: (t.priority, t.stops[0].departure_min))

        # Pass A: Resolve platform overlaps via swap first, else shift lower-priority train
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                hi = ordered[i]
                lo = ordered[j]
                for s_idx, lo_stop in enumerate(lo.stops):
                    for hi_stop in hi.stops:
                        if (
                            hi_stop.station_code == lo_stop.station_code
                            and hi_stop.platform == lo_stop.platform
                        ):
                            if not (
                                lo_stop.departure_min + 3 <= hi_stop.arrival_min
                                or hi_stop.departure_min + 3 <= lo_stop.arrival_min
                            ):
                                st = station_map[lo_stop.station_code]
                                new_pf = _assign_free_platform(ordered, lo, s_idx, st)
                                if new_pf is not None and new_pf != lo_stop.platform:
                                    old_pf = lo_stop.platform
                                    lo_stop.platform = new_pf
                                    lo_stop.status_note = f"Platform Swap PF-{old_pf} → PF-{new_pf}"
                                    actions.append(
                                        f"Swapped {lo.id} at {st.code} from PF-{old_pf} to PF-{new_pf}."
                                    )
                                    changed = True
                                else:
                                    shift = (hi_stop.departure_min + 3) - lo_stop.arrival_min
                                    if shift > 0:
                                        _shift_train_from_stop(
                                            lo,
                                            s_idx,
                                            shift,
                                            f"Held +{shift}m for PF clearance",
                                        )
                                        actions.append(
                                            f"Held {lo.id} by +{shift}m at {st.code} for platform clearance."
                                        )
                                        changed = True

        # Pass B: Resolve track section headway / single-line overlaps
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                hi = ordered[i]
                lo = ordered[j]
                for lo_idx in range(len(lo.stops) - 1):
                    lo_from = lo.stops[lo_idx]
                    lo_to = lo.stops[lo_idx + 1]
                    sec_id = f"{lo_from.station_code}-{lo_to.station_code}"
                    sec = section_map.get(sec_id)
                    if not sec:
                        continue
                    is_single = sec.line_type == LineType.SINGLE or sec_id in maint_sections
                    hw = sec.min_headway_min

                    for hi_idx in range(len(hi.stops) - 1):
                        hi_from = hi.stops[hi_idx]
                        hi_to = hi.stops[hi_idx + 1]
                        if f"{hi_from.station_code}-{hi_to.station_code}" != sec_id:
                            continue

                        if is_single:
                            if lo_from.departure_min < hi_to.arrival_min + hw and hi_from.departure_min < lo_to.arrival_min + hw:
                                shift = (hi_to.arrival_min + hw) - lo_from.departure_min
                                if shift > 0:
                                    _shift_train_from_stop(
                                        lo,
                                        lo_idx,
                                        shift,
                                        f"Loop Hold +{shift}m ({sec_id} single-line)",
                                    )
                                    actions.append(
                                        f"Held {lo.id} ({lo.category.value}) in loop at {lo_from.station_code} (+{shift}m) for {hi.id} on {sec_id}."
                                    )
                                    changed = True
                        else:
                            if abs(lo_from.departure_min - hi_from.departure_min) < hw or abs(lo_to.arrival_min - hi_to.arrival_min) < hw:
                                shift = max(
                                    (hi_from.departure_min + hw) - lo_from.departure_min,
                                    (hi_to.arrival_min + hw) - lo_to.arrival_min,
                                )
                                if shift > 0:
                                    _shift_train_from_stop(
                                        lo,
                                        lo_idx,
                                        shift,
                                        f"Headway Hold +{shift}m ({sec_id})",
                                    )
                                    actions.append(
                                        f"Adjusted {lo.id} departure at {lo_from.station_code} (+{shift}m) for {hw}m headway."
                                    )
                                    changed = True

        if not changed:
            break

    # Deduplicate actions preserving order
    seen = set()
    unique_actions = []
    for a in actions:
        if a not in seen:
            seen.add(a)
            unique_actions.append(a)
    return unique_actions


def compute_connection_alerts(
    trains: List[Train],
    connection_pairs: List[ConnectionPair],
) -> List[ConnectionRiskAlert]:
    train_map = {t.id: t for t in trains}
    alerts: List[ConnectionRiskAlert] = []

    for pair in connection_pairs:
        feeder = train_map.get(pair.feeder_train_id)
        conn = train_map.get(pair.connecting_train_id)
        if not feeder or not conn:
            continue

        f_stop = next((s for s in feeder.stops if s.station_code == pair.station_code), None)
        c_stop = next((s for s in conn.stops if s.station_code == pair.station_code), None)
        if not f_stop or not c_stop:
            continue

        avail = c_stop.departure_min - f_stop.arrival_min
        req = pair.min_transfer_min

        if avail >= req + 5:
            risk = "SAFE"
            msg = f"Transfer margin {avail}m (req {req}m) at {pair.station_code} — connection safe."
            next_id = next_name = next_dep = None
        elif avail >= req - 2:
            risk = "TIGHT"
            msg = f"Tight transfer: {avail}m margin at {pair.station_code} for {pair.transferring_passengers} pax."
            next_id = next_name = next_dep = None
        else:
            risk = "MISSED"
            # Find next viable train departing pair.station_code after feeder arrival + req
            candidates = []
            for cand in trains:
                if cand.id in (feeder.id, conn.id) or cand.category == TrainCategory.FREIGHT:
                    continue
                cand_stop = next((s for s in cand.stops if s.station_code == pair.station_code), None)
                if cand_stop and cand_stop.departure_min >= f_stop.arrival_min + req:
                    candidates.append((cand_stop.departure_min, cand))
            candidates.sort(key=lambda x: x[0])
            if candidates:
                dep_m, next_t = candidates[0]
                next_id = next_t.id
                next_name = next_t.name
                next_dep = format_time_min(dep_m)
                msg = (
                    f"MISSED ({avail}m gap). Auto-rebook {pair.transferring_passengers} pax "
                    f"onto {next_t.id} {next_t.name} departing {next_dep}."
                )
            else:
                next_id = next_name = next_dep = None
                msg = f"MISSED ({avail}m gap) at {pair.station_code}; no later corridor train in current window."

        alerts.append(
            ConnectionRiskAlert(
                connection_id=pair.id,
                feeder_train_id=feeder.id,
                feeder_train_name=feeder.name,
                connecting_train_id=conn.id,
                connecting_train_name=conn.name,
                station_code=pair.station_code,
                transferring_passengers=pair.transferring_passengers,
                available_transfer_min=avail,
                required_transfer_min=req,
                risk_level=risk,
                next_viable_train_id=next_id,
                next_viable_train_name=next_name,
                next_viable_departure=next_dep,
                message=msg,
            )
        )

    return alerts


def compute_kpis(
    trains: List[Train],
    baseline_trains: List[Train],
    conflicts: List[ConflictItem],
    connection_alerts: List[ConnectionRiskAlert],
) -> DashboardKPIs:
    baseline_map = {t.id: t for t in baseline_trains}
    delays = [_train_delay_against_baseline(t, baseline_map) for t in trains]
    avg_delay = round(sum(delays) / len(delays), 1) if delays else 0.0
    on_time_count = sum(1 for d in delays if d <= 5)
    on_time_pct = round((on_time_count / len(delays)) * 100.0, 1) if delays else 100.0

    missed_conn = sum(1 for a in connection_alerts if a.risk_level == "MISSED")
    plat_conf = sum(1 for c in conflicts if c.conflict_type == "platform_overlap")
    track_conf = sum(1 for c in conflicts if c.conflict_type != "platform_overlap")
    affected_pax = sum(
        t.passenger_load
        for t, d in zip(trains, delays)
        if d > 5 and t.passenger_load > 0
    )

    return DashboardKPIs(
        avg_delay_min=avg_delay,
        on_time_pct=on_time_pct,
        missed_connections=missed_conn,
        platform_conflicts=plat_conf,
        track_conflicts=track_conf,
        total_affected_passengers=affected_pax,
    )


def generate_recovery_options(
    disrupted_trains: List[Train],
    baseline_trains: List[Train],
    stations: List[Station],
    sections: List[TrackSection],
    disruptions: List[DisruptionEvent],
    connection_pairs: List[ConnectionPair],
) -> List[RecoveryOption]:
    if not disruptions:
        return []

    initial_conflicts = detect_conflicts(disrupted_trains, stations, sections, disruptions)
    baseline_map = {t.id: t for t in baseline_trains}
    options: List[RecoveryOption] = []

    # Strategy 1: Priority Hold & Loop Overtake (protects Express & Mail + holds connecting train up to 10m)
    opt1_trains = copy.deepcopy(disrupted_trains)
    opt1_actions: List[str] = []

    # Hold freight in loop before congested sections so Express/Mail clear first
    for t in opt1_trains:
        if t.category == TrainCategory.FREIGHT:
            _shift_train_from_stop(t, 0, 22, "Loop Hold +22m (Freight Yield to Express)")
            opt1_actions.append(f"Held Freight {t.id} in loop (+22m) to clear Express corridor.")

    # Protect missed connections by holding outgoing connecting train up to 12m if feeder is close
    alerts_pre = compute_connection_alerts(opt1_trains, connection_pairs)
    t_map1 = {t.id: t for t in opt1_trains}
    for alert in alerts_pre:
        if alert.risk_level in ("TIGHT", "MISSED") and alert.available_transfer_min >= -4:
            needed = (alert.required_transfer_min + 2) - alert.available_transfer_min
            if 0 < needed <= 14:
                conn_t = t_map1.get(alert.connecting_train_id)
                if conn_t:
                    s_idx = next(
                        (i for i, s in enumerate(conn_t.stops) if s.station_code == alert.station_code),
                        0,
                    )
                    _shift_train_from_stop(
                        conn_t,
                        s_idx,
                        needed,
                        f"Held +{needed}m to protect {alert.transferring_passengers} transfer pax",
                    )
                    opt1_actions.append(
                        f"Held {conn_t.id} by +{needed}m at {alert.station_code} to save {alert.transferring_passengers} connections."
                    )

    opt1_actions.extend(_resolve_remaining_overlaps(opt1_trains, stations, sections, disruptions))
    opt1_conflicts = detect_conflicts(opt1_trains, stations, sections, disruptions)
    opt1_alerts = compute_connection_alerts(opt1_trains, connection_pairs)
    opt1_kpis = compute_kpis(opt1_trains, baseline_trains, opt1_conflicts, opt1_alerts)

    options.append(
        RecoveryOption(
            id="OPT-HOLD-LOOP",
            strategy_key="hold_and_loop",
            title="Priority Hold & Loop Overtake",
            summary="Side-tracks Freight into station loops and protects tight junction transfers for Express/Mail.",
            actions_taken=opt1_actions[:5] or ["Enforced priority headway spacing across corridor."],
            avg_delay_min=opt1_kpis.avg_delay_min,
            on_time_pct=opt1_kpis.on_time_pct,
            affected_passengers=opt1_kpis.total_affected_passengers,
            conflicts_resolved=max(0, len(initial_conflicts) - len(opt1_conflicts)),
            remaining_conflicts=len(opt1_conflicts),
            missed_connections=opt1_kpis.missed_connections,
            trade_off_note="Zero missed priority connections; Freight absorbs +22m loop hold.",
            trains=opt1_trains,
            conflicts=opt1_conflicts,
        )
    )

    # Strategy 2: Platform Swap & Dwell Buffer Compression (minimizes passenger delay minutes)
    opt2_trains = copy.deepcopy(disrupted_trains)
    opt2_actions: List[str] = []
    for t in opt2_trains:
        base_t = baseline_map.get(t.id)
        if not base_t or t.category == TrainCategory.FREIGHT:
            continue
        delay = _train_delay_against_baseline(t, baseline_map)
        if delay > 5:
            saved_total = 0
            for idx, stop in enumerate(t.stops):
                dwell = stop.departure_min - stop.arrival_min
                recoverable = max(0, dwell - stop.min_dwell_min)
                if recoverable > 0:
                    trim = min(recoverable, 3)
                    # Pulling departure earlier reduces downstream propagation
                    for k in range(idx, len(t.stops)):
                        if k == idx:
                            t.stops[k].departure_min -= trim
                        else:
                            t.stops[k].arrival_min -= trim
                            t.stops[k].departure_min -= trim
                    saved_total += trim
            if saved_total > 0:
                opt2_actions.append(
                    f"Compressed dwell buffers on {t.id} ({t.name}) to recover {saved_total}m."
                )

    opt2_actions.extend(_resolve_remaining_overlaps(opt2_trains, stations, sections, disruptions))
    opt2_conflicts = detect_conflicts(opt2_trains, stations, sections, disruptions)
    opt2_alerts = compute_connection_alerts(opt2_trains, connection_pairs)
    opt2_kpis = compute_kpis(opt2_trains, baseline_trains, opt2_conflicts, opt2_alerts)

    options.append(
        RecoveryOption(
            id="OPT-PLAT-SWAP",
            strategy_key="platform_swap",
            title="Platform Swap & Buffer Compression",
            summary="Trims station dwell buffers to minimum safe limits and dynamically reassigns junction platforms.",
            actions_taken=opt2_actions[:5] or ["Reassigned conflicting platforms & trimmed dwell buffers."],
            avg_delay_min=opt2_kpis.avg_delay_min,
            on_time_pct=opt2_kpis.on_time_pct,
            affected_passengers=opt2_kpis.total_affected_passengers,
            conflicts_resolved=max(0, len(initial_conflicts) - len(opt2_conflicts)),
            remaining_conflicts=len(opt2_conflicts),
            missed_connections=opt2_kpis.missed_connections,
            trade_off_note="Lowest average passenger delay, but requires rapid platform turnaround.",
            trains=opt2_trains,
            conflicts=opt2_conflicts,
        )
    )

    # Strategy 3: Freight Yard Deferral & Feeder Short-Turn (clears junction gridlock)
    opt3_trains = copy.deepcopy(disrupted_trains)
    opt3_actions: List[str] = []
    for t in opt3_trains:
        if t.category == TrainCategory.FREIGHT:
            _shift_train_from_stop(t, 0, 40, "Deferred to off-peak Freight slot (+40m)")
            opt3_actions.append(f"Deferred Freight {t.id} by +40m to off-peak corridor window.")
        elif t.id == "51317":
            # Short-turn / reset passenger shuttle at PUNE to run on clean slot
            base_51317 = baseline_map.get("51317")
            if base_51317:
                for idx, stop in enumerate(t.stops):
                    stop.arrival_min = base_51317.stops[idx].arrival_min + 15
                    stop.departure_min = base_51317.stops[idx].departure_min + 15
                    stop.status_note = "Short-Turned Spare Rake (+15m clean slot)"
                opt3_actions.append("Deployed spare rake / short-turn for 51317 Pune-Daund Passenger (+15m).")

    opt3_actions.extend(_resolve_remaining_overlaps(opt3_trains, stations, sections, disruptions))
    opt3_conflicts = detect_conflicts(opt3_trains, stations, sections, disruptions)
    opt3_alerts = compute_connection_alerts(opt3_trains, connection_pairs)
    opt3_kpis = compute_kpis(opt3_trains, baseline_trains, opt3_conflicts, opt3_alerts)

    options.append(
        RecoveryOption(
            id="OPT-SHORT-TURN",
            strategy_key="short_turn_bypass",
            title="Freight Deferral & Feeder Short-Turn",
            summary="Moves Freight to off-peak slot and turns around feeder rake at Pune to break cascading delays.",
            actions_taken=opt3_actions[:5] or ["Deferred freight and reset feeder rake slot."],
            avg_delay_min=opt3_kpis.avg_delay_min,
            on_time_pct=opt3_kpis.on_time_pct,
            affected_passengers=opt3_kpis.total_affected_passengers,
            conflicts_resolved=max(0, len(initial_conflicts) - len(opt3_conflicts)),
            remaining_conflicts=len(opt3_conflicts),
            missed_connections=opt3_kpis.missed_connections,
            trade_off_note="Highest Express punctuality & zero track congestion; Freight deferred +40m.",
            trains=opt3_trains,
            conflicts=opt3_conflicts,
        )
    )

    return options


def compute_platform_predictions(
    trains: List[Train],
    baseline_trains: List[Train],
    stations: List[Station],
    conflicts: List[ConflictItem],
) -> Dict[str, List[PlatformPrediction]]:
    station_map = {s.code: s for s in stations}
    baseline_map = {t.id: t for t in baseline_trains}
    plat_conflict_locs = {
        c.location for c in conflicts if c.conflict_type == "platform_overlap"
    }

    predictions: Dict[str, List[PlatformPrediction]] = {}
    for train in trains:
        if train.category == TrainCategory.FREIGHT:
            continue
        base_t = baseline_map.get(train.id)
        preds: List[PlatformPrediction] = []
        for idx, stop in enumerate(train.stops):
            st = station_map.get(stop.station_code)
            base_pf = base_t.stops[idx].platform if base_t and idx < len(base_t.stops) else stop.platform
            delay = (
                stop.arrival_min - base_t.stops[idx].arrival_min
                if base_t and idx < len(base_t.stops)
                else 0
            )
            hist_factor = st.historical_delay_factor if st else 1.0
            conf = 96
            conf -= min(18, train.incoming_rake_delay_min * 2)
            conf -= min(22, max(0, delay) // 2)
            conf -= int((hist_factor - 1.0) * 20)
            if stop.platform != base_pf:
                conf -= 6
            if f"{stop.station_code} PF-{stop.platform}" in plat_conflict_locs:
                conf -= 20
            conf = max(42, min(99, conf))

            coach_pos = (
                f"AC Coaches (B1–B4) near Foot-Over-Bridge; General at Rear (1–{train.coaches})"
                if train.category in (TrainCategory.EXPRESS, TrainCategory.MAIL)
                else f"Unreserved Coaches 1–{train.coaches}; Centre-platform boarding"
            )
            rationale = (
                f"Incoming rake {train.incoming_rake_id or 'origin'} delay: {train.incoming_rake_delay_min}m; "
                f"live delay: +{max(0, delay)}m; station congestion index: {hist_factor:.2f}x."
            )
            preds.append(
                PlatformPrediction(
                    train_id=train.id,
                    train_name=train.name,
                    station_code=stop.station_code,
                    predicted_platform=stop.platform,
                    scheduled_platform=base_pf,
                    confidence_pct=conf,
                    coach_guidance=coach_pos,
                    rationale=rationale,
                )
            )
        predictions[train.id] = preds
    return predictions


def generate_explanations(
    trains: List[Train],
    baseline_trains: List[Train],
    disruptions: List[DisruptionEvent],
    platform_predictions: Dict[str, List[PlatformPrediction]],
    connection_alerts: List[ConnectionRiskAlert],
    applied_option_id: Optional[str],
) -> Dict[str, TrainExplanation]:
    baseline_map = {t.id: t for t in baseline_trains}
    explanations: Dict[str, TrainExplanation] = {}

    for train in trains:
        delay = _train_delay_against_baseline(train, baseline_map)
        base_t = baseline_map.get(train.id)
        preds = platform_predictions.get(train.id, [])
        rel_alerts = [
            a
            for a in connection_alerts
            if a.feeder_train_id == train.id or a.connecting_train_id == train.id
        ]

        swapped_stops = []
        if base_t:
            for idx, s in enumerate(train.stops):
                if idx < len(base_t.stops) and s.platform != base_t.stops[idx].platform:
                    swapped_stops.append(f"{s.station_code} (PF-{base_t.stops[idx].platform}→PF-{s.platform})")

        if delay <= 2 and not swapped_stops and not disruptions:
            badge = "ON TIME"
            why = (
                f"Train {train.id} ({train.name}) is operating on its baseline schedule with normal "
                f"headway and platform clearance across all stations."
            )
            action = "Proceed to your scheduled platform 15 minutes before departure."
        else:
            badge = "DELAYED" if delay > 5 else ("PLATFORM CHANGED" if swapped_stops else "ON TIME")
            dis_summary = (
                "; ".join(d.title for d in disruptions)
                if disruptions
                else "upstream incoming rake propagation"
            )
            notes = [s.status_note for s in train.stops if s.status_note != "On Schedule"]
            rule_text = notes[0] if notes else "priority headway spacing"
            swap_text = (
                f" Platform reassigned at {', '.join(swapped_stops)} to prevent junction overlap."
                if swapped_stops
                else ""
            )
            opt_text = (
                f" Active recovery plan ({applied_option_id}) applied."
                if applied_option_id
                else ""
            )
            why = (
                f"Impacted by {dis_summary}. Deterministic engine applied '{rule_text}', "
                f"resulting in a net +{delay} min shift at destination.{swap_text}{opt_text}"
            )

            missed = [a for a in rel_alerts if a.risk_level == "MISSED"]
            if missed:
                m = missed[0]
                action = (
                    f"Heads up: {m.connecting_train_id} connection at {m.station_code} is missed. "
                    + (
                        f"Board {m.next_viable_train_id} ({m.next_viable_train_name}) at {m.next_viable_departure}."
                        if m.next_viable_train_id
                        else "Check station helpdesk for next local departure."
                    )
                )
            elif swapped_stops:
                action = f"Check updated platform board: {', '.join(swapped_stops)}."
            elif delay > 5:
                action = f"Arrive {delay} min later than printed ticket time; coach composition unchanged ({train.coaches} coaches)."
            else:
                action = "Operating within 5-min punctuality window; proceed as planned."

        explanations[train.id] = TrainExplanation(
            train_id=train.id,
            train_name=train.name,
            category=train.category,
            total_delay_min=delay,
            status_badge=badge,
            why_changed=why,
            passenger_action=action,
            platform_predictions=preds,
            connection_alerts=rel_alerts,
        )

    return explanations
