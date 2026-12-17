"""Route decorators, as in DigiScript."""

from enum import Enum

from tornado.web import URLSpec

from utils.web.base_controller import BaseAPIController


class ApiVersion(Enum):
    V1 = 1


class ApiRoute:
    """Decorator registering a controller under /api/v<n>/"""

    _routes: list = []

    def __init__(self, route: str, api_version: ApiVersion, name: str | None = None):
        self.route = f"/api/v{api_version.value}/{route.removeprefix('/')}"
        self.name = name

    def __call__(self, controller):
        if not issubclass(controller, BaseAPIController):
            raise RuntimeError(
                f"Controller class {controller.__name__} is not an "
                "instance of BaseAPIController"
            )
        self._routes.append(
            URLSpec(self.route, controller, name=self.name or controller.__name__)
        )
        return controller

    @classmethod
    def routes(cls):
        return cls._routes
