"""Give each distribution build a fresh staging directory."""
from tempfile import TemporaryDirectory

from setuptools import setup


with TemporaryDirectory(prefix="sciauto-package-") as staging:
    setup(options={"build": {"build_base": staging}})
