#!/usr/bin/env bash
# Check the config extracted from the Image that will be packaged, after Kconfig.
set -euo pipefail

config=$1
status=0
require() {
  if ! grep -Fxq "CONFIG_$1=${2:-y}" "$config"; then
    echo "::error::Image 缺少 CONFIG_$1=${2:-y}"
    status=1
  fi
}

if [[ ${DITING_LINEAGE:-false} == true ]]; then
  require MODULES
  require MODVERSIONS
  if grep -E '^CONFIG_(DEBUG_FS|BLK_DEBUG_FS|CMA_DEBUGFS|PAGE_OWNER|PAGE_PINNER)=y$' "$config"; then
    echo "::error::diting-LineageOS 内核仍启用了不兼容的调试选项"
    status=1
  fi
  # __versions from diting lineage-24.0-20261230 vendor_boot.img. Check
  # dependencies of hwspinlock, SCM, minidump, watchdog, WALT and UFS.
  # module_layout alone is identical on the two incompatible 5.10 kernels.
  awk '
    BEGIN {
      want["regmap_field_read"] = "0xd8fcf566"
      want["regmap_field_update_bits_base"] = "0xf08baf67"
      want["__devm_regmap_init_mmio_clk"] = "0xcba9f643"
      want["devm_regmap_field_alloc"] = "0xea4209ca"
      want["kmalloc_caches"] = "0xeb1872f4"
      want["kmem_cache_alloc_trace"] = "0x66db42df"
      want["cma_alloc"] = "0x1c66529e"
      want["runqueues"] = "0x4cf65b8e"
      want["wake_up_process"] = "0xf1b48dad"
      want["sched_setscheduler"] = "0xdc902f8d"
      want["ufshcd_pltfrm_init"] = "0xbd48ba40"
      want["ufshcd_pltfrm_resume"] = "0x7a9a70af"
      want["ufshcd_remove"] = "0xe7e54b4d"
    }
    $2 in want { actual[$2] = tolower($1) }
    END {
      for (s in want) if (actual[s] != want[s]) {
        print "::error::diting-LineageOS " s " CRC: " (actual[s] ? actual[s] : "missing") ", expected " want[s]
        bad = 1
      }
      exit bad
    }
  ' "${2:?missing vmlinux.symvers}" || status=1
fi

if [[ ${ENABLE_DROIDSPACES:-false} == true ]]; then
  for key in PID_NS USER_NS DEVTMPFS BINFMT_MISC OVERLAY_FS MACVLAN; do
    require "$key"
  done
  if [[ ${DROIDSPACES_IPC:-false} == true ]]; then
    for key in SYSVIPC POSIX_MQUEUE IPC_NS; do require "$key"; done
  fi
  if [[ ${NTSYNC_ENABLED:-false} == true ]]; then require NTSYNC; fi
fi

if [[ ${ENABLE_BBG:-false} == true ]]; then
  require BBG
  if ! grep -Eq '^CONFIG_LSM="([^,"]+,)*baseband_guard(,[^,"]+)*"$' "$config"; then
    echo "::error::Image 的 CONFIG_LSM 未包含 baseband_guard"
    status=1
  fi
fi

if [[ ${ENABLE_NETWORK:-false} == true ]]; then
  for key in IP_SET NET_SCH_FQ NET_SCH_FQ_CODEL NET_SCH_CAKE WIREGUARD CIFS TCP_CONG_BBR; do
    require "$key"
  done
  require IP_SET_MAX 65534
  require DEFAULT_TCP_CONG "\"${EXPECTED_TCP_CONG:?}\""
  if [[ $EXPECTED_TCP_CONG == bbr3 ]]; then require TCP_CONG_BBR3; fi
fi

exit "$status"
