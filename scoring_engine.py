#!/usr/bin/env python3
"""
Model Matrix Scoring Engine
计算模型在4个角色上的评分
"""
import json
import os
from typing import Optional

# 角色权重（6维度）
ROLE_WEIGHTS = {
    "Architect": {"reasoning": 4.0, "context": 2.0, "toolcall": 1.5, "vision": 0.0, "cheap": 0.5, "fast": 0.5},
    "Builder": {"reasoning": 2.5, "context": 3.0, "toolcall": 3.0, "vision": 0.0, "cheap": 1.0, "fast": 0.5},
    "Crafter": {"reasoning": 1.5, "context": 1.0, "toolcall": 2.0, "vision": 3.0, "cheap": 1.0, "fast": 1.0},
    "Scout": {"reasoning": 0.5, "context": 1.0, "toolcall": 2.0, "vision": 0.0, "cheap": 3.0, "fast": 4.0},
}

POOL_PATH = os.path.join(os.path.dirname(__file__), "model_pool.json")


def load_pool() -> dict:
    """加载模型池配置"""
    with open(POOL_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def score_model_for_role(model_name: str, role: str, pool: dict = None) -> float:
    """
    计算模型在特定角色上的得分
    
    Args:
        model_name: 模型名称（如 "atlascloud/owen"）
        role: 角色（Architect/Builder/Crafter/Scout）
        pool: 可选，预加载的池配置
    
    Returns:
        float: 该角色的评分（满分100）
    """
    if pool is None:
        pool = load_pool()
    
    candidates = pool.get("candidates", {})
    model_data = candidates.get(model_name)
    
    if not model_data:
        return 0.0
    
    weights = model_data.get("weights", {})
    role_weights = ROLE_WEIGHTS.get(role, {})
    
    # 加权求和
    score = 0.0
    for dim, role_weight in role_weights.items():
        model_weight = weights.get(dim, 0)
        score += model_weight * role_weight
    
    # 归一化到满分100（原始权重总和 = 10.5）
    max_possible = sum(ROLE_WEIGHTS[role].values()) * 5.0  # 5.0是单维度满分
    score = (score / max_possible) * 100
    
    return round(score, 1)


def score_all_roles(model_name: str, pool: dict = None) -> dict:
    """
    计算模型在所有4个角色上的得分
    
    Args:
        model_name: 模型名称
        pool: 可选，预加载的池配置
    
    Returns:
        dict: {"Architect": float, "Builder": float, "Crafter": float, "Scout": float}
    """
    if pool is None:
        pool = load_pool()
    
    return {
        role: score_model_for_role(model_name, role, pool)
        for role in ROLE_WEIGHTS.keys()
    }


def list_candidates(pool: dict = None) -> list:
    """列出所有候选模型"""
    if pool is None:
        pool = load_pool()
    return list(pool.get("candidates", {}).keys())


def get_current_occupants(pool: dict = None) -> dict:
    """获取当前4个角色的 occupant"""
    if pool is None:
        pool = load_pool()
    return pool.get("occupants", {})


def get_fallback_chain(role: str, pool: dict = None) -> list:
    """获取角色的 fallback chain"""
    if pool is None:
        pool = load_pool()
    return pool.get("fallback_chains", {}).get(role, [])


if __name__ == "__main__":
    import sys
    
    if len(sys.argv) > 1:
        model = sys.argv[1]
        scores = score_all_roles(model)
        print(f"Model: {model}")
        for role, score in scores.items():
            print(f"  {role}: {score}")
    else:
        # 列出所有候选模型及其评分
        pool = load_pool()
        print("Current Matrix:")
        print("-" * 60)
        for role, model in pool.get("occupants", {}).items():
            score = score_model_for_role(model, role, pool)
            print(f"  {role}: {model} ({score})")
        print()
        print("All Candidates:")
        for model in list_candidates(pool):
            scores = score_all_roles(model, pool)
            print(f"  {model}:")
            for role, score in scores.items():
                print(f"    {role}: {score}")