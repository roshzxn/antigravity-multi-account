#!/usr/bin/env python3
from setuptools import setup, find_packages

from agm import __version__

setup(
    name="antigravity-manager",
    version=__version__,
    packages=find_packages(),
    entry_points={
        "console_scripts": [
            "agm=agm.cli:main",
            "agy-multi=agm.cli:main",
        ],
    },
)
