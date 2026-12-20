# Pre-Registration Protocol: ViewGuard V9-Clean (Live-DB Hard Relational Witness + Hybrid Symbolic-Targeted Repair)

- Frozen source: `research/guard_v9_20261127/viewguard_v9.py` (SHA256 recorded in `results/diagnostics/guard_v9_20261127/FINAL_FREEZE_V9.json` prior to running Stage 3 on any confirmation split).
- Development gate passed on `DEV_POOL_360` (360 follow-ups / 30 strictly clean DBs):
  - `one_shot`: 273 -> 286 (+13:0, 10 DBs, p=0.000244, CI=[+1.67%, +5.56%], avg_calls=1.04)
  - `mtsql_selfcheck`: 275 -> 287 (+12:0, 9 DBs, p=0.000488, CI=[+1.39%, +5.28%], avg_calls=2.04)
  - `cqr_rewrite`: 242 -> 255 (+14:1, 9 DBs, p=0.000977, CI=[+1.39%, +6.11%], avg_calls=2.06)
  - `coe_edit`: 248 -> 261 (+13:0, 11 DBs, p=0.000244, CI=[+1.94%, +5.56%], avg_calls=2.05)
- Independent Confirmation Matrix (100% frozen, no post-hoc edits to `viewguard_v9.py`):
  - **C1**: SParC-Clean-Heldout (356 follow-ups / 30 strictly unseen clean DBs) on `Qwen3.8-27B` (5 pipes) & `Qwen3.5-27B` (2 pipes)
  - **C2**: Official SParC Dev (781 follow-ups / 20 DBs) on `Qwen3.8-27B` (4 pipes), `Qwen2.5-Coder-32B-Instruct` (2 pipes), `Qwen3-32B` Thinking ON (2 pipes)
  - **C3**: Official CoSQL Dev (714 follow-ups / 20 DBs) on `Qwen3.8-27B` (4 pipes) & `Qwen2.5-Coder-32B-Instruct` (2 pipes)
  - **C4**: Frontier Proprietary `DeepSeek-V4-Pro` (193 Official SParC Dev follow-ups, 4K budget, 2 pipes)
  - **C5**: Official SParC Dev Interaction-Level Predicted History (422 full conversations / 1,203 turns)
- Metrics: Strict execution match (primary), Multi-Instance Test-Suite execution accuracy (3 perturbed DB instances per schema), Column-Order-Insensitive match, Paired W:L, exact McNemar p, DB-cluster bootstrap 95% CI, end-to-end LLM calls & tokens, probe ms.
