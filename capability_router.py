#!/usr/bin/env python3
"""
Capability-Aware Router — 能力感知路由引擎

Inspired by OrcaRouter-Lite's auto-routing logic.
Adapted for Hermes Model Matrix's 4-role architecture.

Core flow:
  1. required_capabilities(task_features) → set of {"tools", "vision", "json_mode"}
  2. Filter role's fallback chain by capability requirements
  3. Rank by strategy (cheapest / balanced / quality / fastest)
  4. Version dedup: collapse model variants with same base
  5. Return ordered candidate list for fallback cascade

Usage:
    from capability_router import CapabilityRouter
    router = CapabilityRouter(pool)
    candidates = router.route(role="Builder", task_features={"tools": True}, strategy="balanced")
"""

import json
import os
import re
import time
from difflib import SequenceMatcher
from typing import Optional

POOL_PATH = os.path.join(os.path.dirname(__file__), "model_pool.json")

# ── Version suffix detection (same logic as OrcaRouter-Lite) ──
_VERSION_SUFFIX_RE = re.compile(
    r"^("
    r"\d{4}-\d{2}-\d{2}"     # YYYY-MM-DD
    r"|\d{6,}"                   # YYYYMMDD or compact dates
    r"|\d{3,4}"                  # 001, 002, 1234 (revision codes)
    r"|v\d[\d.]*"                # v1, v1.5, v2.0.1
    r")$"
)


def canonical_model_base(model_id: str) -> str:
    """Strip version suffix to get canonical base id.

    "gemini-2.0-flash-lite-001" -> "gemini-2.0-flash-lite"
    "gpt-5-nano-2025-08-07"     -> "gpt-5-nano"
    "claude-opus-4-7"           -> "claude-opus-4-7" (single digits NOT stripped)
    """
    parts = model_id.split("-")
    for cut in range(min(len(parts) - 1, 3), 0, -1):
        suffix = "-".join(parts[-cut:])
        if _VERSION_SUFFIX_RE.match(suffix):
            base = "-".join(parts[:-cut])
            if base:
                return base
    return model_id


# ── Blended cost (OrcaRouter-Lite heuristic: output dominates chat) ──
_INPUT_WEIGHT = 0.3
_OUTPUT_WEIGHT = 0.7


def blended_cost(model_data: dict) -> float:
    """Compute blended cost from price_per_1k (proxy for per-token cost)."""
    price = model_data.get("price_per_1k", 0.0)
    # For models with pricing, use it directly; for free models (owl), cost = 0
    return price


# ── Task feature detection ──

def required_capabilities(task_features: dict) -> set:
    """Determine what capabilities the task needs.

    task_features dict:
      - "tools": bool — needs function calling / tool use
      - "vision": bool — needs image understanding
      - "json_mode": bool — needs structured JSON output
      - "complexity": str — "low" / "medium" / "high" (for balanced strategy)
    """
    needs = set()
    if task_features.get("tools"):
        needs.add("tools")
    if task_features.get("vision"):
        needs.add("vision")
    if task_features.get("json_mode"):
        needs.add("json_mode")
    return needs


def detect_task_features(task_description: str, explicit_features: dict = None) -> dict:
    """Auto-detect task features from description + explicit overrides.

    Returns dict with: tools, vision, json_mode, complexity
    """
    features = {
        "tools": False,
        "vision": False,
        "json_mode": False,
        "complexity": "medium",
    }

    if explicit_features:
        features.update(explicit_features)

    task_lower = task_description.lower()

    # Vision detection — only flag when the task is actually about visual/UI work
    # Uses word-boundary matching to avoid false positives like "builder" matching "ui"
    vision_keywords_strict = ["image", "图片", "视觉", "vision", "screenshot", "截图",
                              "photo", "照片", "draw", "画", "visual"]
    vision_keywords_ui = ["ui design", "ui界面", "layout", "样式", "css", "前端", "frontend",
                          "页面", "page", "组件", "component", "登录", "注册",
                          "表单", "form", "按钮", "button", "dashboard", "admin",
                          "界面", "web page", "web app", "react", "vue"]

    def _contains_word(text, keyword):
        """Check if keyword appears as a distinct word/phrase in text.
        For CJK characters: simple substring match (word boundaries don't apply).
        For ASCII keywords <= 2 chars: require word boundary to avoid false positives.
        """
        if keyword not in text:
            return False
        # CJK characters: just use substring match
        if any('\u4e00' <= c <= '\u9fff' for c in keyword):
            return True
        # Short ASCII keywords: require word boundary
        if len(keyword) <= 2:
            import re
            return bool(re.search(r'\b' + re.escape(keyword) + r'\b', text))
        return True

    has_vision_strict = any(_contains_word(task_lower, kw) for kw in vision_keywords_strict)
    has_vision_ui = any(_contains_word(task_lower, kw) for kw in vision_keywords_ui)
    has_sheji = "设计" in task_lower or "design" in task_lower

    if has_vision_strict or has_vision_ui or (has_sheji and has_vision_ui):
        features["vision"] = True

    # Tools detection
    tools_keywords = ["api", "database", "数据库", "deploy", "部署", "install",
                      "install", "configure", "配置", "function", "tool",
                      "script", "脚本", "automate", "自动化", "refactor",
                      "重构", "test", "测试", "git", "docker"]
    if any(kw in task_lower for kw in tools_keywords):
        features["tools"] = True

    # JSON mode detection
    json_keywords = ["json", "schema", "structured", "format", "parse",
                     "config", "yaml", "xml", "csv", "export"]
    if any(kw in task_lower for kw in json_keywords):
        features["json_mode"] = True

    # Complexity detection
    high_complexity = ["architecture", "架构", "design", "设计", "complex",
                       "复杂", "system", "系统", "microservice", "微服务",
                       "distributed", "分布式", "scale", "性能优化"]
    low_complexity = ["search", "搜索", "find", "查找", "check", "检查",
                      "verify", "验证", "quick", "快速", "simple", "简单",
                      "list", "列表", "count", "统计", "query", "查询", "q", "问",
                      "看", "查", "询", "看.*股", "查.*市", "查.*盘"]

    if any(kw in task_lower for kw in high_complexity):
        features["complexity"] = "high"
    elif any(kw in task_lower for kw in low_complexity):
        features["complexity"] = "low"

    return features


# ── Cooldown tracker ──

class CooldownTracker:
    """Track model failures and cooldown periods.

    Inspired by OrcaRouter-Lite's cooldown cascade:
    - On failure, model is cooled down for N seconds
    - Cooled-down models are skipped in routing
    - auto mode: num_retries=0 (immediate cascade)
    """

    def __init__(self, cooldown_seconds: float = 60.0):
        self.cooldown_seconds = cooldown_seconds
        self._failures: dict[str, float] = {}  # model_id → failure_timestamp

    def record_failure(self, model_id: str):
        """Record a model failure (enters cooldown)."""
        self._failures[model_id] = time.time()

    def is_cooled_down(self, model_id: str) -> bool:
        """Check if model is still in cooldown period."""
        if model_id not in self._failures:
            return False
        elapsed = time.time() - self._failures[model_id]
        return elapsed < self.cooldown_seconds

    def get_cooldown_remaining(self, model_id: str) -> float:
        """Get remaining cooldown seconds. 0 if not in cooldown."""
        if model_id not in self._failures:
            return 0.0
        elapsed = time.time() - self._failures[model_id]
        remaining = self.cooldown_seconds - elapsed
        return max(0.0, remaining)

    def filter_available(self, model_ids: list) -> list:
        """Filter out models in cooldown. Returns available models."""
        return [m for m in model_ids if not self.is_cooled_down(m)]


# ── Main Router ──

class CapabilityRouter:
    """Capability-aware model router for the 4-role matrix.

    Combines:
    - Capability filtering (tools/vision/json_mode)
    - Strategy-based ranking (cheapest/balanced/quality/fastest)
    - Version dedup (collapse model variants)
    - Cooldown cascade (skip failed models)
    """

    def __init__(self, pool: dict = None, cooldown_seconds: float = 60.0):
        if pool is None:
            with open(POOL_PATH, "r") as f:
                pool = json.load(f)
        self.pool = pool
        self.cooldown = CooldownTracker(cooldown_seconds)

    def _get_role_chain(self, role: str) -> list:
        """Get fallback chain for a role."""
        return self.pool.get("fallback_chains", {}).get(role, [])

    def _get_model_data(self, model_id: str) -> dict:
        """Get model data from candidates."""
        return self.pool.get("candidates", {}).get(model_id, {})

    def _meets_capabilities(self, model_id: str, needs: set) -> bool:
        """Check if model meets all capability requirements."""
        if not needs:
            return True
        caps = self._get_model_data(model_id).get("capabilities", {})
        for need in needs:
            if need == "tools" and not caps.get("supports_tools", False):
                return False
            if need == "vision" and not caps.get("supports_vision", False):
                return False
            if need == "json_mode" and not caps.get("supports_json_mode", False):
                return False
        return True

    def _dedup_versions(self, model_ids: list) -> list:
        """Remove model variants with same canonical base.

        When primary is "mimo-v2.5-pro", we don't want "mimo-v2.5"
        as fallback (same base, lower spec).
        Keep the highest-scoring variant for each base.
        """
        seen_bases = {}
        for mid in model_ids:
            base = canonical_model_base(mid)
            if base not in seen_bases:
                seen_bases[base] = mid
            # Keep first occurrence (already sorted by ranker)

        # Preserve order, only keep first per base
        result = []
        seen = set()
        for mid in model_ids:
            base = canonical_model_base(mid)
            if base not in seen:
                seen.add(base)
                result.append(mid)
        return result

    def _rank_by_strategy(self, model_ids: list, strategy: str,
                          role: str, quality_scores: Optional[dict] = None) -> list:
        """Rank models by the given strategy.

        Strategies:
          - cheapest: lowest blended cost
          - balanced: 50/50 quality + inverted cost (requires quality_scores)
          - quality: highest quality score
          - fastest: fastest model (using 'fast' weight as proxy)
        """
        if not model_ids:
            return []

        scored = []
        for mid in model_ids:
            data = self._get_model_data(mid)
            cost = blended_cost(data)

            if strategy == "cheapest":
                # Lower cost = better → sort ascending
                score = cost

            elif strategy == "balanced":
                # 50% quality + 50% inverted cost
                if quality_scores and mid in quality_scores:
                    q_score = quality_scores[mid]
                else:
                    # Fall back to role score as quality proxy
                    q_score = self._role_score(mid, role)

                # Normalize cost: invert so lower cost = higher score
                # Use 1 / (1 + cost) to get 0-1 range
                cost_score = 1.0 / (1.0 + cost * 100)  # scale cost

                # Normalize quality to 0-1
                q_norm = q_score / 100.0

                score = 0.5 * q_norm + 0.5 * cost_score

            elif strategy == "quality":
                if quality_scores and mid in quality_scores:
                    score = quality_scores[mid]
                else:
                    score = self._role_score(mid, role)

            elif strategy == "fastest":
                # Use 'fast' weight as speed proxy (higher = faster)
                weights = data.get("weights", {})
                score = weights.get("fast", 0)

            else:
                # Default: role score
                score = self._role_score(mid, role)

            scored.append((mid, score))

        if strategy == "cheapest":
            scored.sort(key=lambda x: x[1])  # ascending cost
        else:
            scored.sort(key=lambda x: -x[1])  # descending score

        return [mid for mid, _ in scored]

    def _role_score(self, model_id: str, role: str) -> float:
        """Get model's score for a role (from scoring engine weights)."""
        data = self._get_model_data(model_id)
        weights = data.get("weights", {})

        role_weights = {
            "Architect": {"reasoning": 4.0, "context": 2.0, "toolcall": 1.5,
                          "vision": 0.0, "cheap": 0.5, "fast": 0.5},
            "Builder": {"reasoning": 2.5, "context": 3.0, "toolcall": 3.0,
                        "vision": 0.0, "cheap": 1.0, "fast": 0.5},
            "Crafter": {"reasoning": 1.5, "context": 1.0, "toolcall": 2.0,
                        "vision": 3.0, "cheap": 1.0, "fast": 1.0},
            "Scout": {"reasoning": 0.5, "context": 1.0, "toolcall": 2.0,
                      "vision": 0.0, "cheap": 3.0, "fast": 4.0},
        }

        rw = role_weights.get(role, {})
        score = 0.0
        for dim, role_weight in rw.items():
            model_weight = weights.get(dim, 0)
            score += model_weight * role_weight

        # Normalize to 0-100
        max_possible = sum(rw.values()) * 5.0
        if max_possible > 0:
            score = (score / max_possible) * 100

        return round(score, 1)

    def route(self, role: str, task_features: Optional[dict] = None,
              task_description: str = "", strategy: str = "balanced",
              quality_scores: Optional[dict] = None, top_n: int = 5,
              exclude_models: Optional[list] = None) -> dict:
        """Main routing method.

        Args:
            role: Target role (Architect/Builder/Crafter/Scout)
            task_features: Explicit feature dict (tools/vision/json_mode/complexity)
            task_description: Task text (used for auto-detection if task_features not given)
            strategy: Routing strategy (cheapest/balanced/quality/fastest)
            quality_scores: Optional {model_id: score} for quality/balanced strategies
            top_n: Max candidates to return
            exclude_models: Models to exclude (e.g., in cooldown)

        Returns:
            {
                "role": str,
                "strategy": str,
                "needs": set,
                "candidates": [model_id, ...],  # ordered best-first
                "chain": [model_id, ...],  # full fallback chain (from pool)
                "filtered_out": {model_id: reason, ...},
                "cooldown_active": [model_id, ...],
            }
        """
        # 1. Determine capability needs
        if task_features is None:
            task_features = {}
        if task_description and not any(task_features.get(k) for k in ["tools", "vision", "json_mode"]):
            detected = detect_task_features(task_description, task_features)
            # Merge: explicit features override detected
            for k, v in detected.items():
                if k not in task_features:
                    task_features[k] = v

        needs = required_capabilities(task_features)

        # 2. Get role's fallback chain
        chain = self._get_role_chain(role)
        if not chain:
            return {
                "role": role, "strategy": strategy, "needs": needs,
                "candidates": [], "chain": [],
                "filtered_out": {}, "cooldown_active": [],
            }

        # 3. Filter by capabilities
        filtered_out = {}
        capable = []
        for mid in chain:
            if self._meets_capabilities(mid, needs):
                capable.append(mid)
            else:
                caps = self._get_model_data(mid).get("capabilities", {})
                missing = []
                if "tools" in needs and not caps.get("supports_tools"):
                    missing.append("tools")
                if "vision" in needs and not caps.get("supports_vision"):
                    missing.append("vision")
                if "json_mode" in needs and not caps.get("supports_json_mode"):
                    missing.append("json_mode")
                filtered_out[mid] = f"missing: {', '.join(missing)}"

        # 4. Filter by cooldown
        cooldown_active = []
        if exclude_models:
            capable = [m for m in capable if m not in exclude_models]
        available = self.cooldown.filter_available(capable)
        cooldown_active = [m for m in capable if m not in available]

        # 5. Rank by strategy
        ranked = self._rank_by_strategy(available, strategy, role, quality_scores)

        # 6. Version dedup
        deduped = self._dedup_versions(ranked)

        # 7. Top-N
        candidates = deduped[:top_n]

        return {
            "role": role,
            "strategy": strategy,
            "needs": needs,
            "candidates": candidates,
            "chain": chain,
            "filtered_out": filtered_out,
            "cooldown_active": cooldown_active,
        }

    def route_for_task(self, task_description: str, role: Optional[str] = None,
                       strategy: str = "balanced", **kwargs) -> dict:
        """Convenience: auto-detect role + route.

        If role is None, uses keyword-based routing to pick role first.
        """
        pool = self.pool

        if role is None:
            # Use keyword-based role detection from pool
            role = self._detect_role(task_description, pool)

        return self.route(role=role, task_description=task_description,
                          strategy=strategy, **kwargs)

    def _detect_role(self, task: str, pool: dict) -> str:
        """Detect role from task description using pool keywords."""
        keywords = pool.get("routing", {}).get("keywords", {})
        tier_weights = pool.get("routing", {}).get("tier_weights",
                                                  {"strong": 10, "medium": 5, "weak": 2})
        default_role = pool.get("routing", {}).get("default_role", "Architect")

        task_lower = task.lower()
        scores = {}
        for role in ["Architect", "Builder", "Crafter", "Scout"]:
            role_keywords = keywords.get(role, {})
            score = 0
            for tier, weight in tier_weights.items():
                for kw in role_keywords.get(tier, []):
                    if kw.lower() in task_lower:
                        score += weight
            scores[role] = score

        if not any(scores.values()):
            return default_role
        return max(scores, key=lambda r: scores[r])


# ── CLI ──

if __name__ == "__main__":
    import sys

    router = CapabilityRouter()

    if len(sys.argv) < 2:
        print("Usage: python capability_router.py <task> [--role <Role>] [--strategy <strategy>]")
        print("Example: python capability_router.py '设计一个微服务架构' --role Architect --strategy balanced")
        sys.exit(1)

    task = sys.argv[1]
    role = None
    strategy = "balanced"

    i = 2
    while i < len(sys.argv):
        if sys.argv[i] == "--role" and i + 1 < len(sys.argv):
            role = sys.argv[i + 1]
            i += 2
        elif sys.argv[i] == "--strategy" and i + 1 < len(sys.argv):
            strategy = sys.argv[i + 1]
            i += 2
        else:
            i += 1

    result = router.route_for_task(task, role=role, strategy=strategy)

    print(f"Role: {result['role']}")
    print(f"Strategy: {result['strategy']}")
    print(f"Needs: {result['needs']}")
    print(f"Candidates: {result['candidates']}")
    if result['filtered_out']:
        print(f"Filtered out:")
        for mid, reason in result['filtered_out'].items():
            print(f"  {mid}: {reason}")
    if result['cooldown_active']:
        print(f"Cooldown: {result['cooldown_active']}")
