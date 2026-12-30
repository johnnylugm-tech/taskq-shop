"""Pytest configuration of the test suite."""

import os

# The latency tests need the `benchmark` fixture. Without plugin autoload, as in the mutation
# run, pytest only has it when the plugin is named here.
if os.environ.get("PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
    pytest_plugins = ["pytest_benchmark.plugin"]
