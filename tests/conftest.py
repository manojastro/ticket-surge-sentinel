import pytest

from sentinel.policy import load_policy, load_services
from sentinel.settings import ROOT


@pytest.fixture(scope="session")
def policy():
    return load_policy(ROOT / "config/policy.yaml")


@pytest.fixture(scope="session")
def services():
    return load_services(ROOT / "config/services.yaml")


@pytest.fixture(scope="session")
def base_data(tmp_path_factory):
    from sentinel.datagen import generate

    out = tmp_path_factory.mktemp("base")
    generate(out, seed=42)
    return out
