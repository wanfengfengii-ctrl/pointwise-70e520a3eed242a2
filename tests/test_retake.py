import unittest
from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
import json

from retake_lab import relay, retake_draft
from tests import Exhibit, sample_draft


class RetakeIssueTests(unittest.TestCase):
    def test_retake_option_is_fixed_per_scene(self):
        with Exhibit() as exhibit:
            exhibit.prepare()
            issued = exhibit.issue('r1', retake=True)
            self.assertTrue(issued['retake'])
            self.assertTrue(exhibit.ticket('r1', 'E')['retake'])
            self.assertTrue(exhibit.ticket('r1', 'W')['retake'])
            # 同号复领原样
            self.assertEqual(exhibit.issue('r1', retake=True), issued)
            # 同一发行请求改动该选项
            exhibit.issue('r1', retake=False, status=409)
            # 普通场缺省 false
            plain = exhibit.issue('p1')
            self.assertFalse(plain['retake'])
            self.assertFalse(exhibit.ticket('p1', 'E')['retake'])
            exhibit.issue('p1', retake=True, status=409)
            # 非布尔值
            exhibit.request('issuing', '/issue',
                            body={'scene_id': 'b1', 'revision_id': 'R1', 'issue_id': 'issue-b1',
                                  'retake': 'yes'}, status=400)
            # 多余字段
            exhibit.request('issuing', '/issue',
                            body={'scene_id': 'b2', 'revision_id': 'R1', 'issue_id': 'issue-b2',
                                  'retake': True, 'extra': 1}, status=400)


class SeatRetakeTests(unittest.TestCase):
    def _prepared(self, exhibit, scene='s1'):
        exhibit.prepare(retake_draft())
        exhibit.issue(scene, retake=True)
        exhibit.deliver(scene)
        return scene

    def test_retake_creates_independent_current_receipt(self):
        with Exhibit() as exhibit:
            scene = self._prepared(exhibit)
            first = exhibit.speak(scene, 'E', 'E_A', 'e0')
            current = exhibit.request('E', '/current', query={'scene_id': scene})
            self.assertEqual(current['receipt'], first)
            retaken = exhibit.retake(scene, 'E', 'E_B', 'e1')
            self.assertNotEqual(retaken['receipt_id'], first['receipt_id'])
            self.assertEqual(retaken['fragment_id'], 'E_B')
            west_first = exhibit.speak(scene, 'W', 'W_AB', 'w0')
            # 同段复讲也生成新原执
            same = exhibit.retake(scene, 'W', 'W_AB', 'w1')
            self.assertNotEqual(same['receipt_id'], west_first['receipt_id'])
            # 两笔都可按办理号查回
            self.assertEqual(exhibit.request('E', '/receipt', query={'request_id': 'e0'}), first)
            self.assertEqual(exhibit.request('E', '/receipt', query={'request_id': 'e1'}), retaken)
            # 复讲原执成为当前件
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': scene})['receipt'], retaken)
            # 同号同参复领
            self.assertEqual(exhibit.retake(scene, 'E', 'E_B', 'e1'), retaken)

    def test_retake_conflicts(self):
        with Exhibit() as exhibit:
            scene = self._prepared(exhibit)
            # 未首讲即复讲
            exhibit.retake(scene, 'E', 'E_B', 'e1', status=409)
            exhibit.speak(scene, 'E', 'E_A', 'e0')
            exhibit.retake(scene, 'E', 'E_B', 'e1')
            # 已复讲后另号复讲
            exhibit.retake(scene, 'E', 'E_A', 'e2', status=409)
            # 同号改参
            exhibit.retake(scene, 'E', 'E_A', 'e1', status=409)
            # 串用首讲办理号
            exhibit.request('E', '/retake',
                            body={'scene_id': scene, 'seat': 'E', 'fragment_id': 'E_B',
                                  'request_id': 'e0'}, status=409)
            # 错席
            exhibit.request('W', '/retake',
                            body={'scene_id': scene, 'seat': 'E', 'fragment_id': 'E_B',
                                  'request_id': 'w1'}, status=422)
            # 单外片段
            exhibit.speak(scene, 'W', 'W_AB', 'w0')
            exhibit.request('W', '/retake',
                            body={'scene_id': scene, 'seat': 'W', 'fragment_id': 'E_A',
                                  'request_id': 'w1'}, status=422)
            # 字段无效
            exhibit.request('E', '/retake',
                            body={'scene_id': scene, 'seat': 'E', 'fragment_id': 'E_B'}, status=400)
            # 未知场次
            exhibit.request('E', '/retake',
                            body={'scene_id': 'nope', 'seat': 'E', 'fragment_id': 'E_B',
                                  'request_id': 'x'}, status=404)
            # 未知办理号查询
            exhibit.request('E', '/receipt', query={'request_id': 'ghost'}, status=404)
            exhibit.request('E', '/current', query={'scene_id': 'nope'}, status=404)

    def test_ordinary_scene_rejects_retake_but_speaking_replays(self):
        with Exhibit() as exhibit:
            exhibit.prepare(sample_draft())
            exhibit.issue('plain')
            exhibit.deliver('plain')
            first = exhibit.speak('plain', 'E', 'E_A', 'e0')
            # 普通场请求复讲
            exhibit.retake('plain', 'E', 'E_B', 'e1', status=409)
            # 首讲仍可同号同参复领，迟送旧件不改当前
            self.assertEqual(exhibit.speak('plain', 'E', 'E_A', 'e0'), first)
            exhibit.speak('plain', 'E', 'E_B', 'e0', status=409)

    def test_offline_retake_with_frozen_ticket(self):
        with Exhibit() as exhibit:
            scene = self._prepared(exhibit)
            exhibit.stop('issuing')
            exhibit.stop('archive')
            exhibit.speak(scene, 'E', 'E_A', 'e0')
            # 发行台与收场台都不可达，本席凭冻结单离线复讲
            retaken = exhibit.retake(scene, 'E', 'E_B', 'e1')
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': scene})['receipt'], retaken)


class SeatHoldTests(unittest.TestCase):
    def test_hold_defers_retake_and_release_resumes(self):
        with Exhibit() as exhibit:
            exhibit.prepare(retake_draft())
            exhibit.issue('s1', retake=True)
            exhibit.deliver('s1')
            exhibit.speak('s1', 'E', 'E_A', 'e0')
            hold = {'scene_id': 's1', 'seat': 'E', 'request_id': 'seal-1'}
            self.assertEqual(exhibit.request('E', '/seal-hold', body=hold),
                             {'scene_id': 's1', 'seat': 'E', 'request_id': 'seal-1', 'held': True})
            deferred = exhibit.retake('s1', 'E', 'E_B', 'e1', status=202)
            self.assertEqual(deferred['scene_id'], 's1')
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': 's1'})['held'], True)
            # 首讲不受停办影响
            exhibit.speak('s1', 'W', 'W_AB', 'w0')
            # 解除后按原号原参办成
            exhibit.request('E', '/seal-release', body=hold)
            retaken = exhibit.retake('s1', 'E', 'E_B', 'e1')
            self.assertEqual(retaken['fragment_id'], 'E_B')
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': 's1'})['held'], False)


def _post(port, path, body):
    with closing(HTTPConnection('127.0.0.1', port, timeout=5)) as client:
        client.request('POST', path, json.dumps(body), {'Content-Type': 'application/json'})
        try:
            with client.getresponse() as response:
                return response.status, json.loads(response.read())
        except RemoteDisconnected:
            return None, None


class RetakeSealTests(unittest.TestCase):
    def _scene(self, exhibit, scene='s1'):
        exhibit.prepare(retake_draft())
        exhibit.issue(scene, retake=True)
        exhibit.deliver(scene)
        exhibit.speak(scene, 'E', 'E_A', 'e0')
        exhibit.speak(scene, 'W', 'W_AB', 'w0')
        return scene

    def test_missing_first_speaking_is_pending_and_history_does_not_count(self):
        with Exhibit() as exhibit:
            scene = self._scene(exhibit)
            # 东席复讲，西席只有首讲；先把两份首讲原件送回收场台
            east_retake = exhibit.retake(scene, 'E', 'E_B', 'e1')
            exhibit.receive(scene, exhibit.request('E', '/receipt', query={'request_id': 'e0'}))
            exhibit.receive(scene, exhibit.request('W', '/receipt', query={'request_id': 'w0'}))
            # 西席停摆，无法核对当前件 -> 202，不出新册
            exhibit.stop('W')
            pending = exhibit.seal(scene, 'seal-1', status=202)
            self.assertEqual(pending, {'status': 'pending', 'scene_id': scene})
            exhibit.request('archive', '/seal', query={'request_id': 'seal-1'}, status=404)
            # 恢复后同号办成，使用两席当前件（东=复讲件，西=首讲件）
            exhibit.start('W')
            exhibit.refresh_archive_urls()
            sealed = exhibit.seal(scene, 'seal-1')
            self.assertEqual(sealed['status'], 'sealed')
            receipts = {row['receipt']['seat']: row['receipt']
                        for row in sealed['book']['performances']}
            self.assertEqual(receipts['E'], east_retake)
            self.assertEqual(receipts['W']['request_id'], 'w0')

    def test_seal_uses_coexisting_current_pair_and_fixes_sources(self):
        with Exhibit() as exhibit:
            scene = self._scene(exhibit)
            # 签册前两席都复讲，稳定在 E_B / W_V
            east = exhibit.retake(scene, 'E', 'E_B', 'e1')
            west = exhibit.retake(scene, 'W', 'W_V', 'w1')
            sealed = exhibit.seal(scene, 'seal-1')
            book = sealed['book']
            assignments = {item['obligation_id']: item['seat'] for item in book['assignments']}
            # E_B 承担 B，W_V 承担 A
            self.assertEqual(assignments, {'A': 'W', 'B': 'E'})
            by_duty = exhibit.request('archive', '/book/by-obligation',
                                      query={'book_id': book['book_id']})['by_obligation']
            self.assertEqual(by_duty['A']['receipt'], west)
            self.assertEqual(by_duty['B']['receipt'], east)
            # 册固定后任何变化都不影响出处：再取一次视图仍为签册当时的原执
            self.assertEqual(exhibit.request('archive', '/book', query={'book_id': book['book_id']}), book)
            self.assertEqual(exhibit.request('archive', '/book/by-seat',
                                             query={'book_id': book['book_id']})['by_seat']['W']['receipt'], west)
            self.assertEqual(exhibit.request('archive', '/book/by-seat',
                                             query={'book_id': book['book_id']})['by_seat']['E']['receipt'], east)
            # 每席复讲资格只有一次，再复讲被拒，当前件不变
            exhibit.retake(scene, 'W', 'W_AB', 'w2', status=409)
            self.assertEqual(exhibit.request('W', '/current', query={'scene_id': scene})['receipt'], west)
            # 同号复领同一份册
            self.assertEqual(exhibit.seal(scene, 'seal-1'), sealed)

    def test_concurrent_retake_is_deferred_then_settled_by_same_number(self):
        with Exhibit() as exhibit:
            scene = self._scene(exhibit)
            east_port = exhibit.services['E'][0].server_port
            archive_server = exhibit.services['archive'][0]
            results = []

            def after(method, path, status, data):
                # 东席停办已落地（完整回包已收到）后，立即在同一签册窗口请求复讲
                if method == 'POST' and path == '/seal-hold' and not results:
                    results.append(_post(east_port, '/retake',
                                         {'scene_id': scene, 'seat': 'E',
                                          'fragment_id': 'E_B', 'request_id': 'e1'}))

            with relay(lambda: east_port, after=after) as bridged_port:
                archive_server.settings['east_url'] = f'http://127.0.0.1:{bridged_port}'
                status, payload = _post(exhibit.services['archive'][0].server_port, '/seal',
                                        {'scene_id': scene, 'request_id': 'seal-1'})
            self.assertEqual(status, 200)
            self.assertEqual(payload['status'], 'sealed')
            self.assertTrue(results, 'the concurrent retake attempt did not run')
            # 复讲在停办窗口被暂缓
            self.assertEqual(results[0][0], 202)
            exhibit.refresh_archive_urls()
            # 办成后停办解除，原号原参复讲成功
            retaken = exhibit.retake(scene, 'E', 'E_B', 'e1')
            self.assertEqual(retaken['fragment_id'], 'E_B')
            # 同号再投签册取回原册
            self.assertEqual(exhibit.seal(scene, 'seal-1'), payload)

    def test_retry_with_changed_params_conflicts(self):
        with Exhibit() as exhibit:
            scene = self._scene(exhibit)
            other = 's2'
            exhibit.issue(other, retake=True)
            exhibit.deliver(other)
            exhibit.stop('W')
            exhibit.seal(scene, 'seal-1', status=202)
            exhibit.start('W')
            exhibit.refresh_archive_urls()
            # 同号改场 -> 409
            exhibit.request('archive', '/seal',
                            body={'scene_id': other, 'request_id': 'seal-1'}, status=409)

    def test_concurrent_seals_never_500_and_leave_one_book(self):
        from concurrent.futures import ThreadPoolExecutor
        with Exhibit() as exhibit:
            scene = self._scene(exhibit, 'conc')

            def seal_once(index):
                try:
                    return exhibit.seal(scene, f'seal-{index % 3}').get('status')
                except AssertionError as error:
                    return 'error:' + str(error).split('got')[1].split()[0]

            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(seal_once, range(6)))
            self.assertNotIn('error:500', results)
            from app.service import database
            settings = exhibit.services['archive'][0].settings
            with database(settings['path'], readonly=True) as connection:
                count = connection.execute('SELECT COUNT(*) AS c FROM books WHERE scene_id = ?',
                                           (scene,)).fetchone()['c']
            self.assertEqual(count, 1)

    def test_hold_survives_seat_restart_and_releases_on_retry(self):
        with Exhibit() as exhibit:
            scene = self._scene(exhibit, 'held')
            hold = {'scene_id': scene, 'seat': 'E', 'request_id': 'seal-1'}
            exhibit.request('E', '/seal-hold', body=hold)
            exhibit.restart('E')
            # 重开后停办仍在，复讲继续被暂缓
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': scene})['held'], True)
            exhibit.retake(scene, 'E', 'E_B', 'e1', status=202)
            # 同号续办签册，办成并解除停办
            sealed = exhibit.seal(scene, 'seal-1')
            self.assertEqual(sealed['status'], 'sealed')
            self.assertEqual(exhibit.request('E', '/current', query={'scene_id': scene})['held'], False)
            # 资格恢复，原号原参复讲办成
            self.assertEqual(exhibit.retake(scene, 'E', 'E_B', 'e1')['fragment_id'], 'E_B')

    def test_ordinary_scene_keeps_inbox_flow(self):
        with Exhibit() as exhibit:
            exhibit.prepare(sample_draft())
            exhibit.issue('plain')
            exhibit.deliver('plain')
            exhibit.stop('issuing')
            east = exhibit.speak('plain', 'E', 'E_A')
            exhibit.receive('plain', east)
            pending = exhibit.seal('plain')
            self.assertEqual(pending,
                             {'status': 'pending', 'scene_id': 'plain', 'missing_seats': ['W']})
            west = exhibit.speak('plain', 'W', 'W_AB')
            exhibit.receive('plain', west)
            sealed = exhibit.seal('plain')
            self.assertEqual(sealed['status'], 'sealed')
            self.assertEqual([row['receipt'] for row in sealed['book']['performances']], [east, west])

