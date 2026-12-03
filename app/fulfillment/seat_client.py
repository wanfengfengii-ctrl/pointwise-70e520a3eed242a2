"""HTTP client used by the archive desk to check the two independent seat desks."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
from urllib.parse import urlencode, urlsplit

from app.service import Problem


class SeatUnreachable(Problem):
    def __init__(self, seat, reason):
        super().__init__(202, 'seat_unreachable', seat=seat, reason=reason)


class SeatIncomplete(Problem):
    def __init__(self, seat):
        super().__init__(202, 'seat_missing_current', seat=seat)


def _endpoint(base_url, path, query=None):
    parsed = urlsplit(base_url)
    if parsed.scheme != 'http' or parsed.hostname not in ('127.0.0.1', 'localhost'):
        raise ValueError('seat desks must be local loopback HTTP endpoints')
    if query:
        path = path + '?' + urlencode(query)
    return parsed, path


def _request(base_url, method, path, body=None, query=None):
    parsed, target = _endpoint(base_url, path, query)
    raw = None if body is None else json.dumps(body).encode('utf-8')
    headers = {'Content-Type': 'application/json'} if raw is not None else {}
    last_error = None
    for attempt in range(2):
        try:
            with closing(HTTPConnection(parsed.hostname, parsed.port or 80, timeout=5)) as connection:
                connection.request(method, target, body=raw, headers=headers)
                with connection.getresponse() as response:
                    data = response.read()
                    status = response.status
            break
        except (OSError, HTTPException) as error:
            last_error = error
            if attempt == 1:
                raise SeatUnreachable('', 'connection_failed') from last_error
    else:
        raise SeatUnreachable('', 'connection_failed')
    try:
        payload = json.loads(data.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as error:
        raise SeatUnreachable('', 'invalid_response') from error
    return status, payload


def hold_seat(base_url, seat, scene_id, seal_request_id):
    body = {'scene_id': scene_id, 'seat': seat, 'request_id': seal_request_id}
    try:
        status, payload = _request(base_url, 'POST', '/seal-hold', body=body)
    except SeatUnreachable as error:
        raise SeatUnreachable(seat, error.payload['reason']) from error
    if status != 200:
        raise SeatUnreachable(seat, f'hold_refused_{status}')
    return payload


def release_seat(base_url, seat, scene_id, seal_request_id):
    body = {'scene_id': scene_id, 'seat': seat, 'request_id': seal_request_id}
    try:
        status, _payload = _request(base_url, 'POST', '/seal-release', body=body)
    except SeatUnreachable as error:
        raise SeatUnreachable(seat, error.payload['reason']) from error
    if status != 200:
        raise SeatUnreachable(seat, f'release_refused_{status}')


def fetch_current(base_url, seat, scene_id):
    try:
        status, payload = _request(base_url, 'GET', '/current', query={'scene_id': scene_id})
    except SeatUnreachable as error:
        raise SeatUnreachable(seat, error.payload['reason']) from error
    if status == 404:
        raise SeatIncomplete(seat)
    if status != 200 or not isinstance(payload, dict) or 'receipt' not in payload:
        raise SeatUnreachable(seat, f'current_refused_{status}')
    return payload
