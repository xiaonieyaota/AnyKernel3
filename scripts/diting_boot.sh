# Sourced inline after AK3 split_boot. Use the target slot, not recovery's uname.
diting_abi() {
  [ -s "$1" ] || return 0
  # Adjacent little-endian __kcrctab pairs: regmap_field_{read,update_bits_base}
  # and ufshcd_pltfrm_{init,resume}. Require both signatures. Unknown layouts
  # (including compressed kernels) are not evidence of a mismatch.
  # BusyBox awk treats NUL as a terminator. No signature contains spaces.
  LC_ALL=C tr '\000' ' ' < "$1" | LC_ALL=C awk \
    -v gki_reg="$(printf '\116\226\371\370\152\120\310\071')" \
    -v gki_ufs="$(printf '\302\207\034\054\263\200\347\232')" \
    -v los_reg="$(printf '\146\365\374\330\147\257\213\360')" \
    -v los_ufs="$(printf '\100\272\110\275\257\160\232\172')" '
    index($0,gki_reg) { gr=1 }
    index($0,gki_ufs) { gu=1 }
    index($0,los_reg) { lr=1 }
    index($0,los_ufs) { lu=1 }
    END {
      if (gr && gu && !lr && !lu) print "GKI"
      if (lr && lu && !gr && !gu) print "diting-LineageOS"
    }'
}

check_diting_boot() {
  local current incoming
  [ "$(getprop ro.product.device)" = diting ] ||
    [ "$(getprop ro.product.vendor.device)" = diting ] || return 0
  current=$(diting_abi "$SPLITIMG/kernel")
  [ -n "$current" ] || return 0
  incoming=$(diting_abi "$AKHOME/Image")
  if [ -n "$incoming" ] && [ "$current" != "$incoming" ]; then
    abort "Incompatible diting boot modules: installed $current, package $incoming. Boot unchanged."
  fi
}
check_diting_boot
