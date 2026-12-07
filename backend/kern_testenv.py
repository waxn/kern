"""Pytest plugin (loaded with -p from pytest.ini): mark the run as a test run before Django settings load.

``kern.settings`` decides test mode (one shared "default" database instead of a
database per user) from ``KERN_TESTING``; ``manage.py test`` sets it through argv,
a bare ``pytest`` run needs it here.
"""
import os

os.environ["KERN_TESTING"] = "1"
