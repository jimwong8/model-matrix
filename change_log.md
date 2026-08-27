# Model Matrix Change Log


## 2026-05-27 | Replacement Event

| Field | Value |
|-------|-------|
| Timestamp | 2026-05-27T01:11:50Z |
| New Model | xstx/claude-opus-4-7-thinking |
| Role | Architect |
| Old Model | atlascloud/owen |
| Delta | Auto (delta > 5%) |
| Backup | backups/20260527_011150_Architect_atlascloud_owen.json |

### Score Comparison

| Role | Old Model | Old Score | New Model | New Score | Delta |
|------|-----------|-----------|-----------|-----------|-------|
| Architect | xstx/claude-opus-4-7-thinking | 84.7 | xstx/claude-opus-4-7-thinking | 84.7 | +0.0 |
| Builder | opencode-zen/minimax-m2.7 | 75.0 | xstx/claude-opus-4-7-thinking | 80.0 | +5.0 |
| Crafter | opencode-zen/mimo-v2.5-pro | 51.1 | xstx/claude-opus-4-7-thinking | 48.4 | -2.7 |
|| Scout | opencode-zen/deepseek-v4-flash | 76.7 | xstx/claude-opus-4-7-thinking | 45.7 | -31.0 |
---

## 2026-05-27 | New Candidate + Builder Replacement

| Field | Value |
|-------|-------|
| Timestamp | 2026-05-27T06:30:00Z |
| Event | 新增 atlascloud/owl 到 candidates，并替换 Builder occupant |
| New Model | atlascloud/owl |
| Role | Builder |
| Old Model | opencode-zen/minimax-m2.7 |
| Delta | Manual (score 78.5 > 75.0, +3.5) |
| Reason | 1M 上下文 + 免费 + 强 toolcall，更适合 Builder 角色 |

### atlascloud/owl 评分

| Architect | Builder | Crafter | Scout |
|-----------|---------|---------|-------|
| 72.9 | **78.5** | 50.5 | 73.3 |

### 变更后 Occupants

| 角色 | 模型 | 评分 |
|------|------|------|
| Architect | xstx/claude-opus-4-7-thinking | 84.7 |
| Builder | atlascloud/owl | 78.5 |
| Crafter | opencode-zen/mimo-v2.5-pro | 51.1 |
| Scout | opencode-zen/deepseek-v4-flash | 76.7 |
---

## 2026-06-18 — 移除xstx，切换到Copilot

- **Architect主模型**: `xstx/claude-opus-4-7-liang-thinking` → `copilot/claude-opus-4.8`
- **Architect兜底链F2**: `xstx/claude-sonnet-4-6-20260217-thinking` → `copilot/claude-opus-4.7`
- **移除候选池**: 移除7个xstx模型
- **新增候选池**: 添加5个Copilot模型（opus-4.8, opus-4.7, opus-4.6, sonnet-4.6, opus-4.5）
- **候选池**: 24 → 22 模型
- **Provider**: atlascloud + opencode-zen + copilot
- **Architect评分**: 84.7 → 84.1 (微降，仍然最强)
- **Builder/Crafter/Scout**: 不变
