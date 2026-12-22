# 2-Minute Judge Pitch Script — RailPulse AI

**[0:00 – 0:25 | The Hook & Problem]**
"Every monsoon or festival season, Indian Railways' static timetables break down. One 45-minute signal fault in the Bhor Ghat between Karjat and Lonavala triggers a chain reaction: Express trains get stuck behind freight, platforms at Pune Junction double-book, passengers miss connecting trains, and nobody gets a clear explanation until it's too late.

We built **RailPulse AI** — a deterministic-first Smart Railway Schedule & Resilience Engine that turns chaotic disruptions into conflict-free recovery plans in milliseconds."

**[0:25 – 0:55 | Live Demo: Chaos Simulator & Conflict Detection]**
"Here is our live control room modeling the **Mumbai CSMT – Pune – Daund** corridor, complete with single-line ghat bottlenecks, incoming rake delays, and real passenger transfers.
Let's trigger a **45-Minute Signal Fault** on `KJT-LNL` *(click scenario button)*.
Immediately, our **Time-Space Trajectory Chart** shifts from the dashed baseline to the red-ringed disrupted state. Our KPI cards flag the exact average delay, missed connections, and platform/track headway overlaps."

**[0:55 – 1:30 | Deterministic Solver & Trade-offs]**
"Instead of guessing with an LLM, our deterministic solver enforces Express > Mail > Passenger > Freight priority and generates **3 actionable recovery plans** with clear trade-offs:
1. **Priority Hold & Loop Overtake** — side-tracks freight into station loops and holds connecting trains briefly to save 210+ transferring passengers.
2. **Platform Swap & Buffer Compression** — trims safe dwell buffers and reassigns Pune platforms to minimize average delay.
3. **Freight Deferral & Feeder Short-Turn** — clears junction gridlock completely.
When we click **Apply Recovery Plan**, all track and platform conflicts drop to zero and the Time-Space chart updates live."

**[1:30 – 2:00 | Passenger-Centric Intelligence & Close]**
"Finally, passengers aren't left in the dark. In the **Passenger Hub**, they get:
- A **Smart Platform Predictor** with a live confidence score based on incoming rake delay and station congestion.
- **Connection Risk Alerts** that auto-flag tight transfers and recommend the next viable train.
- And a plain-English **'Why did my train change?'** explainer backed by exact solver rules.

RailPulse AI: Zero hallucinated math, instant conflict resolution, and transparent passenger trust. Thank you!"
