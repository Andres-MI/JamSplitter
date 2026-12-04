import pytest


def pytest_addoption(parser):
    parser.addoption(
        "--run-slow",
        action="store_true",
        default=False,
        help="Ejecuta también los tests marcados como slow (descargan el modelo real).",
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow"):
        return
    skip = pytest.mark.skip(reason="test lento: usa --run-slow para ejecutarlo")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)
