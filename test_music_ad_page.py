"""回归：停在 QQ 音乐自己的全屏广告页时，点右上角叉号关闭。

真实故障（2026-10-23 00:04）：第 8 轮浏览结束后返回键一直无效，
脚本连按 7 次返回键仍停在广告页。现场截图 artifacts/now_ad.png：
  - 前台 Activity：com.tencent.qqmusic/com.tencentmusic.ad.tmead.core.activity.TMECoreActivity
  - 顶部横幅 OCR：爺恭喜已获得奖励，继续做任务得额外奖励
  - 右上角叉号实际坐标：(1160, 292)

关键点：广告页包名仍是 com.tencent.qqmusic，与金币中心无法用包名区分；
横幅文案又与金币中心的领奖弹窗几乎相同，被 QQ_REWARD_POPUP 排除，
于是既点不到叉号、也退不出广告页。只能靠 Activity 区分。
"""
import unittest
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import browse_coins as b

LIVE = 'artifacts/now_ad'
LOADING = 'artifacts/emulator_ad_loading/latest'
GIVEUP = 'artifacts/emulator_ad_giveup/latest'
RETENTION = 'artifacts/emulator_ad_retention/latest'
RETENTION15 = 'artifacts/emulator_ad_retention15/latest'
RETENTION15B = 'artifacts/emulator_ad_retention15b/latest'
MOVED = 'artifacts/emulator_ad_x_moved/latest.png'
DECOY = 'artifacts/emulator_ad_decoy_x/latest.png'
GDT_ACTIVITY = 'com.tencent.qqmusic/com.qq.e.tg.ADActivity'
AD_ACTIVITY = 'com.tencent.qqmusic/com.tencentmusic.ad.tmead.core.activity.TMECoreActivity'
TASK_ACTIVITY = 'com.tencent.qqmusic/com.tencent.qqmusic.activity.AppStarterActivity'


def load(base):
    r = b.Runner.__new__(b.Runner)
    r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
    r.texts = [n.get('text', '') for n in r.nodes]
    r.phone = SimpleNamespace(last_image=Path(base + '.png').read_bytes())
    return r


class MusicAdActivity(unittest.TestCase):
    def test_ad_activity_is_detected(self):
        r = load(LIVE)
        r.last_activity = AD_ACTIVITY
        self.assertTrue(r.is_music_ad_page())

    def test_task_page_is_not_ad(self):
        r = load(LIVE)
        r.last_activity = TASK_ACTIVITY
        self.assertFalse(r.is_music_ad_page())

    def test_other_apps_are_not_ad(self):
        r = load(LIVE)
        r.last_activity = 'com.jingdong.app.mall/com.jingdong.app.mall.MainActivity'
        self.assertFalse(r.is_music_ad_page())

    def test_empty_activity_is_not_ad(self):
        r = load(LIVE)
        r.last_activity = ''
        self.assertFalse(r.is_music_ad_page())

    def test_missing_cache_is_not_ad(self):
        # 没有 Activity 信息时宁可漏判，也不能误判成广告页去点右上角。
        r = load(LIVE)
        self.assertFalse(r.is_music_ad_page())

    def test_gdt_ad_activity_is_detected(self):
        # 点“点击继续浏览”后进入的京东广告页，Activity 是 com.qq.e.tg.ADActivity。
        r = load(LIVE)
        r.last_activity = GDT_ACTIVITY
        self.assertTrue(r.is_music_ad_page())


class AdCloseCross(unittest.TestCase):
    def test_live_frame_close_cross_is_found(self):
        r = load(LIVE)
        x, y = b.close_cross(r.phone.last_image, (1162, 292))
        self.assertGreater(x, 1100)
        self.assertLess(y, 400)

    def test_find_ad_close_locates_the_cross(self):
        r = load(LIVE)
        found = b.find_ad_close(r.phone.last_image)
        self.assertIsNotNone(found)
        self.assertGreater(found[0], 1080)
        self.assertLess(found[1], 400)

    def test_decoy_x_in_ad_art_is_rejected(self):
        # 现场 15:00：广告图案里 (938,178) 有个装饰 X，真正关闭键在 (1030,178)
        # 的深色圆底上；必须选后者，否则会反复点装饰 X 退不出去。
        found = b.find_ad_close(Path(DECOY).read_bytes())
        self.assertIsNotNone(found)
        self.assertLessEqual(abs(found[0] - 1030), 3)
        self.assertLessEqual(abs(found[1] - 178), 3)

    def test_find_ad_close_ignores_task_page(self):
        # 金币中心页面没有右上角叉号，不能误报。
        r = load('artifacts/gui-20261022-123517/latest')
        self.assertIsNone(b.find_ad_close(r.phone.last_image))

    def test_volume_icon_is_not_mistaken_for_cross(self):
        # 广告页右上角音量按钮（喇叭形状，白像素在 x≈1020-1073）不能被判成 X。
        r = load(LIVE)
        im = Image.open(BytesIO(r.phone.last_image)).convert('RGB')
        for cy in range(250, 340, 4):
            for cx in range(990, 1140, 4):
                self.assertIsNone(b._cross_at(im, cx, cy),
                                  '音量图标被误判为叉号：%s' % ((cx, cy),))


class BannerTextConflict(unittest.TestCase):
    def test_live_banner_hits_both_patterns(self):
        # 这正是问题根源：同一句话同时命中广告提示与领奖弹窗。
        r = load(LIVE)
        top = '\n'.join(n.get('text', '') for n in r.nodes if b.bounds(n)[3] < 500)
        self.assertTrue(b.AD_REWARD_HINT.search(top))
        self.assertTrue(b.QQ_REWARD_POPUP.search('\n'.join(r.texts)))


class ReturnFlowClosesAd(unittest.TestCase):
    def make_runner(self, activity, texts, nodes):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda s: None
        r.last_activity = activity
        # active_package 在生产中会顺带缓存 Activity，这里保持一致。
        r.active_package = lambda: b.PACKAGE
        calls = []
        r.phone = SimpleNamespace(call=lambda *a: calls.append(a),
                                  foreground=lambda p: None, last_image=b'')
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        r.texts = list(texts)
        r.nodes = [ET.Element('node', text=t, bounds='[%d,%d][%d,%d]' % box)
                   for t, box in zip(texts, nodes)]
        r.read = lambda **kwargs: None
        r.at_task_page = lambda: len(closed) > 0
        return r, calls, closed

    def test_ad_page_closes_via_cross_not_back_key(self):
        real = load(LIVE)
        texts = real.texts
        nodes = [b.bounds(n) for n in real.nodes]
        r, calls, closed = self.make_runner(AD_ACTIVITY, texts, nodes)
        r.phone.last_image = real.phone.last_image
        r.return_to_task(max_steps=3)
        self.assertTrue(closed, '未点击广告页右上角叉号')
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'keyevent')], [],
                         '广告页不应再按返回键')

    def test_loading_ad_closes_via_cross_without_activity(self):
        # 现场 2026-10-23 15:18：Activity 读不到时只剩“广告正在加载中”文案，
        # 返回键连按 7 次仍停在广告页；必须靠文案识别并点 (1030,218) 的 X。
        real = load(LOADING)
        r, calls, closed = self.make_runner('', real.texts,
                                           [b.bounds(n) for n in real.nodes])
        r.phone.last_image = real.phone.last_image
        r.return_to_task(max_steps=3)
        self.assertEqual(closed, [(1030, 218)])
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'keyevent')], [],
                         '广告加载页不应再按返回键')

    def test_task_page_never_closes_via_cross(self):
        # 金币中心页不是广告页，不能点右上角那个位置。
        r, calls, closed = self.make_runner(TASK_ACTIVITY, ['金币中心', '看视频领金币'],
                                           [(0, 0, 100, 60), (0, 100, 100, 160)])
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=2)
        self.assertEqual(closed, [])


class AdLoadingPage(unittest.TestCase):
    def test_marker_without_activity(self):
        r = load(LOADING)
        r.last_activity = ''
        self.assertTrue(r.ad_loading_page())
        self.assertFalse(r.is_music_ad_page())

    def test_coin_center_is_not_loading_ad(self):
        self.assertFalse(load('artifacts/emulator_welfare/latest').ad_loading_page())

    def test_fine_grid_finds_cross(self):
        # 1080×1920 下 X 中心 (1030,218) 不落在旧的 4 像素网格上。
        r = load(LOADING)
        found = b.find_ad_close(r.phone.last_image)
        self.assertIsNotNone(found)
        self.assertLessEqual(abs(found[0] - 1030), 3)
        self.assertLessEqual(abs(found[1] - 218), 3)
        self.assertEqual(b.close_cross(r.phone.last_image, found), (1030, 218))

    def test_run_startup_closes_loading_ad_then_reads_coin_center(self):
        loading = load(LOADING)
        coin = load('artifacts/emulator_welfare/latest')
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.rounds = 1
        r.deadline = None
        r.control = None
        frames = [(loading.texts, loading.nodes, loading.phone.last_image),
                  (coin.texts, coin.nodes, coin.phone.last_image)]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            texts, nodes, image = frames.pop(0)
            r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        r.wait = lambda seconds: None
        r.check_time = lambda: None
        r.active_activity = lambda: ''
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        r.prepare_entry = lambda: None
        r.run()
        self.assertEqual(closed, [(1030, 218)])

    def test_run_startup_dismisses_giveup_dialog(self):
        # 现场 15:22：点广告 X 后弹出“立即下载 / 放弃福利”挽留弹窗，
        # 只能点“放弃福利”，下载按钮绝对不点。
        frames_src = [load(LOADING), load(GIVEUP),
                      load('artifacts/emulator_welfare/latest')]
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.rounds = 1
        r.deadline = None
        r.control = None
        frames = [(x.texts, x.nodes, x.phone.last_image) for x in frames_src]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            texts, nodes, image = frames.pop(0)
            r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        r.wait = lambda seconds: None
        r.check_time = lambda: None
        r.active_activity = lambda: ''
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        tapped = []
        r.tap = lambda node: tapped.append(node.get('text'))
        r.prepare_entry = lambda: None
        r.run()
        self.assertEqual(closed, [(1030, 218)])
        self.assertEqual(tapped, ['放弃福利'])
        self.assertTrue(any('立即下载' in text for text in frames_src[1].texts))

    def test_run_startup_dismisses_giveup_without_looking_for_x(self):
        # 挽留弹窗上没有 X；启动时应直接点“放弃福利”，不能因找不到叉号停住。
        frames_src = [load(GIVEUP), load('artifacts/emulator_welfare/latest')]
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.rounds = 1
        r.deadline = None
        r.control = None
        frames = [(x.texts, x.nodes, x.phone.last_image) for x in frames_src]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            texts, nodes, image = frames.pop(0)
            r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        r.wait = lambda seconds: None
        r.check_time = lambda: None
        r.active_activity = lambda: ''
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        tapped = []
        r.tap = lambda node: tapped.append(node.get('text'))
        r.prepare_entry = lambda: None
        r.run()
        self.assertEqual(closed, [])
        self.assertEqual(tapped, ['放弃福利'])


class AnimatedAdClose(unittest.TestCase):
    """现场 2026-10-23 20:36：广告图标入场动画中 X 在 (1016,178)，
    0.4 秒后已滑到 (1030,178)，旧 close() 只按旧坐标复核而停止。"""

    def make_runner(self):
        raw = Path(MOVED).read_bytes()
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        calls = []
        r.phone = SimpleNamespace(screenshot=lambda: raw, foreground=lambda p: None,
                                  call=lambda *a: calls.append(a))
        return r, calls

    def test_relocates_moved_ad_x(self):
        r, calls = self.make_runner()
        r.close((1016, 178), finder=lambda image, center: b.find_ad_close(image))
        taps = [c for c in calls if c[:3] == ('shell', 'input', 'tap')]
        self.assertEqual(len(taps), 1)
        self.assertLessEqual(abs(int(taps[0][3]) - 1030), 3)
        self.assertLessEqual(abs(int(taps[0][4]) - 178), 3)

    def test_without_finder_still_stops(self):
        r, calls = self.make_runner()
        with self.assertRaises(b.AutomationError):
            r.close((1016, 178))
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')], [])


class AdDownloadCta(unittest.TestCase):
    """模拟器有下载保护，广告页的“立即下载”可作为完成广告的 CTA。"""

    def test_download_cta_tapped_on_ad_page(self):
        base = 'artifacts/emulator_ad_download/latest'
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.check_time = lambda: None
        r.active_activity = lambda: AD_ACTIVITY
        calls = []
        r.phone = SimpleNamespace(
            last_image=Path(base + '.png').read_bytes(),
            foreground=lambda package: None,
            call=lambda *args: calls.append(args))
        r.wait = lambda seconds: None
        r.read = lambda **kwargs: None
        cta = r.ad_download_cta()
        self.assertIsNotNone(cta)
        self.assertEqual(cta.get('text'), '立即下载')
        self.assertTrue(r.tap_ad_download(cta))
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '541', '1748')])


class ClickAdCard(unittest.TestCase):
    """现场 20:24：“点一下广告，可获得奖励”的全屏广告要点击画面才领奖。"""

    def test_click_card_taps_ad_center(self):
        base = 'artifacts/emulator_ad_click_card/latest'
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.check_time = lambda: None
        calls = []
        r.phone = SimpleNamespace(
            last_image=Path(base + '.png').read_bytes(),
            foreground=lambda package: None,
            call=lambda *args: calls.append(args))
        r.wait = lambda seconds: None
        r.read = lambda **kwargs: None
        self.assertTrue(r.click_ad_card())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '540', '850')])


class RetentionDialog(unittest.TestCase):
    """现场 2026-10-23 19:51：提前关广告后弹“点击继续浏览/放弃领取”，
    顶部 X 与返回键都无效，必须完成剩余浏览才能拿到奖励。"""

    def make_runner(self):
        r = load(RETENTION)
        r.dry_run = False
        r.check_time = lambda: None
        calls = []
        r.phone.foreground = lambda package: None
        r.phone.call = lambda *args: calls.append(args)
        waited = []
        r.wait = lambda seconds: waited.append(seconds)
        reads = []
        r.read = lambda **kwargs: reads.append(1)
        return r, calls, waited, reads

    def test_continue_button_is_blue_and_tapped(self):
        r, calls, waited, reads = self.make_runner()
        self.assertTrue(r.continue_ad_browse())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '544', '1110')])
        self.assertEqual(waited, [2, 10])
        self.assertEqual(len(reads), 2)

    def test_15s_red_button_is_supported(self):
        # 现场 15:54：文案变为“点击后浏览15秒…”，按钮是红底“点击立即浏览”。
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.nodes = list(ET.parse(RETENTION15 + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.check_time = lambda: None
        calls, waits, reads = [], [], []
        r.phone = SimpleNamespace(
            last_image=Path(RETENTION15 + '.png').read_bytes(),
            foreground=lambda package: None,
            call=lambda *args: calls.append(args))
        r.wait = lambda seconds: waits.append(seconds)
        r.read = lambda **kwargs: reads.append(1)
        self.assertTrue(r.continue_ad_browse())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '539', '1128')])
        self.assertEqual(waits, [2, 15])
        self.assertEqual(len(reads), 2)

    def test_go_browse_button_variant(self):
        # 现场 19:48：同一挽留弹窗文案不变，按钮是“点击去浏览” (539,1128)。
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.nodes = list(ET.parse(RETENTION15B + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.check_time = lambda: None
        calls, waits = [], []
        r.phone = SimpleNamespace(
            last_image=Path(RETENTION15B + '.png').read_bytes(),
            foreground=lambda package: None,
            call=lambda *args: calls.append(args))
        r.wait = lambda seconds: waits.append(seconds)
        r.read = lambda **kwargs: None
        self.assertIsNone(r.ad_browse_entry())
        self.assertTrue(r.continue_ad_browse())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '539', '1128')])
        self.assertEqual(waits, [2, 15])

    def test_view_ad_details_variant(self):
        # 现场 20:06：按钮变为“查看广告详情” (540,1030)，点击一下即可领奖。
        base = 'artifacts/emulator_ad_view_details/latest'
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.check_time = lambda: None
        calls, waits = [], []
        r.phone = SimpleNamespace(
            last_image=Path(base + '.png').read_bytes(),
            foreground=lambda package: None,
            call=lambda *args: calls.append(args))
        r.wait = lambda seconds: waits.append(seconds)
        r.read = lambda **kwargs: None
        self.assertIsNone(r.ad_browse_entry())
        self.assertTrue(r.continue_ad_browse())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '540', '1030')])
        self.assertEqual(waits, [2, 15])

    def test_color_animation_does_not_block_continue(self):
        # 按钮颜色会随主题/动画变化，文本唯一时应继续点击，不能误停。
        r, calls, waited, reads = self.make_runner()
        out = BytesIO()
        Image.new('RGB', (1080, 1920), 'white').save(out, format='PNG')
        r.phone.last_image = out.getvalue()
        self.assertTrue(r.continue_ad_browse())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '544', '1110')])

    def test_return_flow_continues_once_then_abandons(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.active_package = lambda: b.PACKAGE
        r.phone = SimpleNamespace(call=lambda *a: None, foreground=lambda p: None,
                                  last_image=b'')
        continued, abandoned = [], []
        r.at_task_page = lambda: bool(abandoned)
        r.read = lambda **kwargs: None
        r.texts = ['点击广告浏览10秒可获得奖励', '点击继续浏览', '放弃领取']
        r.nodes = []
        r.continue_ad_browse = lambda: (continued.append(1) or True)
        r.abandon_ad_reward = lambda: (abandoned.append(1) or True)
        r.return_to_task(max_steps=5)
        self.assertEqual(len(continued), 1)
        self.assertEqual(len(abandoned), 1)

    def test_run_startup_continues_retention_dialog(self):
        retention = load(RETENTION)
        coin = load('artifacts/emulator_welfare/latest')
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.rounds = 1
        r.deadline = None
        r.control = None
        frames = [(retention.texts, retention.nodes, retention.phone.last_image),
                  (coin.texts, coin.nodes, coin.phone.last_image)]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            texts, nodes, image = frames.pop(0)
            r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        r.wait = lambda seconds: None
        r.check_time = lambda: None
        continued, recovered = [], []
        r.continue_ad_browse = lambda: (continued.append(1) or True)
        r.at_task_page = lambda: bool(recovered)
        r.return_to_task = lambda: recovered.append(1)
        r.prepare_entry = lambda: None
        r.run()
        self.assertEqual(len(continued), 1)
        self.assertEqual(len(recovered), 1)


if __name__ == '__main__':
    unittest.main()
