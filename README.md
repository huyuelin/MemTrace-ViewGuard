# MemTrace / ViewGuard — PVLDB Vol. 20 Reproducibility Artifact

Official code, preregistration locks, verbatim prompts, sealed cryptographic receipts, vector figure generators, and LaTeX paper sources for:

> **Follow-Ups Are Queries over Views: Live-Database Pushdown Witnesses and Context Contracts for Conversational SQL Agents**
> Yuelin Hu, Wei Liu, Zhenbo Yu, Zhengxue Cheng, and Li Song* (*Corresponding author)

---

## Directory Layout

| Directory | Contents |
|---|---|
| `src/` | Core ViewGuard implementations: unified multi-engine backend (`viewguard_engine.py`), frozen pre-evaluation snapshots (`viewguard_v10.py`, `viewguard_v9.py`, `guard_v8.py`), bounded read-only SQLite runtime (`runtime.py`), and all verbatim prompts (`src/prompts/repair_and_gate_prompts.md`). |
| `scripts/eval/` | Deterministic split partitioner (`prepare_splits.py`), unit & single-turn inertness tests (`test_v8_engineering.py`, `test_v10_engineering.py`), SQLite/DuckDB multi-engine systems benchmarks (`bench_pushdown_scaling.py`, `bench_fair_systems.py`), and offline accuracy/McNemar/cluster-bootstrap evaluators (`eval_v9.py`, `eval_v10.py`, `eval_v11_all.py`, `eval_interaction.py`, `stratify_intent_drift.py`). |
| `scripts/figures/` | Publication-grade vector PDF generators (`publication_svg/build_fig1.py`–`build_fig5.py` with `vldb_verified_plot_data.json`, plus reference scripts) producing Figures 1–5. |
| `prereg/` | Pre-registration documents (`guard_v8_20261127.md`, `viewguard_v9_20261127.md`, `viewguard_v10_20261128.md`) sealed prior to opening blind `Reserve-61` (61 untouched schemas, 723 follow-ups). |
| `receipts/` | Cryptographically sealed JSON partition/freeze locks (`PARTITION_LOCK.json`, `FINAL_FREEZE_V8/V9/V10.json`), per-track score files (`SCORE_*.json`), external benchmark availability audits, multi-engine SQLite/DuckDB scaling receipts (`FAIR_SYSTEMS_MULTIENGINE_BENCH.json`, `EDGE_CASE_AND_DISPERSION_RECEIPT.json`), paraphrase robustness receipt (`PARAPHRASE_ROBUSTNESS_300.json`), and unified GPU verification receipt (`V12_UNIFIED_GPU_RECEIPT.json`). |
| `paper/` | Self-contained PVLDB LaTeX sources (`main.tex`, `sections/`, `tables/`, `figures/v11_neon/`, `references.bib`, `build.sh`) and compiled 12-page PDF (`memtrace-vldb2027-draft.pdf`). |
| `MANIFEST_SHA256.json` | Complete SHA-256 integrity manifest covering every file in this release. |
| `verify_artifact.py` | One-command SHA-256 & privacy verification script. |

---

## Quick Verification (Zero GPU Required)

```bash
# 1. Install pinned Python dependencies (Python 3.10+, SQLite >= 3.50, DuckDB 2.0.0)
pip install -r requirements.txt

# 2. Verify cryptographic SHA-256 integrity of all artifact files and receipts
python3 verify_artifact.py

# 3. Compile the 12-page PVLDB PDF from source (requires TeX Live / latexmk)
cd paper && bash build.sh
```

---

## Benchmark Provenance & External Datasets

Due to upstream dataset licensing, raw third-party SQLite databases are not redistributed here; download them from their official releases and place them under `datasets/`:
- **SParC** (`yu2019sparc`) & **CoSQL** (`yu2019cosql`): Yale Semantic Parsing benchmarks. Our deterministic salted hash split (`receipts/locks_and_freezes/PARTITION_LOCK.json`, salt `MemTraceV8Partition20261127`) partitions the 121 schemas disjoint from Dev-185 into `Dev-360` (30 DBs), `Clean-30` (30 DBs), and blind `Reserve-61` (61 DBs, 723 follow-ups).
- **BIRD** (`li2024bird`): Official BIRD Dev/Train SQLite databases (used for `BIRD-Drift-MT` and 71–598 MB large-database probing benchmarks).
- **TPC-H**: Generated locally via DuckDB's built-in `tpch` extension (`CALL dbgen(sf=0.1)` for SQLite and `CALL dbgen(sf=1)` for DuckDB).

## Model Checkpoints & Decoding Settings

All local open-weight models (`Qwen3.8-27B`, `Qwen3.5-27B`, `Qwen2.5-Coder-32B-Instruct`, `Qwen3-32B-Thinking`, `taicheng/MTSQL-R1-SPARC-4B`, `taicheng/MTSQL-R1-CoSQL-4B`) run with deterministic greedy decoding (`do_sample=False`, `temperature=0`, `enable_thinking=False` for standard checkpoints; `max_new_tokens=512` draft, `768` repair, `2048` thinking, `16` semantic gate). `DeepSeek-V4-Pro` runs via API at `temperature=0`, `max_tokens=4096`.
