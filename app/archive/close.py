from dataclasses import asdict

from app.archive.books import (SealedBook, find_by_seal_number, find_sealed_scene, register_seal_request,
                               store_book)
from app.fulfillment.assignment import select_assignment
from app.fulfillment.evidence import verify_return
from app.fulfillment.readiness import assess_readiness
from app.fulfillment.seat_client import (SeatIncomplete, SeatUnreachable, fetch_current, hold_seat,
                                         release_seat)
from app.fulfillment.session import load_close_context
from app.service import Problem, SEATS, record_id, transaction


class SealPending(Problem):
    def __init__(self, scene_id):
        super().__init__(202, 'seal_pending', state='pending', scene_id=scene_id)

    def response(self):
        return {'status': 'pending', 'scene_id': self.payload['scene_id']}


def _pending(scene_id):
    raise SealPending(scene_id)


def seal(connection, issuing_path, scene_id, request_id, key, seat_urls):
    context = load_close_context(issuing_path, scene_id)
    with transaction(connection):
        prior = find_by_seal_number(connection, request_id)
        if prior is not None:
            if prior.scene_id != scene_id:
                raise Problem(409, 'seal_number_conflict')
            return {'status': 'sealed', 'book': prior.payload()}
        existing = find_sealed_scene(connection, scene_id)
        if existing is not None:
            raise Problem(409, 'scene_already_sealed', book_id=existing.book_id)
        if not context.manifest.retake:
            readiness = assess_readiness(connection, context, key)
            if readiness.state == 'pending':
                return {'status': 'pending', 'scene_id': scene_id,
                        'missing_seats': list(readiness.missing)}
            if readiness.state == 'incompatible':
                raise Problem(409, 'no_actual_assignment')
            book = _build_book(scene_id, request_id, context, readiness.evidence, readiness.assignments)
            store_book(connection, book)
            return {'status': 'sealed', 'book': book.payload()}
        register_seal_request(connection, request_id, scene_id)

    return _seal_retake_scene(connection, issuing_path, scene_id, request_id, key, seat_urls, context)


def _build_book(scene_id, request_id, context, evidence, assignments):
    return SealedBook(
        book_id=record_id('book', scene_id, context.manifest.issue_id),
        scene_id=scene_id,
        issue_id=context.manifest.issue_id,
        revision_id=context.revision.revision_id,
        seal_request_id=request_id,
        obligations=tuple(asdict(item) for item in sorted(context.revision.obligations, key=lambda item: item.id)),
        performances=tuple(item.payload() for item in evidence),
        assignments=tuple(asdict(item) for item in assignments),
    )


def _seal_retake_scene(connection, issuing_path, scene_id, request_id, key, seat_urls, context):
    if not seat_urls or any(not seat_urls.get(seat) for seat in SEATS):
        _pending(scene_id)

    # 并发请求可能已在远程核对期间把本场封册，先在事务内复查，避免无谓停办与 500。
    with transaction(connection):
        prior = find_by_seal_number(connection, request_id)
        if prior is not None:
            return {'status': 'sealed', 'book': prior.payload()}
        existing = find_sealed_scene(connection, scene_id)
        if existing is not None:
            raise Problem(409, 'scene_already_sealed', book_id=existing.book_id)

    # 1. 停办两席：任一席不可达则本次不核定，已停办的席保留停办等待同号续办。
    for seat in SEATS:
        try:
            hold_seat(seat_urls[seat], seat, scene_id, request_id)
        except SeatUnreachable:
            _pending(scene_id)

    # 2. 两轮轮询当前件；两席当前件在整个窗口内保持不变，即证明该对曾在同一时刻共存。
    try:
        first = {seat: fetch_current(seat_urls[seat], seat, scene_id) for seat in SEATS}
        second = {seat: fetch_current(seat_urls[seat], seat, scene_id) for seat in SEATS}
    except (SeatUnreachable, SeatIncomplete):
        _pending(scene_id)
    if any(first[seat]['receipt'] != second[seat]['receipt'] for seat in SEATS):
        _pending(scene_id)

    # 3. 按冻结发行验证两份当前原执，并用原配法核定义务归属。
    evidence = []
    for seat in SEATS:
        original = second[seat]['receipt']
        try:
            evidence.append(verify_return(context, original, key))
        except Problem:
            _release_best_effort(seat_urls, scene_id, request_id)
            raise
    assignments = select_assignment(context.revision.obligation_ids, tuple(evidence))
    if assignments is None:
        _release_best_effort(seat_urls, scene_id, request_id)
        raise Problem(409, 'no_actual_assignment')

    book = _build_book(scene_id, request_id, context, tuple(evidence), assignments)
    try:
        with transaction(connection):
            stored = find_by_seal_number(connection, request_id)
            if stored is None and find_sealed_scene(connection, scene_id) is not None:
                raise Problem(409, 'scene_already_sealed')
            if stored is None:
                store_book(connection, book)
            else:
                book = stored
    except Exception:
        _release_best_effort(seat_urls, scene_id, request_id)
        raise

    # 4. 办成后解除两席相关停办；解除失败不影响册的效力，同号续办可再次解除。
    _release_best_effort(seat_urls, scene_id, request_id)
    return {'status': 'sealed', 'book': book.payload()}


def _release_best_effort(seat_urls, scene_id, request_id):
    for seat in SEATS:
        try:
            release_seat(seat_urls[seat], seat, scene_id, request_id)
        except SeatUnreachable:
            continue
