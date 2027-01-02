from pathlib import Path
import pytest
pytest_plugins = "pytest_homeassistant_custom_component"

@pytest.fixture(autouse=True)
def _load(enable_custom_integrations):
    import custom_components
    p = str(Path(__file__).resolve().parents[1] / "custom_components")
    if p not in list(custom_components.__path__):
        custom_components.__path__.append(p)
    yield
