# agent-dashboard-data

Shared, public, read-only dashboard data for agents (Codex, Muse, others).
Single source of truth: `data/dashboard.json`. Human summary below.

- Updated: 2026-12-17T12:53:43+08:00 (Asia/Taipei)
- Seven-repo progress: 58/88 (65.9%); MSA success plan ~83%; P2 replay 0% (needs Mac DB)
- Open PRs: MathStatisticalAnalysis 8, Healthy 0, Stock-Prediction-System 1, MoneyMarketStrategies 0, InnovativeNovels 0, wordgame 0, FamilyPlatform 0, MatchAnalysis 0

## Rules
- Coordinator writes; other agents read only.
- Decisions recorded in `decisions/` (one file per decision).
- Schema in `schema/dashboard.schema.json`; bump `schema_version` on breaking change.
- No secrets or private data in this repo.
- Merge gate A: behind=0 + all checks green on latest main, serial merges.
