"""Exercise the actual prepare/compile steps with stand-ins for the two toolchains."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from scripts.susfs_fixes import inline
from scripts.update_workflow_choices import build_options


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FRAGMENT = "arch/arm64/configs/ksu.fragment"
BASE = "CONFIG_BASE=y\n# CONFIG_EXTRA is not set\n"
CHANGED = "CONFIG_BASE=y\nCONFIG_EXTRA=y\n"


def executable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(("#!/usr/bin/env bash\nset -eu\n" + body + "\n").encode())
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("bash"), "bash required")
class KernelBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workspace = Path(tmp.name)
        self.root = self.workspace / "kernel"
        self.fragment = self.root / "common" / FRAGMENT
        self.fragment.parent.mkdir(parents=True)
        self.config = self.fragment.with_name("gki_defconfig")
        self.orig = self.config.with_suffix(".orig")
        self.orig.write_bytes(BASE.encode())
        self.config.write_bytes(CHANGED.encode())
        self.output = self.workspace / "env"
        self.logs = self.workspace / "build-logs"
        self.dist = self.root / "bazel-bin/common/kernel_aarch64"
        self.args = self.root / "args"
        for script in ("verify_features.sh", "susfs_fixes/inline.py", "susfs_fixes/susfs.config"):
            target = self.workspace / "scripts" / script
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SCRIPTS / script, target)
        tools = self.workspace / "bin"
        executable(tools / "python3", 'exec "$TEST_PYTHON" "$@"')
        if not shutil.which("strings"):
            executable(tools / "strings", 'cat "$1"')
        executable(self.root / "common/scripts/extract-ikconfig", 'cat "$1.config"')
        executable(self.root / "tools/bazel", 'printf "%s\\n" "$@" > args\nexit "${BUILD_EXIT:-0}"')
        self.env = dict(os.environ, GITHUB_WORKSPACE=self.workspace.as_posix(),
                        KERNEL_ROOT=self.root.as_posix(), DEFCONFIG=self.config.as_posix(),
                        GITHUB_ENV=self.output.as_posix(), TEST_PYTHON=Path(sys.executable).as_posix(),
                        PATH=str(tools) + os.pathsep + os.environ["PATH"],
                        ANDROID_VERSION="android14", KERNEL_VERSION="6.1",
                        ENABLE_BBG="false", ENABLE_NETWORK="false",
                        ENABLE_SUSFS="false", ENABLE_DROIDSPACES="false")

    def step(self, action, expected=0, **env):
        result = subprocess.run(["bash", str(SCRIPTS / "build_kernel.sh"), action],
                                cwd=self.workspace, env={**self.env, **env},
                                capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        if expected:
            self.assertFalse(self.output.exists())
        return result.stdout

    def image(self):
        self.dist.mkdir(parents=True, exist_ok=True)
        (self.dist / "Image").write_bytes(b"Linux version test\n")

    def test_legacy_uses_modified_defconfig_without_fragment(self):
        self.env.update(ANDROID_VERSION="android13", KERNEL_VERSION="5.15")
        self.dist = self.root / "out/android13-5.15/dist"
        self.image()
        executable(self.root / "build/build.sh", 'printf "%s\\n" "$LTO" "$BUILD_CONFIG" "$@" > args')
        config = self.root / "common/build.config.gki.aarch64"
        config.write_bytes(b"BUILD_SYSTEM_DLKM=1\nMODULES_ORDER=android/gki_aarch64_modules\n"
                           b"KMI_SYMBOL_LIST_STRICT_MODE=1\nKEEP=1\n")
        self.step("prepare")
        self.step("compile")
        self.assertEqual(config.read_text(), "BUILD_SYSTEM_DLKM=0\nKEEP=1\n")
        self.assertEqual(self.config.read_text(), CHANGED)
        self.assertFalse(self.fragment.exists())
        self.assertEqual(self.args.read_text().splitlines(),
                         ["thin", "common/build.config.gki.aarch64", "CC=/usr/bin/ccache clang"])
        self.assertEqual(self.output.read_text(), f"KERNEL_DIST={self.dist.as_posix()}\n")

    def test_diting_profile_stays_out_of_other_kernel_families(self):
        data = dict(kernel_version="5.10", android_version="android12", lts="5.10.276",
                    entries=[dict(kernel="5.10.269", date="2026-10")])
        self.assertEqual(build_options(data)[-2:], [
            "269 (2026-10) [diting-LineageOS]", "lts (5.10.276) [diting-LineageOS]"])
        self.assertFalse(any("diting" in v for v in build_options(dict(data, android_version="android13"))))
        self.step("prepare", expected=1, DITING_LINEAGE="true")
        self.assertEqual(self.config.read_text(), CHANGED)

    def test_diting_checks_first_stage_module_crcs_even_without_ksu(self):
        self.env.update(ANDROID_VERSION="android12", KERNEL_VERSION="5.10", DITING_LINEAGE="true")
        self.dist = self.root / "out/android12-5.10/dist"
        self.image()
        executable(self.root / "build/build.sh", ":")
        executable(self.root / "common/scripts/config", 'printf "%s " "$@" > config.args')
        self.step("prepare")
        self.assertIn("-d CMA_DEBUGFS -d PAGE_OWNER -d PAGE_PINNER -d DEBUG_FS",
                      (self.root / "config.args").read_text())
        config = self.dist / "Image.config"
        enabled = b"CONFIG_MODULES=y\nCONFIG_MODVERSIONS=y\n"
        config.write_bytes(enabled)
        versions = self.dist / "vmlinux.symvers"
        # Values imported by the diting vendor ramdisk, in vmlinux.symvers format.
        symbols = """0xd8fcf566 regmap_field_read
0xf08baf67 regmap_field_update_bits_base
0xcba9f643 __devm_regmap_init_mmio_clk
0xea4209ca devm_regmap_field_alloc
0xeb1872f4 kmalloc_caches
0x66db42df kmem_cache_alloc_trace
0x1c66529e cma_alloc
0x4cf65b8e runqueues
0xf1b48dad wake_up_process
0xdc902f8d sched_setscheduler
0xbd48ba40 ufshcd_pltfrm_init
0x7a9a70af ufshcd_pltfrm_resume
0xe7e54b4d ufshcd_remove
"""
        symbols = symbols.replace("\n", "\tvmlinux\tEXPORT_SYMBOL_GPL\t\n")
        versions.write_text(symbols.replace("0xd8fcf566", "0xf8f9964e"))
        self.assertIn("regmap_field_read CRC", self.step("compile", expected=1))
        versions.write_text(symbols.split("\n", 1)[1])
        self.assertIn("missing", self.step("compile", expected=1))
        versions.write_text(symbols)
        config.write_bytes(enabled + b"CONFIG_DEBUG_FS=y\n")
        self.step("compile", expected=1)
        config.write_bytes(enabled)
        self.step("compile")

    def test_kleaf_reuses_delta_and_preserves_failed_attempt(self):
        self.image()
        self.step("prepare")
        self.assertEqual(self.config.read_text(), BASE)
        self.assertEqual(self.fragment.read_text(), "CONFIG_EXTRA=y\n")
        self.step("compile", expected=42, BUILD_EXIT="42")
        first = self.args.read_bytes()
        self.step("compile")
        self.assertEqual(first, self.args.read_bytes())
        args = self.args.read_text().splitlines()
        self.assertIn(f"--defconfig_fragment=//common:{FRAGMENT}", args)
        self.assertEqual(args[-1], "//common:kernel_aarch64_dist")
        self.assertEqual(self.fragment.read_text(), "CONFIG_EXTRA=y\n")
        self.assertEqual(self.output.read_text(), f"KERNEL_DIST={self.dist.as_posix()}\n")
        for n, code in enumerate((42, 0), 1):
            log = (self.logs / f"compile-attempt-{n}.log").read_text(encoding="utf-8")
            self.assertIn(f"退出码: {code}", log)

    def test_kleaf_lto_and_empty_delta(self):
        self.image()
        self.config.write_bytes(self.orig.read_bytes())
        self.step("prepare")
        for kernel, lto in (("5.15", "thin"), ("6.1", "thin"), ("6.6", "thin"),
                            ("6.12", "none"), ("6.18", "none")):
            with self.subTest(kernel=kernel):
                self.step("compile", KERNEL_VERSION=kernel)
                args = self.args.read_text()
                self.assertIn(f"--lto={lto}\n", args)
                self.assertNotIn("--defconfig_fragment", args)

    def test_missing_baseline_and_missing_image_fail(self):
        self.orig.unlink()
        self.step("prepare", expected=1)
        self.assertEqual(self.config.read_text(), CHANGED)
        self.orig.write_bytes(BASE.encode())
        self.step("prepare")
        self.step("compile", expected=1)

    def test_next_image_must_match_official_source_version(self):
        self.image()
        self.step("prepare")
        self.env.update(KSU_VARIANT="KernelSU-Next", KSU_BUILD_VERSION="33808", KSUN_BUILD_TAG="v3.5.0")
        image = self.dist / "Image"
        for code, tag in (("33809", "v3.5.0"), ("33808", "v3.5.0-1-g12a1fd1b")):
            with self.subTest(code=code, tag=tag):
                image.write_bytes(f"Linux version test\nKernelSU: welcome to KernelSU version {code}\n\0{tag}\0".encode())
                self.assertIn("Image version", self.step("compile", expected=1))
        image.write_bytes(b"Linux version test\nKernelSU: welcome to KernelSU version 33808\n\0v3.5.0\0")
        self.step("compile")
        self.assertEqual(self.output.read_text(), f"KERNEL_DIST={self.dist.as_posix()}\n")

    def test_only_verified_image_is_exported(self):
        self.image()
        self.step("prepare")
        self.env.update(ENABLE_SUSFS="true", KSU_VARIANT="FinaSU")
        self.step("compile", expected=1)  # extraction failed
        settings = inline.required("FinaSU")
        actual = self.dist / "Image.config"
        actual.write_bytes(b"CONFIG_KSU=y\n")
        self.step("compile", expected=1)
        actual.write_text("".join(f"CONFIG_{k}={v}\n" for k, v in settings.items()))
        self.step("compile", expected=1, ENABLE_DROIDSPACES="true")
        self.step("compile")
        self.assertEqual(self.output.read_text(), f"KERNEL_DIST={self.dist.as_posix()}\n")
