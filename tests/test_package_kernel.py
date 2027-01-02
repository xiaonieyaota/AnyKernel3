import gzip
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "package_kernel.sh"


def executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("#!/usr/bin/env bash\nset -eu\n" + body + "\n").encode())
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("bash") and shutil.which("gzip"), "bash and gzip required")
class PackageKernelTests(unittest.TestCase):
    def test_modes_signatures_android12_fallback_and_image_names(self):
        cases = (
            ("android12", "5.10", "仅上传 AnyKernel3.zip", False),
            ("android12", "5.10", "上传全部", False),
            ("android12", "5.10", "上传全部", True),
            ("android13", "5.15", "上传全部", False),
        )
        for android, kernel, mode, fail_primary in cases:
            with self.subTest(android=android, mode=mode, fallback=fail_primary):
                with TemporaryDirectory() as temp:
                    work = Path(temp)
                    tools, dist, ak = work / "bin", work / "dist", work / "AnyKernel3"
                    dist.mkdir()
                    ak.mkdir()
                    (dist / "Image").write_bytes(b"Image")
                    (dist / "Image.lz4").write_bytes(b"LZ4")
                    (ak / "anykernel.sh").write_bytes(b"do.devicecheck=0\ndevice.name1=\nsplit_boot\nwrite_boot\n")
                    bash_env = work / "test-env.sh"
                    bash_env.write_text("""zip() {
  [[ $1 == -r && -s Image && -s anykernel.sh ]]
  cp Image "$2"
}
openssl() {
  echo temporary-key
}
curl() {
  echo "$*" >> "$GITHUB_WORKSPACE/curl.log"
  if [[ "$FAIL_PRIMARY" == true && "$*" == *"-2022-08_r1.zip" ]]; then return 22; fi
  echo archive > gki.zip
}
unzip() {
  [[ -s gki.zip && "$*" == *boot-5.10.img ]]
  touch boot-5.10.img
}
""")
                    executable(work / "mkbootimg/mkbootimg.py", '''
kernel= output= ramdisk=false
while (($#)); do
  case "$1" in
    --kernel) kernel=$2; shift 2 ;;
    --output) output=$2; shift 2 ;;
    --ramdisk) ramdisk=true; shift 2 ;;
    *) shift ;;
  esac
done
[[ -s "$kernel" && -n "$output" ]]
if [[ "$ANDROID_VERSION" == android12 ]]; then
  [[ "$ramdisk" == true && -e out/ramdisk ]]
else
  [[ "$ramdisk" == false ]]
fi
cp "$kernel" "$output"
''')
                    executable(work / "mkbootimg/unpack_bootimg.py", '''
[[ "$1" == --boot_img=*/boot-5.10.img ]]
mkdir -p out
touch out/ramdisk
''')
                    executable(work / "kernel-build-tools/linux-x86/bin/avbtool", '''
[[ $* == *"--partition_size 67108864"* && $* == *"--algorithm SHA256_RSA2048 --key boot.pem" ]]
[[ -s boot.pem && -s "$7" ]]
echo "$7" >> "$GITHUB_WORKSPACE/avb.log"
''')
                    env = dict(
                        os.environ,
                        BASH_ENV=bash_env.as_posix(),
                        GITHUB_WORKSPACE=work.as_posix(),
                        ANYKERNEL3=ak.as_posix(),
                        KERNEL_DIST=dist.as_posix(),
                        UPLOAD_MODE=mode,
                        OS_PATCH_LEVEL="2022-08",
                        REVISION="r1",
                        NAME_SUBLEVEL="43",
                        ANDROID_VERSION=android,
                        KERNEL_VERSION=kernel,
                        AK3_NAME="test-build",
                        FAIL_PRIMARY=str(fail_primary).lower(),
                    )
                    result = subprocess.run(
                        ["bash", "-x", str(SCRIPT)], cwd=work, env=env,
                        capture_output=True, text=True, encoding="utf-8", errors="replace",
                    )
                    self.assertEqual(result.returncode, 0,
                                     result.stdout + result.stderr + "\n" + str(work))
                    installer = (ak / "anykernel.sh").read_text(encoding="utf-8")
                    self.assertIn("do.devicecheck=0", installer)
                    self.assertEqual("check_diting_boot" in installer, android == "android12")
                    if mode != "上传全部":
                        self.assertEqual((work / "AnyKernel3-package/Image").read_bytes(), b"Image")
                        self.assertFalse((work / "curl.log").exists())
                        self.assertFalse((work / "avb.log").exists())
                        continue

                    self.assertEqual(
                        sorted((work / "avb.log").read_text().splitlines()),
                        ["boot-gz.img", "boot-lz4.img", "boot.img"],
                    )
                    stem = android + "-" + kernel + ".43-2022-08-boot"
                    self.assertEqual((work / (stem + ".img")).read_bytes(), b"Image")
                    self.assertEqual((work / (stem + "-lz4.img")).read_bytes(), b"LZ4")
                    self.assertEqual(gzip.decompress((work / (stem + "-gz.img")).read_bytes()), b"Image")
                    if android == "android12":
                        attempts = (work / "curl.log").read_text().splitlines()
                        self.assertEqual(len(attempts), 2 if fail_primary else 1)
                    else:
                        self.assertFalse((work / "curl.log").exists())


    def test_diting_boot_check_runs_before_writing_target_slot(self):
        # Sequential regmap + UFS CRCs from the respective arm64 images.
        gki = bytes.fromhex("4e96f9f86a50c839 0000 c2871c2cb380e79a")
        los = bytes.fromhex("66f5fcd867af8bf0 0000 40ba48bdaf709a7a")
        with TemporaryDirectory() as temp:
            work = Path(temp)
            dist, ak = work / "dist", work / "AnyKernel3"
            dist.mkdir()
            ak.mkdir()
            (dist / "Image").write_bytes(los)
            (ak / "anykernel.sh").write_bytes(b"""# AK3 stub
properties() { '
do.devicecheck=0
device.name1=
'; }
getprop() { echo "$DEVICE"; }
abort() { echo "$1"; exit 10; }
split_boot() { test -s "$SPLITIMG/kernel"; }
split_boot
echo write_boot
""")
            packaged = work / "AnyKernel3-package"
            env = dict(os.environ, ANDROID_VERSION="android12", KERNEL_VERSION="5.10",
                       ANYKERNEL3=ak.as_posix(), GITHUB_WORKSPACE=work.as_posix(),
                       KERNEL_DIST=dist.as_posix(), AKHOME=packaged.as_posix(),
                       SPLITIMG=work.as_posix(), UPLOAD_MODE="AK3", DITING_LINEAGE="true")
            subprocess.run(["bash", str(SCRIPT)], cwd=work, env=env, check=True)
            script = packaged / "anykernel.sh"
            installer = script.read_text(encoding="utf-8")
            self.assertIn("do.devicecheck=1\ndevice.name1=diting\n", installer)
            for current, incoming, device, status in [
                (gki, los, "diting", 10), (los, gki, "diting", 10),
                (los, los, "diting", 0), (gki, gki, "diting", 0),
                (los[:8], gki, "diting", 0), (los, gki, "other", 0),
            ]:
                with self.subTest(device=device, current=current, incoming=incoming):
                    (work / "kernel").write_bytes(current)
                    (packaged / "Image").write_bytes(incoming)
                    run = subprocess.run(["sh", str(script)], cwd=work,
                                         env=dict(env, DEVICE=device), capture_output=True)
                    self.assertEqual(run.returncode, status, run.stderr)
                    self.assertEqual(b"write_boot" in run.stdout, status == 0)


if __name__ == "__main__":
    unittest.main()
