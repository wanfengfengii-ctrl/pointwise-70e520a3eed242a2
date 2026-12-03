import argparse
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import secrets
import signal
from tempfile import TemporaryDirectory
from threading import Thread

from app.archive.desk import ArchiveHandler, initialize_archive_desk
from app.issuing.desk import IssuingHandler, initialize_issuing_desk
from app.performance.desk import PerformanceHandler, initialize_performance_desk
from app.service import DeskServer, fields


@contextmanager
def running_desk(handler, **settings):
    with DeskServer(handler, **settings) as server:
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()


def address(server):
    return f"http://127.0.0.1:{server.server_port}"


class VenueEntry(IssuingHandler):
    def dispatch(self, method, path, value):
        if (method, path) == ("GET", "/ready"):
            fields(value)
            return 200, {"desks": self.server.settings["desks"]}
        return super().dispatch(method, path, value)


def interrupt(_number, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Run all four venue desks")
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, interrupt)
    with TemporaryDirectory(prefix="yuwan-venue-") as temp, ExitStack() as stack:
        root = Path(temp)
        key = secrets.token_bytes(32)
        issuing_path = root / "issuing.sqlite3"
        archive_path = root / "archive.sqlite3"
        initialize_issuing_desk(issuing_path)
        initialize_archive_desk(archive_path)
        desks = {}
        for seat in ("E", "W"):
            path = root / f"seat-{seat}.sqlite3"
            initialize_performance_desk(path, seat)
            server = stack.enter_context(running_desk(PerformanceHandler, path=path, key=key, seat=seat))
            desks[seat] = address(server)
        archive = stack.enter_context(running_desk(ArchiveHandler, path=archive_path, key=key,
                                                   issuing_path=issuing_path, east_url=desks["E"],
                                                   west_url=desks["W"]))
        desks["archive"] = address(archive)
        with DeskServer(VenueEntry, port=args.port, path=issuing_path, key=key, desks=desks) as issuer:
            desks["issuing"] = address(issuer)
            print(json.dumps({"desks": desks}, sort_keys=True), flush=True)
            issuer.serve_forever(poll_interval=0.05)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
