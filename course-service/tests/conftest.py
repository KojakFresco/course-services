"""Shared pytest configuration; level-specific fixtures live in subdirectories."""


def pytest_collection_modifyitems(session, config, items):
    if config.getoption("markexpr") in {"unit", "integration", "system"}:
        coverage_plugin = config.pluginmanager.getplugin("_cov")
        if coverage_plugin is not None:
            # Partial marker runs do not represent the repository-wide threshold.
            coverage_plugin.options.cov_fail_under = None
