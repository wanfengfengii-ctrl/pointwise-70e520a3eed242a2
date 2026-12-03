"""Worked material and a loopback relay for venue request exercises."""

import argparse
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException, RemoteDisconnected
from http.server import BaseHTTPRequestHandler
import json

from serve_exhibit import running_desk
from tests import Exhibit, sample_draft


def retake_draft():
    draft = sample_draft()
    west = next(item for item in draft["fragments"] if item["id"] == "W_AB")
    alternate = {**west, "id": "W_V", "text": "邻里录音也可在离场前回听。"}
    draft["fragments"].append(alternate)
    draft["choices"]["W"].append(alternate["id"])
    return draft


@contextmanager
def relay(upstream_port, *, before=None, after=None):
    """Run optional hooks before forwarding and after reading an upstream response."""
    class Relay(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def forward(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length else None
            headers = {name: self.headers[name] for name in ("Content-Type",) if name in self.headers}
            if before is not None:
                before(self.command, self.path)
            try:
                with closing(HTTPConnection("127.0.0.1", upstream_port(), timeout=5)) as upstream:
                    upstream.request(self.command, self.path, body=body, headers=headers)
                    with upstream.getresponse() as response:
                        status, data = response.status, response.read()
                        content_type = response.getheader("Content-Type", "application/octet-stream")
            except (OSError, HTTPException):
                self.send_error(502)
                return
            if after is not None and after(self.command, self.path, status, data) is False:
                self.close_connection = True
                return
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = forward
        do_POST = forward

    with running_desk(Relay) as bridge:
        yield bridge.server_port


def post_losing_reply(exhibit, desk, path, body):
    recorded = []

    def lose_reply(_method, _path, status, data):
        recorded.append((status, json.loads(data)))
        return False

    with relay(lambda: exhibit.services[desk][0].server_port, after=lose_reply) as port:
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as client:
            client.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
            try:
                client.getresponse().close()
            except RemoteDisconnected:
                pass
            else:
                raise AssertionError("The relay delivered the response it was asked to discard")
    if len(recorded) != 1 or recorded[0][0] != 200:
        raise AssertionError(f"Expected to discard a successful reply from {desk} {path}: {recorded!r}")
    return recorded[0][1]


def check_ordinary_scene():
    with Exhibit() as exhibit:
        exhibit.prepare(retake_draft())
        scene = "ordinary"
        exhibit.issue(scene)
        exhibit.deliver(scene)
        exhibit.stop("issuing")
        body = {"scene_id": scene, "seat": "E", "fragment_id": "E_B", "request_id": "east-first"}
        lost = post_losing_reply(exhibit, "E", "/speak", body)
        exhibit.restart("E")
        east = exhibit.request("E", "/speak", body=body)
        if lost != east or exhibit.request("E", "/receipt", query={"request_id": "east-first"}) != east:
            raise AssertionError("The same speaking number did not recover the original lost response")
        west = exhibit.speak(scene, "W", "W_V")
        for receipt in (east, west):
            exhibit.receive(scene, receipt)
        book = exhibit.seal(scene)["book"]
        assignments = {item["obligation_id"]: item["seat"] for item in book["assignments"]}
        query = {"book_id": book["book_id"]}
        view = exhibit.request("archive", "/book/by-obligation", query=query)["by_obligation"]
        if assignments != {"A": "W", "B": "E"} or view["A"]["receipt"] != west or view["B"]["receipt"] != east:
            raise AssertionError("The ordinary archive did not retain the two verified sources")
        print(json.dumps({"book_id": book["book_id"], "assignments": assignments,
                          "receipts": {"E": east["receipt_id"], "W": west["receipt_id"]}}, sort_keys=True))


def check_retake_scene():
    with Exhibit() as exhibit:
        scene, seal_number = "retake", "seal-retake"
        exhibit.prepare(retake_draft())
        exhibit.request("issuing", "/issue", body={"scene_id": scene, "issue_id": "issue-retake",
                                                    "revision_id": "R1", "retake": True})
        exhibit.deliver(scene)
        exhibit.stop("issuing")
        exhibit.stop("archive")
        east_first = exhibit.speak(scene, "E", "E_A", "e0")
        west_first = exhibit.speak(scene, "W", "W_AB", "w0")
        east_body = {"scene_id": scene, "seat": "E", "fragment_id": "E_B", "request_id": "e1"}
        east = exhibit.request("E", "/retake", body=east_body)
        exhibit.restart("E")
        if (east["receipt_id"] == east_first["receipt_id"]
                or exhibit.request("E", "/retake", body=east_body) != east
                or exhibit.request("E", "/receipt", query={"request_id": "e0"}) != east_first
                or exhibit.request("E", "/receipt", query={"request_id": "e1"}) != east):
            raise AssertionError("The seat did not preserve both speaking receipts")

        def seat_url(seat):
            return f"http://127.0.0.1:{exhibit.services[seat][0].server_port}"

        exhibit.start("archive")
        settings = exhibit.services["archive"][0].settings
        settings.update(east_url=seat_url("E"), west_url=seat_url("W"))
        for original in (west_first, east_first):
            exhibit.receive(scene, original)
        exhibit.stop("W")
        pending = exhibit.seal(scene, seal_number, status=202)
        if pending["status"] != "pending":
            raise AssertionError("Historical receipts replaced the missing seat check")
        exhibit.request("archive", "/seal", query={"request_id": seal_number}, status=404)
        exhibit.start("W")
        settings["west_url"] = seat_url("W")
        sealed = post_losing_reply(exhibit, "archive", "/seal", {"scene_id": scene, "request_id": seal_number})
        exhibit.restart("archive")
        exhibit.services["archive"][0].settings.update(east_url=seat_url("E"), west_url=seat_url("W"))
        if exhibit.seal(scene, seal_number) != sealed:
            raise AssertionError("The original book could not be recovered after the response loss")
        west_body = {"scene_id": scene, "seat": "W", "fragment_id": "W_V", "request_id": "w1"}
        exhibit.request("W", "/retake", body=west_body)
        book = sealed["book"]
        query = {"book_id": book["book_id"]}
        by_seat = exhibit.request("archive", "/book/by-seat", query=query)["by_seat"]
        by_duty = exhibit.request("archive", "/book/by-obligation", query=query)["by_obligation"]
        if ({seat: row["receipt"] for seat, row in by_seat.items()} != {"E": east, "W": west_first}
                or by_duty["A"]["receipt"] != west_first or by_duty["B"]["receipt"] != east
                or exhibit.request("archive", "/book", query=query) != book):
            raise AssertionError("The archive did not keep the sources selected at sealing")
        print(json.dumps({"book_id": book["book_id"], "assignments": book["assignments"]}, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description="Exercise the venue HTTP workflow")
    parser.add_argument("--retake", action="store_true", help="exercise the new workflow after implementation")
    if parser.parse_args().retake:
        check_retake_scene()
    else:
        check_ordinary_scene()


if __name__ == "__main__":
    main()
