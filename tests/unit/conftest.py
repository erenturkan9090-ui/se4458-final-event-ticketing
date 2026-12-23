"""Both services have a package called "app", so each one is loaded under its own name."""
import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load_package(name, folder):
    spec = importlib.util.spec_from_file_location(
        name, folder / "__init__.py", submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)


load_package("event_app", ROOT / "services" / "event-service" / "app")
load_package("booking_app", ROOT / "services" / "booking-service" / "app")
