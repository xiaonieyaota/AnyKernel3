#!/usr/bin/env bash
# SukiSU-Nova builtin 分支 module_blacklist 系统调用表补丁
#
# 背景:
#   builtin 在合并原生 module_blacklist 之外（kernel/feature/module_blacklist.c），
#   还会改写 sys_call_table 的 init_module / finit_module 两项，并起一个 kthread
#   在开机完成后把它们改回去。联发科 MKP 设备（如 MT6991）开机后内核只读区受
#   hypervisor 保护，恢复时的写入触发 abort（unknown 63 @ fedcba9876543210）直接
#   panic，每次开机必现。main 分支只使用原生 module_blacklist，不改系统调用表。
#
# 处理:
#   删除 init_module / finit_module 的系统调用表钩子及其恢复线程；模块拦截仍由
#   原生 module_blacklist 完成。
#
# 守卫: 按 module_blacklist.c 中是否仍含 ksu_hook_syscall_init_module 判断，
#       重复执行幂等；main 分支及上游跟进后自动跳过。
#
# 用法: apply.sh [KernelSU 目录]（调用方工作目录需为 $KERNEL_ROOT）

set -eo pipefail

KSU_DIR="${1:-KernelSU}"

fail() {
  echo "::error::$1"
  exit 1
}

[ -d "$KSU_DIR" ] || fail "未找到 KernelSU 目录: $KSU_DIR"

FILE="$KSU_DIR/kernel/feature/module_blacklist.c"

# main 分支只用原生 module_blacklist，builtin 后续跟进后同样自动跳过。
[ -f "$FILE" ] || fail "未找到 $FILE，SukiSU-Nova 结构可能已变化"
if ! grep -q 'ksu_hook_syscall_init_module' "$FILE"; then
  echo "module_blacklist.c 未改写系统调用表，跳过"
  exit 0
fi

python3 - "$FILE" <<'PYEOF' || fail "module_blacklist 系统调用表补丁应用失败（SukiSU-Nova builtin 上游代码可能已变化）"
import re
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as f:
    text = f.read()

guard = r"#if LINUX_VERSION_CODE >= KERNEL_VERSION\(4, 19, 0\) && defined\(CONFIG_ARM64\)\n"

# 钩子实现：两个 hook 函数 + 恢复线程，到 ksu_hook_syscall_init_module() 之后的 #endif 为止
impl = re.compile(
    guard
    + r"#define __AARCH64_init_module 105\n"
    + r".*?"
    + r"kthread_run\(ksu_unhook_syscall_init_module, NULL, \"kthread\"\);\n"
    + r"\}\n"
    + r"#endif\n\n?",
    re.S,
)
text, n = impl.subn("", text)
if n != 1:
    sys.exit(f"::error::module_blacklist.c 钩子实现块命中 {n} 处（预期 1），SukiSU-Nova builtin 上游代码可能已变化")

# 调用点：连同其前面的空行一起移除，保持函数结尾格式
call = re.compile(
    r"\n" + guard
    + r"\tksu_hook_syscall_init_module\(\);\n"
    + r"#endif\n"
)
text, n = call.subn("", text)
if n != 1:
    sys.exit(f"::error::module_blacklist.c 钩子调用点命中 {n} 处（预期 1），SukiSU-Nova builtin 上游代码可能已变化")

for leftover in ("ksu_hook_syscall_init_module", "ksu_unhook_syscall_init_module",
                 "hook_aarch64_init_module_ret", "hook_aarch64_finit_module_ret",
                 "replace_syscall(", "restore_syscall("):
    if leftover in text:
        sys.exit(f"::error::module_blacklist.c 移除钩子后仍残留 {leftover}")

with open(path, "w", encoding="utf-8", newline="\n") as f:
    f.write(text)
print("module_blacklist.c: 已移除 init_module / finit_module 系统调用表钩子及其恢复线程")
PYEOF

grep -q 'find_kernel_symbol_exact("module_blacklist")' "$FILE" \
  || fail "module_blacklist.c 补丁应用后缺少原生 module_blacklist 合并逻辑"

echo "模块拦截仅由原生 module_blacklist 完成，不再改写系统调用表"
