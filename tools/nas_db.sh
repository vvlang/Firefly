#!/usr/bin/env bash
# NAS 端数据库维护的安全包装。
#
# 2026-12-24 的数据丢失事故就是在这台机器上发生的：
# 一段临时脚本里写了没有 WHERE 的 `DELETE FROM trips`，直接作用在真实库上，
# 抹掉了 306 条真实行程与 87910 条轨迹点。这个脚本把那条教训固化下来：
#
#   * 默认只在**数据库副本**上执行写操作，真库只读；
#   * 要动真库必须显式加 --prod，此时会自动停容器 → 备份 → 单事务执行 → 拉起容器；
#   * 无 WHERE 的 DELETE / UPDATE 由 backend/db_guard.py 直接拒绝。
#
# 用法:
#   tools/nas_db.sh stats                          # 行数概览（只读）
#   tools/nas_db.sh query "SELECT ..."             # 只读查询
#   tools/nas_db.sh exec "UPDATE ..."              # 在副本上执行（默认安全模式）
#   tools/nas_db.sh exec --prod "DELETE ... WHERE ..."   # 在真库上执行（停容器 + 备份）
#
# 环境变量:
#   NAS_HOST  默认 vvlang@10.0.0.10
#   NAS_DIR   默认 /vol1/1000/soft/firfly
#   NAS_DB    默认 $NAS_DIR/data/fireflymate.db
#   CONTAINER 默认 fireflymate

set -euo pipefail

NAS_HOST="${NAS_HOST:-vvlang@10.0.0.10}"
NAS_DIR="${NAS_DIR:-/vol1/1000/soft/firfly}"
NAS_DB="${NAS_DB:-$NAS_DIR/data/fireflymate.db}"
CONTAINER="${CONTAINER:-fireflymate}"

usage() {
    sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

remote() {
    ssh -o BatchMode=yes "$NAS_HOST" "$@"
}

cmd_stats() {
    remote "cd '$NAS_DIR' && python3 tools/safe_db.py stats '$NAS_DB'"
}

cmd_query() {
    [ $# -ge 1 ] || usage
    remote "cd '$NAS_DIR' && python3 tools/safe_db.py query '$NAS_DB' $(printf '%q' "$1")"
}

cmd_backup() {
    remote "cd '$NAS_DIR' && python3 tools/safe_db.py backup '$NAS_DB'"
}

cmd_exec() {
    local prod=0
    if [ "${1:-}" = "--prod" ]; then
        prod=1
        shift
    fi
    [ $# -ge 1 ] || usage

    if [ "$prod" -eq 1 ]; then
        echo "!! 生产库写入：停容器 → 备份 → 事务执行 → 拉起容器" >&2
        remote "docker stop '$CONTAINER' >/dev/null || true"
        # 容器停了再执行；safe_db.py 会再留一份带时间戳的备份
        set +e
        remote "cd '$NAS_DIR' && python3 tools/safe_db.py exec '$NAS_DB' $(printf '%q' "$1") --prod --yes"
        local rc=$?
        set -e
        remote "docker start '$CONTAINER' >/dev/null || true"
        if [ "$rc" -ne 0 ]; then
            echo "执行失败（rc=$rc），容器已拉起，备份保留在 $NAS_DIR/data/" >&2
            return "$rc"
        fi
    else
        remote "cd '$NAS_DIR' && python3 tools/safe_db.py exec '$NAS_DB' $(printf '%q' "$1")"
    fi
}

[ $# -ge 1 ] || usage
sub="$1"
shift
case "$sub" in
    stats)  cmd_stats "$@" ;;
    query)  cmd_query "$@" ;;
    backup) cmd_backup "$@" ;;
    exec)   cmd_exec "$@" ;;
    *)      usage ;;
esac
