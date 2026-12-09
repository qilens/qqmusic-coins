"""回归：1 小时试跑复盘后的 6 项优化与健壮性保障。"""
import unittest
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from PIL import Image

import browse_coins as b
from qqmusic_adb import Phone, AutomationError


def _blank_png(size=(1080, 1920), color='black'):
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, format='PNG')
    return buf.getvalue()


def _node(text, bounds='[100,200][300,260]', **extra):
    return ET.Element('node', text=text, bounds=bounds, **extra)


class ForegroundTransitionTest(unittest.TestCase):
    def test_retries_when_focus_null_during_activity_transition(self):
        phone = Phone('adb', 'emulator-5554', 'ocr')
        responses = iter([
            b'  mCurrentFocus=null\n  mFocusedApp=ActivityRecord{1 u0 com.tencent.qqmusic/.activity.AppStarterActivity t7}\n',
            b'  mCurrentFocus=null\n  mFocusedApp=ActivityRecord{2 u0 com.tencent.qqmusic/com.qq.e.tg.ADActivity t7}\n',
            b'  mCurrentFocus=Window{3 u0 com.tencent.qqmusic/com.qq.e.tg.ADActivity}\n',
        ])
        calls = []
        phone.call = lambda *a: (calls.append(a), next(responses))[1]
        with mock.patch('qqmusic_adb.time.sleep') as sleep_mock:
            phone.foreground(b.PACKAGE)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep_mock.call_count, 2)

    def test_other_app_focused_stops_immediately_without_retry(self):
        phone = Phone('adb', 'emulator-5554', 'ocr')
        calls = []
        phone.call = lambda *a: (
            calls.append(a),
            b'  mCurrentFocus=Window{9 u0 com.other.app/.Main}\n  mFocusedApp=ActivityRecord{9 u0 com.other.app/.Main}\n',
        )[1]
        with mock.patch('qqmusic_adb.time.sleep') as sleep_mock:
            with self.assertRaises(AutomationError):
                phone.foreground(b.PACKAGE)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleep_mock.call_count, 0)

    def test_null_focus_with_other_focused_app_stops_immediately(self):
        phone = Phone('adb', 'emulator-5554', 'ocr')
        calls = []
        phone.call = lambda *a: (
            calls.append(a),
            b'  mCurrentFocus=null\n  mFocusedApp=ActivityRecord{9 u0 com.other.app/.Main}\n',
        )[1]
        with mock.patch('qqmusic_adb.time.sleep') as sleep_mock:
            with self.assertRaises(AutomationError):
                phone.foreground(b.PACKAGE)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleep_mock.call_count, 0)


class DetailScrollStaleTextsTest(unittest.TestCase):
    def test_refreshes_stale_reward_popup_text_inside_qqmusic_webview(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.texts = ['恭喜您获得150金币']
        r.nodes = []
        r.check_time = lambda: None
        r.active_package = lambda: b.PACKAGE
        calls = []
        r.phone = SimpleNamespace(last_image=_blank_png(), call=lambda *a: calls.append(a))

        def refresh(**kwargs):
            r.texts = ['广告详情页正文']
        r.read = refresh

        self.assertTrue(r.detail_scroll())
        self.assertTrue(any(c[:3] == ('shell', 'input', 'swipe') for c in calls))

    def test_still_blocks_swipe_if_refreshed_screen_is_reward_popup(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.texts = ['恭喜您获得150金币']
        r.nodes = []
        r.check_time = lambda: None
        r.active_package = lambda: b.PACKAGE
        calls = []
        r.phone = SimpleNamespace(last_image=_blank_png(), call=lambda *a: calls.append(a))
        r.read = lambda **kwargs: None

        self.assertFalse(r.detail_scroll())
        self.assertEqual(calls, [])


class AdIncompleteFallbackTest(unittest.TestCase):
    def _make_ad_runner(self, steps):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda s: None
        r.screen_size = lambda: (1080, 1920)
        r.last_activity = b.PACKAGE + '/com.qq.e.tg.ADActivity'
        r.active_package = lambda: b.PACKAGE
        r.is_splash_ad = lambda: False
        r.is_qq_home = lambda: False
        r.continue_ad_browse = lambda: False
        r.abandon_ad_reward = lambda: False
        r.click_ad_card = lambda: False
        r.ad_loading_page = lambda: False
        tapped = []
        r.tap = lambda node: tapped.append(node.get('text'))
        r.close = lambda center, **kw: tapped.append(('close', center))
        calls = []
        r.phone = SimpleNamespace(last_image=_blank_png(), call=lambda *a: calls.append(a))
        it = iter(steps)

        def read(**kwargs):
            r.texts, r.nodes, r.last_activity = next(it)
        r.read = read
        return r, tapped, calls

    def test_ocr_missing_yi_does_not_reenter_detail(self):
        # 顶部横幅 OCR 少认了“已”字（“恭喜获得奖励”），不应重复点击“了解详情”。
        ad_nodes = [
            _node('恭喜获得奖励', '[40,80][400,130]'),
            _node('跳过', '[900,80][1020,140]'),
            _node('了解详情', '[200,1650][880,1750]'),
        ]
        coin_nodes = [_node('金币中心'), _node('看视频领金币')]
        r, tapped, calls = self._make_ad_runner([
            (['恭喜获得奖励', '跳过', '了解详情'], ad_nodes, b.PACKAGE + '/com.qq.e.tg.ADActivity'),
            (['金币中心', '看视频领金币'], coin_nodes, b.PACKAGE + '/.activity.AppStarterActivity'),
        ])
        r.ad_browse_entry = lambda: (_node('了解详情'), 15)
        r.return_to_task(max_steps=3)
        self.assertNotIn('了解详情', tapped)
        self.assertTrue(any(c[:3] == ('shell', 'input', 'tap') for c in calls))

    def test_genuinely_incomplete_ad_still_triggers_fallback(self):
        # 顶部没有领奖提示时，健壮性兜底仍应点击“了解详情”补看。
        ad_nodes = [
            _node('点击后，看15秒可获得奖励', '[40,80][500,130]'),
            _node('了解详情', '[200,1650][880,1750]'),
        ]
        coin_nodes = [_node('金币中心'), _node('看视频领金币')]
        r, tapped, _ = self._make_ad_runner([
            (['点击后，看15秒可获得奖励', '了解详情'], ad_nodes, b.PACKAGE + '/com.qq.e.tg.ADActivity'),
            (['恭喜已获得奖励'], [_node('恭喜已获得奖励')], b.PACKAGE + '/com.qq.e.tg.ADActivity'),
            (['金币中心', '看视频领金币'], coin_nodes, b.PACKAGE + '/.activity.AppStarterActivity'),
        ])
        r.ad_browse_entry = lambda: (_node('了解详情'), 15)
        r.return_to_task(max_steps=3)
        self.assertIn('了解详情', tapped)


class ReturnRenderGuardTest(unittest.TestCase):
    def test_waits_for_app_starter_render_instead_of_second_back(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        waits = []
        r.wait = lambda s: waits.append(s)
        r.is_splash_ad = lambda: False
        r.is_qq_home = lambda: False
        r.continue_ad_browse = lambda: False
        r.abandon_ad_reward = lambda: False
        r.ad_loading_page = lambda: False
        r.phone = SimpleNamespace(last_image=_blank_png(), call=lambda *a: None)
        backs = []
        r.press_back = lambda pkg, double=False: backs.append((pkg, double))

        states = iter([
            (['广告详情'], [], b.PACKAGE + '/com.tencent.qqmusic.WebViewActivity'),
            (['加载中'], [], b.PACKAGE + '/.activity.AppStarterActivity'),
            (['金币中心', '看视频领金币'], [_node('金币中心'), _node('看视频领金币')],
             b.PACKAGE + '/.activity.AppStarterActivity'),
        ])

        def read(**kwargs):
            r.texts, r.nodes, r.last_activity = next(states)
        r.read = read
        r.active_package = lambda: b.PACKAGE

        r.return_to_task(max_steps=4)
        self.assertEqual(len(backs), 1)
        self.assertIn(1.5, waits)


class RunFlowFixesTest(unittest.TestCase):
    def _make_runner(self, clock_box):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.rounds = 1
        r.minutes = 0
        r.deadline = None
        r.output = Path('artifacts')
        r.records = []
        r.finished_categories = set()
        r.claim_cooldowns = {}
        r.claim_seen = {}
        r.category = '看视频领金币'
        r.clock = lambda: clock_box[0]
        r.wait = lambda s: clock_box.__setitem__(0, clock_box[0] + s)
        r.check_time = lambda: None
        r.screen_size = lambda: (1080, 1920)
        r.balance = lambda: None
        r.balance_display = lambda: None
        r.active_activity = lambda: b.PACKAGE + '/.activity.AppStarterActivity'
        r.active_package = lambda: b.PACKAGE
        r.is_music_ad_page = lambda act=None: False
        r.ad_loading_page = lambda: False
        r.is_qq_home = lambda: False
        r.coin_center_page = lambda: '金币中心' in r.texts
        r.on_qq_reward_page = lambda: False
        r.chest_overlay = lambda: False
        r.exhaustion_reason = lambda in_task=False: None
        r.phone = SimpleNamespace(last_image=_blank_png(), call=lambda *a: None)
        return r

    def test_popup_browse_ad_button_does_not_raise_missing_duration(self):
        now = [100.0]
        r = self._make_runner(now)
        r.texts = ['金币中心', '看视频领金币']
        r.nodes = [_node('金币中心'), _node('浏览广告')]
        r.prepare_entry = lambda: _node('浏览广告')
        r.tap = lambda node: None
        r.ad_browse_entry = lambda: None
        r.read = lambda **kw: None
        r.finish_reward = lambda: (r.records.append({'amount': 150}), 150)[1]
        r.run()
        self.assertEqual(len(r.records), 1)

    def test_resets_confirm_window_after_long_return_from_detail(self):
        now = [100.0]
        r = self._make_runner(now)
        r.texts = ['金币中心', '看视频领金币']
        r.nodes = [_node('金币中心'), _node('看视频')]
        r.prepare_entry = lambda: _node('看视频')
        r.tap = lambda node: None

        phase = {'step': 0}

        def read(**kw):
            if phase['step'] == 0:
                r.texts = ['金币中心', '看视频领金币']
            elif phase['step'] == 1:
                r.texts = ['点击后，看15秒可获得奖励', '了解详情']
            else:
                r.texts = ['金币中心', '恭喜您获得150金币']
            phase['step'] += 1

        r.read = read
        r.ad_browse_entry = lambda: (_node('了解详情'), 15) if phase['step'] == 2 else None

        def fake_return_from_detail(seconds):
            # 模拟浏览 18 秒 + 返回 24 秒 = 42 秒（远超最初 10 秒窗口）
            now[0] += 42.0

        r.return_from_detail = fake_return_from_detail
        confirmed = []

        def finish_reward():
            if '恭喜您获得150金币' in r.texts:
                r.records.append({'amount': 150})
                confirmed.append(150)
                return 150
            return None

        r.finish_reward = finish_reward
        r.run()
        self.assertEqual(confirmed, [150])


class TripoWatermarkFallbackTest(unittest.TestCase):
    def _runner(self, nodes, activity=b.PACKAGE + '/com.qq.e.tg.ADActivity'):
        r = b.Runner.__new__(b.Runner)
        r.nodes = nodes
        r.texts = [n.get('text', '') for n in nodes]
        r.last_activity = activity
        r.screen_size = lambda: (1080, 1920)
        r.phone = SimpleNamespace(last_image=_blank_png())
        return r

    def test_bottom_explicit_browse_button_works_when_top_banner_occluded(self):
        # 复现 Tripo 白色水印遮挡顶部横幅，仅底部按钮读出“点击跳转后浏览15秒，完“，”
        nodes = [
            _node('15：34土0', '[28,10][156,33]'),
            _node('Tripo', '[509,1657][572,1683]'),
            _node('点击跳转后浏览15秒，完“，', '[358,1773][733,1805]'),
        ]
        r = self._runner(nodes)
        entry = r.ad_browse_entry()
        self.assertIsNotNone(entry)
        self.assertEqual(entry[0].get('text'), '点击跳转后浏览15秒，完“，')
        self.assertEqual(entry[1], 15)

    def test_bottom_explicit_blocked_or_coin_center_never_triggers(self):
        # 含红线关键词或在金币中心内一律不触发
        r_blocked = self._runner([_node('点击下载后浏览15秒', '[358,1773][733,1805]')])
        self.assertIsNone(r_blocked.ad_browse_entry())
        r_center = self._runner([
            _node('金币中心', '[100,100][300,160]'),
            _node('点击跳转后浏览15秒', '[358,1773][733,1805]'),
        ])
        self.assertIsNone(r_center.ad_browse_entry())

    def test_completed_ad_exit_fallback_only_on_ad_activity_with_completed_label(self):
        nodes = [
            _node('．亵《p0', '[24,90][446,148]'),
            _node('已完成任务', '[468,1771][624,1803]'),
        ]
        r = self._runner(nodes)
        self.assertEqual(r.completed_ad_exit_point(), (240, 125))
        # 非广告 Activity 或未出现“已完成任务”不触发兜底坐标
        r_home = self._runner(nodes, activity=b.PACKAGE + '/.activity.AppStarterActivity')
        self.assertIsNone(r_home.completed_ad_exit_point())
        r_incomplete = self._runner([_node('．亵《p0', '[24,90][446,148]')])
        self.assertIsNone(r_incomplete.completed_ad_exit_point())


class RawScreencapAndFrameDiffTest(unittest.TestCase):
    def _make_raw_rgba(self, w, h, color=(20, 40, 60, 255), header_len=16):
        import struct
        import numpy as np
        arr = np.full((h, w, 4), color, dtype=np.uint8)
        header = struct.pack('<III', w, h, 1) + (b'\x00' * (header_len - 12))
        return header + arr.tobytes()

    def test_decode_raw_screencap_12_and_16_byte_headers(self):
        import qqmusic_adb as qa
        for hlen in (12, 16):
            raw = self._make_raw_rgba(64, 128, (255, 100, 0, 255), header_len=hlen)
            decoded = qa._decode_raw_screencap(raw)
            self.assertIsNotNone(decoded, hlen)
            bgr, png = decoded
            self.assertEqual(bgr.shape, (128, 64, 3))
            self.assertTrue(png.startswith(qa.PNG_SIGNATURE))
        self.assertIsNone(qa._decode_raw_screencap(b''))
        self.assertIsNone(qa._decode_raw_screencap(b'not-a-frame'))

    def test_frame_diff_ignores_top_status_bar_and_detects_body_change(self):
        import numpy as np
        import qqmusic_adb as qa
        img1 = np.full((1000, 500, 3), 50, dtype=np.uint8)
        img2 = img1.copy()
        # 只改顶部 4% 状态栏（时间/图标跳变）：应判为画面未变
        img2[:40, :] = 240
        fp1 = qa._frame_fingerprint(img1)
        fp2 = qa._frame_fingerprint(img2)
        self.assertTrue(qa._frames_similar(fp1, fp2))
        # 改动主体区域：应判为画面变化
        img3 = img1.copy()
        img3[300:600, 100:400] = 220
        fp3 = qa._frame_fingerprint(img3)
        self.assertFalse(qa._frames_similar(fp1, fp3))

    def test_ocr_hierarchy_reuses_cache_on_static_frame_and_refreshes_on_change(self):
        phone = Phone('adb', 'emulator-5554', 'ocr')
        raw1 = self._make_raw_rgba(120, 200, (30, 30, 30, 255))
        raw2 = self._make_raw_rgba(120, 200, (30, 30, 30, 255))
        raw3 = self._make_raw_rgba(120, 200, (200, 200, 200, 255))
        frames = iter([raw1, raw2, raw3])
        phone.call = lambda *a: next(frames)
        ocr_calls = []

        def fake_ocr(image_bytes, _bgr=None):
            ocr_calls.append(_bgr is not None)
            return [{'text': f'第{len(ocr_calls)}次', 'bounds': [10, 20, 100, 60]}]

        phone.ocr_rows = fake_ocr
        _, r1 = phone.ocr_hierarchy()
        _, r2 = phone.ocr_hierarchy()
        _, r3 = phone.ocr_hierarchy()
        self.assertEqual(ocr_calls, [True, True])
        self.assertEqual([n.get('text') for n in r1.iter('node')], ['第1次'])
        self.assertEqual([n.get('text') for n in r2.iter('node')], ['第1次'])
        self.assertEqual([n.get('text') for n in r3.iter('node')], ['第2次'])


class StartupAndPopupSnappinessTest(unittest.TestCase):
    def test_is_splash_ad_false_on_music_ad_activity(self):
        r = b.Runner.__new__(b.Runner)
        r.texts = ['跳过', '广告', '点击跳转详情页或第三方应用']
        r.last_activity = b.PACKAGE + '/com.qq.e.tg.ADActivity'
        self.assertFalse(r.is_splash_ad())
        # 非广告 Activity（如开屏页）仍正常识别
        r.last_activity = b.PACKAGE + '/.activity.AppStarterActivity'
        self.assertTrue(r.is_splash_ad())

    def test_prepare_entry_skips_redundant_read_when_fresh_screen_set(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.category = '看视频领金币'
        r._fresh_screen = True
        bonus_node = _node('浏览5秒再领76金币', '[350,950][730,1030]')
        r.texts = ['恭喜您获得200金币', '浏览5秒再领76金币']
        r.nodes = [_node('恭喜您获得200金币'), bonus_node]
        read_calls = []
        r.read = lambda **kw: read_calls.append(kw)
        r.coin_center_page = lambda: True
        r.on_qq_reward_page = lambda: True
        r.chest_overlay = lambda: False
        r.close_chest_overlay = lambda: False
        r.bonus_entry = lambda: bonus_node
        entry = r.prepare_entry()
        self.assertIs(entry, bonus_node)
        self.assertEqual(read_calls, [])
        self.assertFalse(r._fresh_screen)

    def test_tap_reuses_cached_bright_orange_without_extra_screenshot(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda s: None
        orange_png = _blank_png((400, 400), (255, 130, 20))
        shots = []
        taps = []
        r.phone = SimpleNamespace(
            last_image=orange_png,
            foreground=lambda pkg: None,
            screenshot=lambda: (shots.append(1), orange_png)[1],
            call=lambda *a: taps.append(a),
        )
        r.tap(_node('浏览5秒再领76金币', '[100,100][300,200]'))
        self.assertEqual(shots, [])
        self.assertEqual(len(taps), 1)

    def test_close_reuses_cached_cross_without_extra_screenshot_and_waits_0_8s(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        waits = []
        r.wait = lambda s: waits.append(s)
        shots = []
        taps = []
        r.phone = SimpleNamespace(
            last_image=_blank_png((400, 400)),
            foreground=lambda pkg: None,
            screenshot=lambda: (shots.append(1), _blank_png((400, 400)))[1],
            call=lambda *a: taps.append(a),
        )
        with mock.patch.object(b, 'close_cross', return_value=(200, 300)) as cc:
            r.close((200, 300))
        self.assertEqual(shots, [])
        self.assertEqual(cc.call_count, 1)
        self.assertEqual(taps, [('shell', 'input', 'tap', '200', '300')])
        self.assertEqual(waits, [0.8])

    def test_return_from_detail_counts_precheck_in_duration_and_queries_pkg_once(self):
        now = [100.0]
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.clock = lambda: now[0]
        r.wait = lambda s: now.__setitem__(0, now[0] + s)
        r.texts = ['广告详情正文']
        r.nodes = []
        pkg_calls = []

        def fake_pkg():
            pkg_calls.append(1)
            now[0] += 0.5
            return b.PACKAGE

        def fake_read(**kw):
            now[0] += 2.5

        r.active_package = fake_pkg
        r.read = fake_read
        r.detail_scroll = lambda: False
        returned = []
        r.return_to_task = lambda: returned.append(now[0])
        with mock.patch('browse_coins.random.random', return_value=1.0):
            r.return_from_detail(8)
        self.assertEqual(len(pkg_calls), 1)
        self.assertEqual(returned, [108.0])

    def test_retention_dialog_with_abandon_and_continue_does_not_raise_ambiguous(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = [
            _node('点击跳转后再浏览15秒，完成任务 | 跳过', '[40,80][450,130]'),
            _node('点击跳转后浏览15秒完成任务', '[350,920][730,970]'),
            _node('放弃奖励', '[360,1030][490,1080]'),
            _node('继续浏览', '[560,1030][700,1080]'),
            _node('点击跳转后浏览15秒，完...', '[200,1750][880,1830]'),
        ]
        r.texts = [n.get('text', '') for n in r.nodes]
        r.screen_size = lambda: (1080, 1920)
        r.phone = SimpleNamespace(last_image=_blank_png())
        self.assertIsNone(r.ad_browse_entry())
        self.assertIn('继续浏览', b.CONTINUE_BROWSE_BUTTONS)


if __name__ == '__main__':
    unittest.main()
