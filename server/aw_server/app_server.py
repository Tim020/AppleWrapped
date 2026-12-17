from concurrent.futures import ThreadPoolExecutor

from tornado.web import Application

import controllers
from aw_server.settings import Settings
from services.accounts import Accounts
from services.ingest import Ingest
from services.processor import Processor
from utils.web.route import ApiRoute


class AppleWrappedServer(Application):
    def __init__(self, settings: Settings, store):
        self.config = settings
        self.store = store
        self.accounts = Accounts(store)
        self.ingest = Ingest(store, settings.get("raw_retention_days"))
        self.processor = Processor(self.ingest)
        # Parsing a large library is memory hungry, so keep this small
        self.executor = ThreadPoolExecutor(4, thread_name_prefix="request")
        self.max_body = settings.get("max_body_mb") * 1024 * 1024
        self.max_decompressed = settings.get("max_decompressed_mb") * 1024 * 1024

        controllers.import_all_controllers()
        super().__init__(ApiRoute.routes())

    def server_options(self) -> dict:
        """
        Tornado answers 400 itself above its own limit, so that limit sits well
        above ours, which answers 413.
        """
        return {
            "max_body_size": self.max_body * 4,
            "body_timeout": 600,
        }
