"""Give each distribution build a fresh staging directory."""
from tempfile import TemporaryDirectory

from setuptools import setup
from setuptools.command.build_py import build_py


class RuntimeModules(build_py):
    """Keep developer tests out of the public wheel, including top-level test modules."""

    def find_package_modules(self, package, package_dir):
        if "tests" in package.split("."):
            return []
        modules = super().find_package_modules(package, package_dir)
        return [row for row in modules if not row[1].startswith("test_")]


with TemporaryDirectory(prefix="sciauto-package-") as staging:
    setup(cmdclass={"build_py": RuntimeModules}, options={"build": {"build_base": staging}})
