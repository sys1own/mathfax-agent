"""Build hook: compile the exact-arithmetic runtime and ship it inside the (platform) wheel."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.dist import Distribution

ROOT = Path(__file__).resolve().parent
BINARY = "mathfax_core_cli"


class BuildWithRuntime(build_py):
    def run(self) -> None:
        super().run()
        if self.editable_mode:
            return
        target = Path(os.environ.get("CARGO_TARGET_DIR", ROOT / "target"))
        subprocess.check_call(
            ["cargo", "build", "--release", "--manifest-path",
             str(ROOT / "crates" / "mathfax_core_runtime" / "Cargo.toml")],
            cwd=ROOT,
        )
        out = Path(self.build_lib) / "mathfax_agent" / "_bin"
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target / "release" / BINARY, out / BINARY)


class PlatformDistribution(Distribution):
    """The wheel contains a native executable, so it must not be tagged pure-Python."""

    def has_ext_modules(self) -> bool:
        return True


setup(cmdclass={"build_py": BuildWithRuntime}, distclass=PlatformDistribution)
