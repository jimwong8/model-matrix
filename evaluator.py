#!/usr/bin/env python3
"""
Model Matrix Evaluator
评估新模型能否替换当前角色 occupant
"""
import json
import os
import sys

# Ensure sibling modules are importable when loaded via importlib
_dir = os.path.dirname(os.path.abspath(__file__))
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import scoring_engine

POOL_PATH = os.path.join(os.path.dirname(__file__), "model_pool.json")
REPLACEMENT_THRESHOLD = 0.05  # 5% 阈值


def load_pool() -> dict:
    with open(POOL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def evaluate_replacement(new_model: str, pool: dict = None) -> dict:
    """
    评估新模型能否替换当前 occupant
    
    Args:
        new_model: 新模型名称（如 "opencode-zen/gpt-5"）
        pool: 可选，预加载的池配置
    
    Returns:
        dict: {
            "can_replace": bool,
            "replacements": [
                {
                    "role": str,
                    "new_model": str,
                    "new_score": float,
                    "old_model": str,
                    "old_score": float,
                    "delta": float,
                    "threshold_met": bool  # delta > old_score * 0.05
                }
            ],
            "auto_trigger": bool  # 至少有一个 threshold_met=True
        }
    """
    if pool is None:
        pool = load_pool()
    
    # 获取新模型在所有角色上的得分
    new_scores = scoring_engine.score_all_roles(new_model, pool)
    
    # 获取当前 occupant
    occupants = pool.get("occupants", {})
    
    # 评估每个角色
    replacements = []
    auto_trigger = False
    
    for role, old_model in occupants.items():
        old_score = scoring_engine.score_model_for_role(old_model, role, pool)
        new_score = new_scores.get(role, 0.0)
        delta = new_score - old_score
        
        # 阈值判断：delta > old_score * 0.05
        threshold_met = delta > (old_score * REPLACEMENT_THRESHOLD)
        
        replacement = {
            "role": role,
            "new_model": new_model,
            "new_score": new_score,
            "old_model": old_model,
            "old_score": old_score,
            "delta": round(delta, 1),
            "threshold_met": threshold_met
        }
        replacements.append(replacement)
        
        if threshold_met:
            auto_trigger = True
    
    # 只有当新模型在至少一个角色上超过阈值时才 can_replace
    can_replace = auto_trigger
    
    return {
        "can_replace": can_replace,
        "replacements": replacements,
        "auto_trigger": auto_trigger,
        "new_model_scores": new_scores
    }


def get_best_replacement(new_model: str, pool: dict = None) -> dict:
    """
    获取最佳替换建议（差值最大的角色）
    
    Returns:
        dict: 最佳替换的详细信息，或空 dict（如果无合适替换）
    """
    result = evaluate_replacement(new_model, pool)
    
    if not result["replacements"]:
        return {}
    
    # 按 delta 降序排序
    sorted_replacements = sorted(
        result["replacements"],
        key=lambda x: x["delta"],
        reverse=True
    )
    
    # 只返回正 delta 的（实际提升的）
    positive_deltas = [r for r in sorted_replacements if r["delta"] > 0]
    
    if positive_deltas:
        return positive_deltas[0]  # 返回差值最大的
    else:
        # 没有正差值，返回最佳但 delta 为负的（降级替换）
        return sorted_replacements[0]


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        new_model = sys.argv[1]
        result = evaluate_replacement(new_model)
        
        print(f"Model: {new_model}")
        print(f"Can Replace: {result['can_replace']}")
        print(f"Auto Trigger: {result['auto_trigger']}")
        print()
        print("Role Comparison:")
        print("-" * 80)
        print(f"{'Role':<12} {'Old Model':<30} {'Old':<8} {'New':<8} {'Delta':<10} {'Trigger'}")
        print("-" * 80)
        for r in result["replacements"]:
            trigger_mark = "✓" if r["threshold_met"] else ""
            delta_str = f"+{r['delta']}" if r['delta'] >= 0 else str(r['delta'])
            print(f"{r['role']:<12} {r['old_model']:<30} {r['old_score']:<8.1f} {r['new_score']:<8.1f} {delta_str:<10} {trigger_mark}")
    else:
        print("Usage: python evaluator.py <new_model>")
        print("Example: python evaluator.py opencode-zen/gpt-5")