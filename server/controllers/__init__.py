import importlib
import pkgutil

from controllers.api import v1


def import_all_controllers():
    """Import every controller so that its ApiRoute decorator runs"""
    for module in pkgutil.iter_modules(v1.__path__):
        importlib.import_module(f"{v1.__name__}.{module.name}")
