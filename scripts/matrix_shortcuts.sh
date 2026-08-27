#!/bin/bash
# 模型矩阵 Bash 快捷函数
# 使用方法: source ~/.hermes/skills/model-matrix/scripts/matrix_shortcuts.sh
# 或添加到 ~/.bashrc: source ~/.hermes/skills/model-matrix/scripts/matrix_shortcuts.sh

# 快速派发到模型矩阵（最常用）
go() {
    if [ $# -eq 0 ]; then
        echo "用法: go <任务描述>"
        echo "示例: go 实现用户认证 API"
        return 1
    fi
    hermes chat -q "/go $*"
}

# 模型矩阵管理（短别名）
mx() {
    if [ $# -eq 0 ]; then
        hermes chat -q "/mx list"
    else
        hermes chat -q "/mx $*"
    fi
}

# 查看矩阵状态
matrix-status() {
    hermes chat -q "/mx status"
}

# 查看矩阵历史
matrix-history() {
    hermes chat -q "/mx history"
}

# 派发到指定角色
dispatch-to() {
    local role=$1
    shift
    if [ -z "$role" ] || [ $# -eq 0 ]; then
        echo "用法: dispatch-to <Architect|Builder|Crafter|Scout> <任务描述>"
        echo "示例: dispatch-to Builder 实现用户认证 API"
        return 1
    fi
    hermes chat -q "/d --role $role $*"
}

# 角色专用快捷函数
architect() {
    dispatch-to Architect "$@"
}

builder() {
    dispatch-to Builder "$@"
}

crafter() {
    dispatch-to Crafter "$@"
}

scout() {
    dispatch-to Scout "$@"
}

# 多角色并行派发
swarm() {
    if [ $# -eq 0 ]; then
        echo "用法: swarm <复杂任务描述>"
        echo "示例: swarm 构建完整的博客系统，包含前端、后端和数据库"
        return 1
    fi
    hermes chat -q "/mx swarm $*"
}

# 检测矩阵使用情况
check-matrix() {
    python3 ~/.hermes/skills/model-matrix/scripts/check_matrix_usage.py "$@"
}

# 显示帮助
matrix-help() {
    cat << 'HELP'
模型矩阵 Bash 快捷函数
═══════════════════════════════════════════════════════════

快速派发:
  go <任务>                   快速派发（自动路由）
  dispatch-to <角色> <任务>    派发到指定角色

角色专用:
  architect <任务>            派发到 Architect（架构设计）
  builder <任务>              派发到 Builder（后端实现）
  crafter <任务>              派发到 Crafter（前端/UI）
  scout <任务>                派发到 Scout（测试/搜索）

管理命令:
  mx [子命令]                 模型矩阵管理（默认: list）
  matrix-status               查看矩阵状态
  matrix-history              查看派发历史
  swarm <任务>                多角色并行派发

检测工具:
  check-matrix [task_id]      检查矩阵使用情况

示例:
  go 实现用户认证 API
  builder 实现 REST API 的 CRUD 接口
  architect 设计微服务架构方案
  crafter 实现登录页面 React 组件
  scout 运行项目测试并报告失败
  swarm 构建完整博客系统
  mx list
  check-matrix t_8c183893

HELP
}

# 自动补全（可选）
if [ -n "$BASH_VERSION" ]; then
    complete -W "Architect Builder Crafter Scout" dispatch-to
fi

echo "✅ 模型矩阵快捷函数已加载"
echo "   输入 'matrix-help' 查看使用说明"
