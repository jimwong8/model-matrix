# Model Matrix (Hermes)

4-Model Role-Specialized Panel for Hermes Agent — routes tasks to the optimal model
based on 4 specialized roles: **Architect / Builder / Crafter / Scout**.

Adapted from [opencode-matrix](https://github.com/jimwong8/opencode-matrix) for the
Hermes Agent skill system. This repository contains the **core source code** of the
`model-matrix` Hermes skill (the live copy lives in `~/.hermes/skills/model-matrix/`).

## Roles

| Role | Primary model | Responsibility |
|------|---------------|----------------|
| 🧠 Architect | `longcat/LongCat-2.0` | System design, architecture decisions, complex reasoning, code review, orchestration (1M ctx, 1.6T MoE, free) |
| ⚒️ Builder | `longcat/LongCat-2.0` | Backend implementation, API dev, data models, large refactors, tool writing |
| 🎨 Crafter | `opencode-go/mimo-v2.5-pro` | Frontend, UI/UX, docs, multimodal (only model in pool with vision) |
| 🔍 Scout | `opencode-go/deepseek-v4-flash` | Code search, info gathering, tests, quick queries (fastest + cheapest) |

Each role has a multi-level fallback chain spanning multiple providers for high availability.

## Scoring

Scores are computed via a 6-dimension weighted model:

| Dimension | Architect | Builder | Crafter | Scout |
|-----------|-----------|---------|---------|-------|
| reasoning | 4.0 | 2.5 | 1.5 | 0.5 |
| context | 2.0 | 3.0 | 1.0 | 1.0 |
| toolcall | 1.5 | 3.0 | 2.0 | 2.0 |
| vision | 0.0 | 0.0 | 3.0 | 0.0 |
| cheap | 0.5 | 1.0 | 1.0 | 3.0 |
| fast | 0.5 | 0.5 | 1.0 | 4.0 |

## Components

```
auto_replace.py        — live evaluation + auto-replacement of models (>5% delta threshold)
scoring_engine.py      — score_model_for_role(), score_all_roles()
evaluator.py           — evaluate_replacement(), get_best_replacement()
capability_router.py   — capability-aware routing: detect needs → filter → rank → dedup
cache_optimizer.py     — session model stickiness + cooldown (prefix-cache friendly)
model_pool.json        — candidates + occupants + fallback_chains + routing config
scripts/               — usage detection + shell shortcuts
```

## Usage

```bash
# Evaluate a candidate model before adding to pool
python3 auto_replace.py <model> --dry-run

# Add to candidates first, then evaluate/replace
python3 auto_replace.py <model>

# Show current matrix
python3 auto_replace.py list

# Capability-aware routing
python3 capability_router.py

# Detect matrix usage in any session
python3 scripts/check_matrix_usage.py
```

## Requirements

- Python 3.11+
- Models must be configured in the Hermes `~/.hermes/config.yaml` `providers` section
- Candidates must be present in `model_pool.json` before `auto_replace.py` can evaluate them

## License

Provided as-is for personal infrastructure use.
