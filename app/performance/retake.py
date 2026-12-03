from app.performance.holds import active_hold
from app.performance.intake import load_held_ticket
from app.performance.receipts import (FIRST, RETAKE, PerformanceReceipt, current_receipt, find_receipt,
                                      find_scene_receipt, receipt_identifier, store_receipt)
from app.performance.selection import select_fragment
from app.service import Problem, transaction


def retake(connection, local_seat, scene_id, seat, fragment_id, request_id, key):
    if seat != local_seat:
        raise Problem(422, 'wrong_seat')
    with transaction(connection):
        original = find_receipt(connection, request_id)
        if original is not None:
            if (original['scene_id'], original['seat'], original['fragment_id']) != (scene_id, seat, fragment_id):
                raise Problem(409, 'retake_number_conflict')
            return original
        held = load_held_ticket(connection, scene_id, key)
        if not held.ticket.retake:
            raise Problem(409, 'retake_not_enabled')
        if find_scene_receipt(connection, scene_id, FIRST) is None:
            raise Problem(409, 'first_speaking_missing')
        if find_scene_receipt(connection, scene_id, RETAKE) is not None:
            raise Problem(409, 'seat_already_retaken')
        seal_number = active_hold(connection, scene_id, seat)
        if seal_number is not None:
            raise Problem(202, 'retake_deferred', scene_id=scene_id, seat=seat, seal_request_id=seal_number)
        fragment = select_fragment(held, seat, fragment_id)
        ticket = held.ticket
        receipt = PerformanceReceipt(scene_id, ticket.issue_id, ticket.revision_id, seat, request_id,
                                     receipt_identifier(scene_id, ticket.issue_id, seat, request_id),
                                     fragment.id, fragment.text, fragment.audio)
        return store_receipt(connection, receipt, RETAKE, key)


def current(connection, scene_id, key):
    held = load_held_ticket(connection, scene_id, key)
    original = current_receipt(connection, scene_id)
    if original is None:
        raise Problem(404, 'current_receipt_not_found')
    return {
        'scene_id': scene_id,
        'seat': held.ticket.seat,
        'receipt': original,
        'retake_enabled': held.ticket.retake,
        'held': bool(active_hold(connection, scene_id, held.ticket.seat)),
    }
