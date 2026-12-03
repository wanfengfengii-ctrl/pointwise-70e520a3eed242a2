from app.service import Problem, seat_id, text


def initialize_holds(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS seal_holds (
        scene_id TEXT NOT NULL,
        seat TEXT NOT NULL CHECK (seat IN ('E', 'W')),
        seal_request_id TEXT NOT NULL,
        PRIMARY KEY (scene_id, seat)
    )''')


def active_hold(connection, scene_id, seat=None):
    if seat is None:
        rows = connection.execute('SELECT seal_request_id FROM seal_holds WHERE scene_id = ?',
                                  (scene_id,)).fetchall()
        return tuple(row['seal_request_id'] for row in rows)
    row = connection.execute('SELECT seal_request_id FROM seal_holds WHERE scene_id = ? AND seat = ?',
                             (scene_id, seat)).fetchone()
    return None if row is None else row['seal_request_id']


def place_hold(connection, scene_id, seat, seal_request_id):
    connection.execute('''INSERT INTO seal_holds (scene_id, seat, seal_request_id) VALUES (?, ?, ?)
        ON CONFLICT(scene_id, seat) DO UPDATE SET seal_request_id = excluded.seal_request_id''',
                       (scene_id, seat, seal_request_id))


def release_hold(connection, scene_id, seat, seal_request_id):
    connection.execute('DELETE FROM seal_holds WHERE scene_id = ? AND seat = ? AND seal_request_id = ?',
                       (scene_id, seat, seal_request_id))


def describe_hold(value):
    if not isinstance(value, dict) or set(value) != {'scene_id', 'seat', 'request_id'}:
        raise Problem(400, 'invalid_hold')
    scene_id = text(value['scene_id'], 'scene_id')
    seat = seat_id(value['seat'])
    request_id = text(value['request_id'], 'request_id')
    return scene_id, seat, request_id
