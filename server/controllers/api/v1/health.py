from utils.web.base_controller import BaseAPIController
from utils.web.route import ApiRoute, ApiVersion


@ApiRoute("health", ApiVersion.V1)
class HealthController(BaseAPIController):
    def get(self):
        self.write({"status": "ok"})
