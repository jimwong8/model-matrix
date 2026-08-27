#!/usr/bin/env python3
"""
CacheOptimizer — 模型矩阵缓存命中率优化引擎

综合业界最佳实践：
  - vLLM SAAR: session-aware routing, hard locks, switch economics
  - Claude Code: 3-layer compaction, cache_edits, prefix preservation
  - DeepSeek-Reasonix: separate sessions for planner/executor
  - OpenRouter: provider sticky routing via session_id
  - llm-d: precise prefix-cache aware scheduling
  - Sierra AI: congestion-aware provider selection (AIMD)

核心策略：
  1. Session 级模型粘性：同一 session 内不切换模型（保护 prefix cache）
  2. 切换冷却：模型切换后 N 分钟内不再次切换（防止 cache thrashing）
  3. Tool-loop 锁定：tool call 执行期间不切换模型（SAAR hard lock）
  4. 能力感知路由增强：在粘性约束下选最优模型
  5. 缓存统计：追踪 cache hit/miss，指导优化

Usage:
    from cache_optimizer import CacheOptimizer
    opt = CacheOptimizer(pool)
    model = opt.select_model(role="Builder", task="...", session_id="xxx")
"""
import json
import os
import re
import sys
import time
import hashlib
import threading
from typing import Optional

POOL_PATH = os.path.join(os.path.dirname(__file__), "model_pool.json")
STATE_PATH = os.path.join(os.path.dirname(__file__), "cache_state.json")

# ── 配置常量 ──

# 模型切换冷却时间（秒）— 借鉴 SAAR 的 switch economics
# 短 session 可以更激进地切换，长 session 应该更保守
COOLDOWN_SHORT = 60      # session < 5 turns
COOLDOWN_MEDIUM = 300    # session 5-20 turns
COOLDOWN_LONG = 900      # session > 20 turns

# 空闲超时（秒）— 借鉴 SAAR 的 idle boundary
# 超过此时间没有请求，允许重新选择模型
IDLE_TIMEOUT = 300

# ── Session 级模型粘性追踪 ──

class SessionModelTracker:
    """追踪每个 session 的模型选择历史，实现粘性路由。

    借鉴 vLLM SAAR 的 Router Memory 概念：
    - 记录每个 session 的物理模型、切换次数、最后活跃时间
    - 在 tool-loop 期间锁定模型（hard lock）
    - 空闲超时后允许重新选择
    """

    def __init__(self, state_path: str = STATE_PATH):
        self.state_path = state_path
        self._lock = threading.RLock()  # Reentrant to prevent deadlocks
        self._sessions: dict = {}
        self._dirty = False
        self._save_timer = None
        self._load()

    def _load(self):
        """从磁盘加载状态。"""
        try:
            if os.path.exists(self.state_path):
                with open(self.state_path, "r") as f:
                    data = json.load(f)
                    for sid, sdata in data.items():
                        self._sessions[sid] = SessionState.from_dict(sdata)
        except Exception:
            pass

    def _save(self):
        """持久化状态到磁盘（同步，简单可靠）。"""
        try:
            data = {sid: s.to_dict() for sid, s in self._sessions.items()}
            tmp = self.state_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, self.state_path)
        except Exception:
            pass

    def get_state(self, session_id: str) -> "SessionState":
        """获取或创建 session 状态。

        NOTE: Does NOT acquire the lock — callers must hold self._lock.
        Using a reentrant lock would work too, but avoiding the nested
        lock is simpler and faster.
        """
        if session_id not in self._sessions:
            self._sessions[session_id] = SessionState(session_id)
        return self._sessions[session_id]

    def record_model_choice(self, session_id: str, model_id: str, task: str = ""):
        """记录模型选择。"""
        with self._lock:
            state = self.get_state(session_id)
            old_model = state.current_model
            state.current_model = model_id
            state.last_choice_time = time.time()
            state.turn_count += 1
            state.task_history.append(task[:80])
            if old_model and old_model != model_id:
                state.switch_count += 1
                state.switch_history.append({
                    "from": old_model,
                    "to": model_id,
                    "time": time.time(),
                    "turn": state.turn_count,
                })
            self._save()

    def record_tool_call(self, session_id: str, tool_name: str):
        """记录 tool call — 进入 tool-loop 锁定状态。"""
        with self._lock:
            state = self.get_state(session_id)
            state.in_tool_loop = True
            state.last_tool_call = tool_name
            state.tool_call_count += 1
            self._save()

    def record_tool_result(self, session_id: str):
        """记录 tool result — 退出 tool-loop 锁定状态。"""
        with self._lock:
            state = self.get_state(session_id)
            state.in_tool_loop = False
            self._save()

    def is_in_cooldown(self, session_id: str) -> tuple:
        """检查 session 是否在模型切换冷却中。

        Returns:
            (in_cooldown: bool, remaining: float, reason: str)
        """
        with self._lock:
            state = self.get_state(session_id)
            if not state.last_choice_time or not state.current_model:
                return False, 0, "no previous choice"

            elapsed = time.time() - state.last_choice_time
            # 根据 session 长度选择冷却时间
            if state.turn_count < 5:
                cooldown = COOLDOWN_SHORT
            elif state.turn_count < 20:
                cooldown = COOLDOWN_MEDIUM
            else:
                cooldown = COOLDOWN_LONG

            if elapsed < cooldown:
                remaining = cooldown - elapsed
                return True, remaining, f"cooldown ({state.turn_count} turns)"
            return False, 0, "cooldown expired"

    def is_idle(self, session_id: str) -> bool:
        """检查 session 是否空闲超时。"""
        with self._lock:
            state = self.get_state(session_id)
            if not state.last_choice_time:
                return False
            elapsed = time.time() - state.last_choice_time
            return elapsed > IDLE_TIMEOUT

    def should_allow_switch(self, session_id: str, new_model: str) -> tuple:
        """综合判断是否允许模型切换。

        借鉴 SAAR 的 5 大机制：
        1. Tool-loop hard lock → 不允许
        2. Idle boundary → 允许
        3. Cooldown → 不允许（除非 idle）
        4. Same model → 允许（无切换成本）
        5. Switch economics → 长 session 更严格

        Returns:
            (allowed: bool, reason: str)
        """
        with self._lock:
            state = self.get_state(session_id)

            # 1. Tool-loop hard lock（SAAR 最高优先级）
            if state.in_tool_loop:
                return False, f"tool-loop lock ({state.last_tool_call})"

            # 2. 相同模型 → 无切换成本
            if state.current_model == new_model:
                return True, "same model"

            # 3. 空闲超时 → 允许重新选择
            if self.is_idle(session_id):
                return True, "idle reset"

            # 4. 冷却检查
            in_cooldown, remaining, reason = self.is_in_cooldown(session_id)
            if in_cooldown:
                return False, f"{reason}, {remaining:.0f}s remaining"

            return True, "cooldown expired"

    def get_stats(self, session_id: str = None) -> dict:
        """获取缓存统计。"""
        with self._lock:
            if session_id:
                state = self.get_state(session_id)
                return state.to_dict()
            return {
                "total_sessions": len(self._sessions),
                "sessions": {sid: s.to_dict() for sid, s in self._sessions.items()},
            }


class SessionState:
    """单个 session 的状态。"""

    def __init__(self, session_id: str = ""):
        self.session_id = session_id
        self.current_model: Optional[str] = None
        self.last_choice_time: float = 0.0
        self.turn_count: int = 0
        self.switch_count: int = 0
        self.tool_call_count: int = 0
        self.in_tool_loop: bool = False
        self.last_tool_call: str = ""
        self.task_history: list = []
        self.switch_history: list = []

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "current_model": self.current_model,
            "last_choice_time": self.last_choice_time,
            "turn_count": self.turn_count,
            "switch_count": self.switch_count,
            "tool_call_count": self.tool_call_count,
            "in_tool_loop": self.in_tool_loop,
            "last_tool_call": self.last_tool_call,
            "task_history": self.task_history[-10:],
            "switch_history": self.switch_history[-10:],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SessionState":
        s = cls(data.get("session_id", ""))
        s.current_model = data.get("current_model")
        s.last_choice_time = data.get("last_choice_time", 0)
        s.turn_count = data.get("turn_count", 0)
        s.switch_count = data.get("switch_count", 0)
        s.tool_call_count = data.get("tool_call_count", 0)
        s.in_tool_loop = data.get("in_tool_loop", False)
        s.last_tool_call = data.get("last_tool_call", "")
        s.task_history = data.get("task_history", [])
        s.switch_history = data.get("switch_history", [])
        return s


# ── 全局 tracker 实例 ──
_tracker = None


def get_tracker() -> SessionModelTracker:
    """获取全局 tracker 实例（懒加载）。"""
    global _tracker
    if _tracker is None:
        _tracker = SessionModelTracker()
    return _tracker


# ── 缓存统计 ──

class CacheStats:
    """追踪 cache hit/miss 统计。

    借鉴 Reasonix 的 "cache hit rate is the key observability signal"。
    """

    STATS_PATH = os.path.join(os.path.dirname(__file__), "cache_stats.json")

    def __init__(self):
        self._lock = threading.Lock()
        self._stats = self._load()
        self._dirty = False
        self._save_timer = None

    def _load(self):
        try:
            if os.path.exists(self.STATS_PATH):
                with open(self.STATS_PATH, "r") as f:
                    return json.load(f)
        except Exception:
            pass
        return {
            "total_requests": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "model_switches": 0,
            "tool_loop_locks": 0,
            "cooldown_blocks": 0,
            "idle_resets": 0,
            "per_model": {},
            "per_role": {},
        }

    def _save(self):
        """持久化统计到磁盘（同步）。"""
        try:
            tmp = self.STATS_PATH + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self._stats, f, indent=2)
            os.replace(tmp, self.STATS_PATH)
        except Exception:
            pass

    def record_request(self, model: str, role: str, cache_hit: bool = None,
                       model_switch: bool = False, tool_loop_lock: bool = False,
                       cooldown_block: bool = False, idle_reset: bool = False):
        """记录一次请求的缓存指标。"""
        with self._lock:
            self._stats["total_requests"] += 1
            if cache_hit is True:
                self._stats["cache_hits"] += 1
            elif cache_hit is False:
                self._stats["cache_misses"] += 1
            if model_switch:
                self._stats["model_switches"] += 1
            if tool_loop_lock:
                self._stats["tool_loop_locks"] += 1
            if cooldown_block:
                self._stats["cooldown_blocks"] += 1
            if idle_reset:
                self._stats["idle_resets"] += 1

            # Per-model stats
            if model not in self._stats["per_model"]:
                self._stats["per_model"][model] = {"requests": 0, "cache_hits": 0, "cache_misses": 0}
            self._stats["per_model"][model]["requests"] += 1
            if cache_hit is True:
                self._stats["per_model"][model]["cache_hits"] += 1
            elif cache_hit is False:
                self._stats["per_model"][model]["cache_misses"] += 1

            # Per-role stats
            if role not in self._stats["per_role"]:
                self._stats["per_role"][role] = {"requests": 0, "switches": 0}
            self._stats["per_role"][role]["requests"] += 1
            if model_switch:
                self._stats["per_role"][role]["switches"] += 1

            self._save()

    def get_summary(self) -> dict:
        """获取缓存统计摘要。"""
        with self._lock:
            total = self._stats["total_requests"]
            hits = self._stats["cache_hits"]
            misses = self._stats["cache_misses"]
            hit_rate = (hits / (hits + misses) * 100) if (hits + misses) > 0 else None
            return {
                "total_requests": total,
                "cache_hits": hits,
                "cache_misses": misses,
                "cache_hit_rate": f"{hit_rate:.1f}%" if hit_rate is not None else "N/A",
                "model_switches": self._stats["model_switches"],
                "tool_loop_locks": self._stats["tool_loop_locks"],
                "cooldown_blocks": self._stats["cooldown_blocks"],
                "idle_resets": self._stats["idle_resets"],
                "per_model": self._stats["per_model"],
                "per_role": self._stats["per_role"],
            }


# ── 全局 stats 实例 ──
_stats = None


def get_stats() -> CacheStats:
    """获取全局 stats 实例。"""
    global _stats
    if _stats is None:
        _stats = CacheStats()
    return _stats


# ── 综合选择器 ──

def select_model_with_cache_awareness(
    role: str,
    task: str,
    pool: dict,
    session_id: str = None,
    strategy: str = "balanced",
    task_features: dict = None,
) -> dict:
    """综合缓存感知的模型选择。

    结合：
    1. 能力感知路由（capability_router）
    2. Session 级模型粘性（SAAR）
    3. 切换冷却（cooldown）
    4. Tool-loop 锁定（hard lock）
    5. 缓存统计

    Args:
        role: 目标角色
        task: 任务描述
        pool: 模型池
        session_id: 会话 ID（用于粘性路由）
        strategy: 路由策略
        task_features: 显式能力需求

    Returns:
        {
            "model": str,           # 选中的模型
            "role": str,            # 角色
            "strategy": str,        # 策略
            "needs": set,           # 能力需求
            "candidates": list,     # 候选列表
            "cache_decision": dict, # 缓存决策信息
            "stats": dict,          # 缓存统计
        }
    """
    sys.path.insert(0, os.path.dirname(__file__))
    from capability_router import CapabilityRouter

    # 1. 能力感知路由
    router = CapabilityRouter(pool)
    route_result = router.route(
        role=role,
        task_description=task,
        strategy=strategy,
        task_features=task_features,
    )

    candidates = route_result["candidates"]
    needs = route_result["needs"]

    if not candidates:
        return {
            "model": None,
            "role": role,
            "strategy": strategy,
            "needs": needs,
            "candidates": [],
            "cache_decision": {"allowed": False, "reason": "no capable model"},
            "stats": get_stats().get_summary(),
        }

    best_model = candidates[0]

    # 2. Session 级粘性检查
    cache_decision = {
        "session_id": session_id,
        "requested_model": best_model,
        "allowed": True,
        "reason": "fresh selection",
    }

    if session_id:
        tracker = get_tracker()
        allowed, reason = tracker.should_allow_switch(session_id, best_model)

        if not allowed:
            # 不允许切换 → 用当前 session 的模型（如果它在候选列表中）
            state = tracker.get_state(session_id)
            current = state.current_model

            if current and current in candidates:
                best_model = current
                cache_decision = {
                    "session_id": session_id,
                    "requested_model": candidates[0],
                    "actual_model": current,
                    "allowed": False,
                    "reason": reason,
                    "sticky": True,
                }
                get_stats().record_request(
                    model=current, role=role,
                    model_switch=False, cooldown_block=True
                )
            else:
                # 当前模型不在候选列表中（可能能力不满足）→ 强制切换
                cache_decision = {
                    "session_id": session_id,
                    "requested_model": best_model,
                    "actual_model": best_model,
                    "allowed": True,
                    "reason": f"forced: current model {current} not in capable list",
                    "sticky": False,
                }
                tracker.record_model_choice(session_id, best_model, task)
                get_stats().record_request(
                    model=best_model, role=role,
                    model_switch=True, cooldown_block=False
                )
        else:
            # 允许切换
            state = tracker.get_state(session_id)
            old_model = state.current_model
            is_switch = old_model and old_model != best_model

            tracker.record_model_choice(session_id, best_model, task)
            cache_decision = {
                "session_id": session_id,
                "requested_model": best_model,
                "actual_model": best_model,
                "allowed": True,
                "reason": reason,
                "switched": is_switch,
                "from_model": old_model if is_switch else None,
            }
            get_stats().record_request(
                model=best_model, role=role,
                model_switch=is_switch
            )
    else:
        get_stats().record_request(model=best_model, role=role)

    return {
        "model": best_model,
        "role": role,
        "strategy": strategy,
        "needs": needs,
        "candidates": candidates,
        "cache_decision": cache_decision,
        "stats": get_stats().get_summary(),
    }


# ── CLI ──

if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python cache_optimizer.py <command> [args]")
        print("Commands:")
        print("  select <task> [--role <Role>] [--strategy <strategy>] [--session <id>]")
        print("  stats [--session <id>]")
        print("  cooldown <session_id>")
        print("  reset <session_id>")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "select":
        task = sys.argv[2] if len(sys.argv) > 2 else ""
        role = None
        strategy = "balanced"
        session_id = None

        i = 3
        while i < len(sys.argv):
            if sys.argv[i] == "--role" and i + 1 < len(sys.argv):
                role = sys.argv[i + 1]
                i += 2
            elif sys.argv[i] == "--strategy" and i + 1 < len(sys.argv):
                strategy = sys.argv[i + 1]
                i += 2
            elif sys.argv[i] == "--session" and i + 1 < len(sys.argv):
                session_id = sys.argv[i + 1]
                i += 2
            else:
                i += 1

        pool = None
        with open(POOL_PATH, "r") as f:
            pool = json.load(f)

        result = select_model_with_cache_awareness(
            role=role or "Builder",
            task=task,
            pool=pool,
            session_id=session_id,
            strategy=strategy,
        )

        print(f"Model: {result['model']}")
        print(f"Role: {result['role']}")
        print(f"Strategy: {result['strategy']}")
        print(f"Needs: {result['needs']}")
        print(f"Candidates: {result['candidates']}")
        print(f"Cache decision: {result['cache_decision']}")

    elif cmd == "stats":
        session_id = None
        if "--session" in sys.argv:
            idx = sys.argv.index("--session")
            if idx + 1 < len(sys.argv):
                session_id = sys.argv[idx + 1]

        if session_id:
            tracker = get_tracker()
            stats = tracker.get_stats(session_id)
            print(json.dumps(stats, indent=2, ensure_ascii=False))
        else:
            stats = get_stats().get_summary()
            print(json.dumps(stats, indent=2, ensure_ascii=False))

    elif cmd == "cooldown":
        session_id = sys.argv[2] if len(sys.argv) > 2 else ""
        tracker = get_tracker()
        in_cooldown, remaining, reason = tracker.is_in_cooldown(session_id)
        state = tracker.get_state(session_id)
        print(f"Session: {session_id}")
        print(f"Current model: {state.current_model}")
        print(f"Turns: {state.turn_count}")
        print(f"Switches: {state.switch_count}")
        print(f"In cooldown: {in_cooldown}")
        print(f"Remaining: {remaining:.0f}s")
        print(f"Reason: {reason}")

    elif cmd == "reset":
        session_id = sys.argv[2] if len(sys.argv) > 2 else ""
        tracker = get_tracker()
        state = tracker.get_state(session_id)
        state.last_choice_time = 0
        state.current_model = None
        print(f"Session {session_id} reset")
