from __future__ import annotations

import logging
import os
import signal
import sys
import threading

from . import config
from .controller import Controller
from .knob import Knob
from .library import Library
from .player import make_player
from .schedule import Scheduler
from .server import App, make_server
from .settings import Settings
from .storage import Storage
from .store import Store


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("tube")
    cfg = config.load(sys.argv[1] if len(sys.argv) > 1 else None)
    if cfg["password"] == "change-me":
        log.warning("Using the default password. Change it in the Settings tab or the config file.")
    os.makedirs(cfg["data_dir"], exist_ok=True)

    store = Store(os.path.join(cfg["data_dir"], "db.json"))
    storage = Storage(cfg)
    library = Library(cfg, store, storage)
    library.recover()
    player = make_player(cfg)
    controller = Controller(cfg, store, library, player)
    scheduler = Scheduler(store, controller)
    scheduler.tick()  # if the Pi booted inside a scheduled sleep window, start asleep
    controller.start()
    scheduler.start()
    if cfg["knob"]["enabled"] and cfg["knob"]["device"]:
        Knob(cfg, controller.knob_step).start()

    app_holder = {}
    settings = Settings(cfg, store, on_password_change=lambda: app_holder["app"].refresh_key(),
                        on_change=lambda keys: controller.on_settings_changed(keys))
    app = App(cfg, store, storage, library, controller, settings, scheduler)
    app_holder["app"] = app
    server = make_server(app)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=server.shutdown, daemon=True).start())
    log.info("tube is up on %s:%s", cfg["bind"], cfg["port"])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        player.shutdown()


if __name__ == "__main__":
    main()
