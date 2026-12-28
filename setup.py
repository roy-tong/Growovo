from pathlib import Path
import shutil

from setuptools import setup
from setuptools.command.build_py import build_py as _build_py


class CleanBuildPy(_build_py):
    def run(self):
        target = Path(self.build_lib)
        if target.exists():
            shutil.rmtree(target)
        super().run()


setup(cmdclass={"build_py": CleanBuildPy})
