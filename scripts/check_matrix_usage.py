#!/usr/bin/env python3
"""
检测模型矩阵使用情况
判断当前会话/任务是否在使用模型矩阵系统
"""
import json
import subprocess
import sys
from pathlib import Path

MATRIX_DIR = Path.home() / ".hermes/skills/model-matrix"
POOL_FILE = MATRIX_DIR / "model_pool.json"

# 角色标识
ROLE_EMOJIS = {"Architect": "🧠", "Builder": "⚒️", "Crafter": "🎨", "Scout": "🔍"}
ROLE_MARKERS = list(ROLE_EMOJIS.values())

def check_kanban_tasks():
    """检查 kanban 中的矩阵任务"""
    try:
        result = subprocess.run(
            ["hermes", "kanban", "list"],
            capture_output=True, text=True, timeout=5
        )
        lines = result.stdout.split('\n')
        matrix_tasks = [line for line in lines if any(emoji in line for emoji in ROLE_MARKERS)]
        return matrix_tasks
    except Exception as e:
        return [f"Error: {e}"]

def check_task_history():
    """检查 task_history 记录"""
    try:
        with open(POOL_FILE, 'r') as f:
            pool = json.load(f)
        history = pool.get('task_history', [])
        return history
    except Exception as e:
        return []

def check_gateway_status():
    """检查 gateway 调度器状态"""
    try:
        result = subprocess.run(
            ["systemctl", "--user", "is-active", "hermes-gateway"],
            capture_output=True, text=True, timeout=2
        )
        return result.stdout.strip() == "active"
    except Exception:
        return False

def check_specific_task(task_id):
    """检查特定任务是否使用矩阵"""
    try:
        result = subprocess.run(
            ["hermes", "kanban", "show", task_id],
            capture_output=True, text=True, timeout=5
        )
        output = result.stdout
        
        # 检查标题中的角色标记
        has_role_emoji = any(emoji in output for emoji in ROLE_MARKERS)
        
        # 检查 Body 中的矩阵上下文
        has_matrix_context = "Hermes Model Matrix" in output or "Primary model:" in output
        
        return has_role_emoji or has_matrix_context
    except Exception:
        return False

def main():
    print("═" * 60)
    print("  模型矩阵使用情况检测")
    print("═" * 60)
    
    # 1. Kanban 任务检查
    print("\n▶ 1. Kanban 中的模型矩阵任务：")
    tasks = check_kanban_tasks()
    if not tasks or all("Error" in t for t in tasks):
        print("  (无或检测失败)")
    else:
        for task in tasks:
            print(f"  {task}")
    
    # 2. 历史调度记录
    print("\n▶ 2. 模型矩阵历史调度记录：")
    history = check_task_history()
    print(f"  总计：{len(history)} 次调度")
    if history:
        last = history[-1]
        print(f"  最近一次：{last['timestamp'][:19]}")
        print(f"    角色：{last['role']}")
        print(f"    模型：{last['model']}")
        print(f"    任务：{last['task_summary'][:60]}")
        print(f"    模式：{last['mode']}")
    
    # 3. Gateway 状态
    print("\n▶ 3. Gateway 调度器状态：")
    gateway_active = check_gateway_status()
    if gateway_active:
        print("  ✅ 运行中（矩阵任务可被自动调度）")
    else:
        print("  ⚠️ 未运行 - 矩阵任务无法被自动调度")
    
    # 4. 判断标准总结
    print("\n▶ 4. 判断标准：")
    print("  会话使用模型矩阵的标志：")
    print("    ✓ 任务标题包含角色 emoji (🧠⚒️🎨🔍)")
    print("    ✓ 任务标题包含 [Architect|Builder|Crafter|Scout]")
    print("    ✓ 任务 Body 包含 'Hermes Model Matrix'")
    print("    ✓ 任务 Body 包含 'Primary model:' 和 'Fallback chain:'")
    print("    ✓ task_history 中有对应记录")
    
    print("\n" + "═" * 60)
    
    # 如果提供了 task_id 参数，检查特定任务
    if len(sys.argv) > 1:
        task_id = sys.argv[1]
        print(f"\n▶ 检查任务 {task_id}：")
        is_matrix = check_specific_task(task_id)
        if is_matrix:
            print(f"  ✅ 任务 {task_id} 使用了模型矩阵")
        else:
            print(f"  ❌ 任务 {task_id} 未使用模型矩阵")

if __name__ == "__main__":
    main()
