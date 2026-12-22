# RailPulse AI — Architecture & Design

## System Overview
RailPulse AI is a deterministic-first railway resilience and passenger intelligence engine. Instead of relying on LLM arithmetic for safety-critical train scheduling, all headway checks, single-line block clearances, platform swaps, and connection risk calculations are computed deterministically in Python, while natural-language explanations translate those exact solver decisions into clear passenger guidance.

## Architecture Diagram

```mermaid
flowchart TD
    UI["Control Room & Passenger Dashboard (HTML / Tailwind / SVG Time-Space Chart)"]
    API["FastAPI REST Layer (/api/state, /api/chaos/trigger, /api/reschedule/apply, /api/scenarios)"]
    DATA["Mock Indian Railways Dataset (CSMT–KYN–KJT–LNL–PUNE–DD, 8 Trains, Connections)"]
    CHAOS["Live Chaos Simulator (Signal Fault, Monsoon Rain, Loco Breakdown, Festival Surge, Maintenance)"]
    CONFLICT["Conflict & Headway Checker (Single-Line Overlap, Double-Line Headway, Platform Buffer)"]
    SOLVER["Priority-Weighted Rescheduler (Express > Mail > Passenger > Freight)"]
    PAX["Passenger Intelligence (Smart Platform Confidence, Connection Risk Alert, NL Explainer)"]

    UI <-->|JSON / HTTP| API
    API --> DATA
    API --> CHAOS
    CHAOS --> CONFLICT
    CONFLICT --> SOLVER
    SOLVER -->|"3 Recovery Options + Trade-offs"| API
    SOLVER --> PAX
    PAX --> API
```

## Core Modules
1. **`backend/dataset.py`**: Models the Mumbai CSMT – Pune – Daund corridor including single-line ghat bottlenecks (`KJT-LNL`, `PUNE-DD`), double-line sections, station platform counts, loop lines, incoming rake delays, and passenger transfer pairs.
2. **`backend/chaos.py`**: Injects real-time disruptions (signal faults, monsoon speed restrictions, locomotive failures, festival crowd surges, and track maintenance blocks) and propagates raw delays across downstream stops.
3. **`backend/engine.py`**:
   - **Conflict & Headway Checker**: Enforces minimum section headway (6–8 min), non-overlapping single-line occupancy, and 3-minute station platform clearance buffers.
   - **Recovery Options Generator**: Produces 3 deterministic recovery plans (`Priority Hold & Loop Overtake`, `Platform Swap & Buffer Compression`, `Freight Deferral & Feeder Short-Turn`) with exact KPI trade-offs.
   - **Passenger Predictors & Explainer**: Computes platform confidence scores (42%–99%), flags `SAFE` / `TIGHT` / `MISSED` connections with auto-suggested next viable trains, and generates plain-English *"Why did my train change?"* explanations.
4. **`frontend/index.html`**: Interactive SVG Time-Space Trajectory chart (Baseline dashed vs. Live solid), Chaos Simulator controls, KPI cards, Recovery Plan selector, and Passenger Hub.
