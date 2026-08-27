#!/usr/bin/env python3
"""
Model Matrix Auto-Replace
自动评估新模型并执行替换（无需人工确认）
"""
import json
import os
import sys
import shutil
from datetime import datetime
from typing import Optional

import scoring_engine
import evaluator

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
POOL_PATH = os.path.join(SKILL_DIR, "model_pool.json")
BACKUP_DIR = os.path.join(SKILL_DIR, "backups")
CHANGELOG_PATH = os.path.join(SKILL_DIR, "change_log.md")
SKILL_PATH = os.path.join(SKILL_DIR, "SKILL.md")


def load_pool() -> dict:
    with open(POOL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_pool(pool: dict) -> None:
    """原子化保存池配置"""
    temp_path = POOL_PATH + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(pool, f, indent=2, ensure_ascii=False)
    os.replace(temp_path, POOL_PATH)


def create_backup(role: str, old_model: str) -> str:
    """创建备份并返回备份路径"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_name = f"{timestamp}_{role}_{old_model.replace('/', '_')}.json"
    backup_path = os.path.join(BACKUP_DIR, backup_name)
    
    pool = load_pool()
    backup_data = {
        "timestamp": datetime.now().isoformat(),
        "role": role,
        "old_model": old_model,
        "occupants": pool.get("occupants", {}),
        "fallback_chains": pool.get("fallback_chains", {})
    }
    
    with open(backup_path, "w", encoding="utf-8") as f:
        json.dump(backup_data, f, indent=2, ensure_ascii=False)
    
    return backup_path


def update_skill_md(role: str, new_model: str, new_score: float) -> None:
    """更新 SKILL.md 中的矩阵表格"""
    if not os.path.exists(SKILL_PATH):
        return
    
    with open(SKILL_PATH, "r", encoding="utf-8") as f:
        content = f.read()
    
    # 定义角色对应的行标记
    role_markers = {
        "Architect": "| 🧠 **Architect**",
        "Builder": "| ⚒️ **Builder**",
        "Crafter": "| 🎨 **Crafter**",
        "Scout": "| 🔍 **Scout**"
    }
    
    # 解析 new_model 获取 provider 和 model name
    parts = new_model.split("/")
    if len(parts) >= 2:
        provider = parts[0]
        model_name = "/".join(parts[1:])
    else:
        provider = "unknown"
        model_name = new_model
    
    # 找到并替换该角色对应的行
    marker = role_markers.get(role)
    if not marker:
        return
    
    # 构建新的行内容
    role_descriptions = {
        "Architect": "系统设计、架构决策、复杂推理、代码审查、编排调度",
        "Builder": "后端实现、API开发、数据模型、大型重构、工具编写",
        "Crafter": "前端开发、UI/UX、文档创作、多模态处理",
        "Scout": "代码搜索、信息收集、测试执行、构建验证、快速查询"
            }
    
            # 找到包含该 marker 的行并替换
    lines = content.split('\n')
    new_lines = []
    for line in lines:
        if marker in line:
            # 替换整行
            new_line = f"| {marker.split('|')[1].strip()} | `{model_name}` | {provider} | {new_score} | {role_descriptions.get(role, '')} |"
            new_lines.append(new_line)
        else:
            new_lines.append(line)
    
    with open(SKILL_PATH, "w", encoding="utf-8") as f:
        f.write('\n'.join(new_lines))


def append_changelog(
    new_model: str,
    role: str,
    old_model: str,
    scores: dict,
    backup_path: str,
    auto_trigger: bool
) -> None:
    """追加变更记录到 change_log.md"""
    timestamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    
    log_entry = f"""
## {datetime.now().strftime('%Y-%m-%d')} | Replacement Event

| Field | Value |
|-------|-------|
| Timestamp | {timestamp} |
| New Model | {new_model} |
| Role | {role} |
| Old Model | {old_model} |
| Delta | Auto (delta > 5%) |
| Backup | {backup_path} |

### Score Comparison

| Role | Old Model | Old Score | New Model | New Score | Delta |
|------|-----------|-----------|-----------|-----------|-------|
"""
    
    pool = load_pool()
    for r, new_score_val in scores.items():
        old_m = pool.get("occupants", {}).get(r, "")
        old_score_val = scoring_engine.score_model_for_role(old_m, r, pool)
        delta = new_score_val - old_score_val
        delta_str = f"+{delta:.1f}" if delta >= 0 else f"{delta:.1f}"
        log_entry += f"| {r} | {old_m} | {old_score_val:.1f} | {new_model} | {new_score_val:.1f} | {delta_str} |\n"
    
    log_entry += "---\n"
    
    # 追加到文件
    if os.path.exists(CHANGELOG_PATH):
        with open(CHANGELOG_PATH, "r", encoding="utf-8") as f:
            existing = f.read()
    else:
        existing = "# Model Matrix Change Log\n\n"
    
    with open(CHANGELOG_PATH, "w", encoding="utf-8") as f:
        f.write(existing + log_entry)


def auto_replace(new_model: str, dry_run: bool = True, force: bool = False) -> dict:
    """
    执行自动替换
    
    Args:
        new_model: 新模型名称
        dry_run: True 则只输出报告不实际修改
        force: True 则跳过 5% 阈值检查
    
    Returns:
        dict: 操作结果
    """
    pool = load_pool()
    
    # 评估替换
    result = evaluator.evaluate_replacement(new_model, pool)
    
    if not result["can_replace"] and not force:
        return {
            "action": "no_change",
            "reason": "No role meets the 5% threshold",
            "new_model": new_model,
            "scores": result.get("new_model_scores", {}),
            "replacements": result.get("replacements", [])
        }
    
    # 获取最佳替换
    best = evaluator.get_best_replacement(new_model, pool)
    
    if not best or best["delta"] <= 0 and not force:
        return {
            "action": "no_change",
            "reason": "No positive delta found (use --force to override)",
            "new_model": new_model,
            "scores": result.get("new_model_scores", {})
        }
    
    role = best["role"]
    old_model = best["old_model"]
    new_score = best["new_score"]
    
    if dry_run:
        return {
            "action": "dry_run",
            "role": role,
            "old_model": old_model,
            "new_model": new_model,
            "scores": result.get("new_model_scores", {}),
            "backup_path": None,
            "timestamp": datetime.now().isoformat()
        }
    
    # 实际执行替换
    backup_path = create_backup(role, old_model)
    
    # 更新 occupants
    pool["occupants"][role] = new_model
    save_pool(pool)
    
    # 更新 SKILL.md
    update_skill_md(role, new_model, new_score)
    
    # 记录变更
    append_changelog(new_model, role, old_model, result["new_model_scores"], backup_path, result["auto_trigger"])
    
    return {
        "action": "replaced",
        "role": role,
        "old_model": old_model,
        "new_model": new_model,
        "scores": result.get("new_model_scores", {}),
        "backup_path": backup_path,
        "timestamp": datetime.now().isoformat()
    }


def list_current_matrix() -> None:
    """列出当前矩阵"""
    pool = load_pool()
    print("Current Model Matrix:")
    print("-" * 70)
    print(f"{'Role':<12} {'Model':<35} {'Score':<8}")
    print("-" * 70)
    for role, model in pool.get("occupants", {}).items():
        score = scoring_engine.score_model_for_role(model, role, pool)
        print(f"{role:<12} {model:<35} {score:.1f}")
    print()
    
    # 列出所有候选
    print(f"All Candidates ({len(scoring_engine.list_candidates(pool))}):")
    for model in scoring_engine.list_candidates(pool):
        scores = scoring_engine.score_all_roles(model, pool)
        print(f"  {model}:")
        for role, score in scores.items():
            print(f"    {role}: {score:.1f}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python auto_replace.py <new_model> [--dry-run] [--force]")
        print("  python auto_replace.py list")
        print("  python auto_replace.py backup")
        sys.exit(1)
    
    cmd = sys.argv[1]
    
    if cmd == "list":
        list_current_matrix()
    elif cmd == "backup":
        pool = load_pool()
        for role, model in pool.get("occupants", {}).items():
            backup_path = create_backup(role, model)
            print(f"Backed up {role}: {model} -> {backup_path}")
    else:
        new_model = cmd
        dry_run = "--dry-run" in sys.argv
        force = "--force" in sys.argv
        
        result = auto_replace(new_model, dry_run=dry_run, force=force)
        
        print(f"\nResult: {result['action']}")
        if result['action'] == 'dry_run':
            print(f"  Would replace {result['role']} ({result['old_model']}) -> {result['new_model']}")
            print(f"  Scores: {result['scores']}")
        elif result['action'] == 'replaced':
            print(f"  Replaced {result['role']}: {result['old_model']} -> {result['new_model']}")
            print(f"  Backup: {result['backup_path']}")
        else:
            print(f"  Reason: {result.get('reason', 'N/A')}")