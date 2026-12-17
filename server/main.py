#!/usr/bin/env python3
import asyncio
import signal
import sys

from tornado.options import define, options, parse_command_line

from aw_server.app_server import AppleWrappedServer
from aw_server.logger import configure_logging, get_logger
from aw_server.settings import Settings
from db.bootstrap import BootstrapError, bootstrap


define("settings_path", type=str, default=None, help="Path to settings JSON file")
define("port", type=int, default=None, help="Port to listen on")


async def serve(settings, store):
    app = AppleWrappedServer(settings, store)
    port = options.port or settings.get("port")
    app.listen(port, **app.server_options())
    app.processor.start()
    get_logger().info(f"Listening on port {port}")

    stop = asyncio.Event()
    for name in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)
    await stop.wait()
    app.processor.stop()


def main():
    parse_command_line()
    settings = Settings(options.settings_path)
    configure_logging(settings.get("log_level"), settings.get("log_path"))

    try:
        store = bootstrap(settings)
    except BootstrapError as error:
        get_logger().error(str(error))
        sys.exit(1)

    try:
        asyncio.run(serve(settings, store))
    finally:
        store.close()


if __name__ == "__main__":
    main()
