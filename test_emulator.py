"""回归：模拟器 1080×1920、Android 14 下的按钮与关闭叉号适配。

现场来自 LDPlayer 运行中的 QQ 音乐 20.7.5.8 金币中心：
  - 截图 1080×1920，而真机校准基准是 1260×2800
  - OCR 结果保存在 artifacts/emulator_coin/latest.xml / latest.png
  - “看视频”为亮橙色按钮；(879,1634) 的“领金币”属于限时下载任务行，必须跳过
"""
import tempfile
import unittest
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from PIL import Image, ImageDraw
import browse_coins as b
from qqmusic_adb import Phone

COIN = 'artifacts/emulator_coin/latest'
REWARD = 'artifacts/emulator_reward/latest.png'
CHEST = 'artifacts/emulator_chest/latest'
BONUS = 'artifacts/emulator_bonus/latest'
AD_PAGE = 'artifacts/emulator_ad/latest'
HOME = 'artifacts/emulator_home/latest'
WELFARE = 'artifacts/emulator_welfare/latest'
MINE = 'artifacts/emulator_mine/latest'
THIN = 'artifacts/emulator_reward_thin/latest'
REWARD_DONE = 'artifacts/emulator_reward_done/latest'
GARBLED = 'artifacts/emulator_reward_garbled/latest'
DUAL_CTA = 'artifacts/emulator_ad_dual_cta/latest'
LOGIN = 'artifacts/emulator_login/latest'
BALANCE_W = 'artifacts/emulator_balance_w/latest'
BONUS_RETRY = 'artifacts/emulator_bonus_retry/latest'
AD_BLANK = 'artifacts/emulator_ad_blank/latest'
AD_ACTIVITY = 'com.tencent.qqmusic/com.tencentmusic.ad.tmead.core.activity.TMECoreActivity'
QQ_ACTIVITY = 'com.tencent.qqmusic/com.tencent.qqmusic.activity.AppStarterActivity'


def draw_cross(size, center, length=20, width=7):
    im = Image.new('RGB', size, 'black')
    draw = ImageDraw.Draw(im)
    cx, cy = center
    draw.line((cx-length, cy-length, cx+length, cy+length), fill='white', width=width)
    draw.line((cx-length, cy+length, cx+length, cy-length), fill='white', width=width)
    out = BytesIO()
    im.save(out, format='PNG')
    return out.getvalue()


def coin_runner():
    r = b.Runner.__new__(b.Runner)
    r.nodes = list(ET.parse(COIN + '.xml').getroot().iter('node'))
    r.texts = [n.get('text', '') for n in r.nodes]
    r.phone = SimpleNamespace(last_image=Path(COIN + '.png').read_bytes())
    r.category = b.CATEGORY_ORDER[0]
    r.finished_categories = set()
    r.dry_run = False
    r.read = lambda **kwargs: None
    return r


class EmulatorCoinPage(unittest.TestCase):
    def test_screen_size_is_1080x1920(self):
        self.assertEqual(coin_runner().screen_size(), (1080, 1920))

    def test_video_button_found_and_download_row_skipped(self):
        r = coin_runner()
        self.assertEqual([(n.get('text'), b.bounds(n)) for n in r.candidates()],
                         [('看视频', (855, 849, 953, 880))])

    def test_category_entry_uses_relative_row_matching(self):
        r = coin_runner()
        self.assertEqual([n.get('text') for n in r.category_entries()], ['看视频'])

    def test_prepare_entry_selects_video_task(self):
        r = coin_runner()
        self.assertEqual(r.prepare_entry().get('text'), '看视频')

    def test_top_text_uses_scaled_cutoff(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = [ET.Element('node', text='顶部提示', bounds='[0,250][100,300]'),
                   ET.Element('node', text='页面中部', bounds='[0,550][100,600]')]
        r.phone = SimpleNamespace(last_image=draw_cross((1080, 1920), (540, 1611)))
        self.assertEqual(r.top_text(), '顶部提示')


class ScaledCross(unittest.TestCase):
    def test_close_cross_on_1080x1920(self):
        found = b.close_cross(draw_cross((1080, 1920), (540, 1611)), (540, 1611))
        self.assertLessEqual(abs(found[0]-540), 6)
        self.assertEqual(found[1], 1611)

    def test_popup_close_found_near_expected_center(self):
        found = b.find_popup_close(draw_cross((1080, 1920), (540, 1611)), (540, 1611))
        self.assertIsNotNone(found)

    def test_ad_close_on_1080x1920(self):
        found = b.find_ad_close(draw_cross((1080, 1920), (996, 200)))
        self.assertIsNotNone(found)
        self.assertGreater(found[0], 900)
        self.assertLess(found[1], 300)

    def test_ad_close_on_resized_real_frame(self):
        # 把真机广告页缩到模拟器尺寸，验证比例换算后的搜索仍能命中右上角叉号。
        resized = Image.open('artifacts/now_ad.png').convert('RGB').resize((1080, 1920))
        out = BytesIO()
        resized.save(out, format='PNG')
        found = b.find_ad_close(out.getvalue())
        self.assertIsNotNone(found)
        self.assertGreater(found[0], 900)
        self.assertLess(found[1], 300)

    def test_coin_center_has_no_ad_close(self):
        self.assertIsNone(b.find_ad_close(Path(COIN + '.png').read_bytes()))


class RealPopupCross(unittest.TestCase):
    """现场截图 artifacts/emulator_reward/latest.png：

    1080×1920 的“恭喜您获得360金币”弹窗，叉号在卡片正下方、
    屏幕水平中央 (540,1701)，而按真机比例换算的中心是 (540,1611)。
    卡片上的礼物蝴蝶结也有一处形似 X 的白点 (579,1373)，不能误选。
    """

    def test_reward_popup_cross_found_below_scaled_center(self):
        found = b.find_popup_close(Path(REWARD).read_bytes(), (540, 1611))
        self.assertIsNotNone(found)
        self.assertLessEqual(abs(found[0] - 540), 6)
        self.assertTrue(1690 <= found[1] <= 1715, found)

    def test_close_cross_confirms_real_popup(self):
        found = b.find_popup_close(Path(REWARD).read_bytes(), (540, 1611))
        x, y = b.close_cross(Path(REWARD).read_bytes(), found)
        self.assertLessEqual(abs(x - 540), 6)
        self.assertTrue(1690 <= y <= 1715, (x, y))

    def test_coin_center_has_no_popup_close(self):
        # 金币中心也有大量白色图标，不能凭空找出弹窗叉号。
        self.assertIsNone(b.find_popup_close(Path(COIN + '.png').read_bytes(), (540, 1611)))


class EmulatorAdPage(unittest.TestCase):
    """现场截图 artifacts/emulator_ad/latest.png：

    TMECore 全屏广告页顶部只有“跳过”，没有右上角 X；
    底部 CTA 位于 (358,1773)-(733,1805)，不能当顶部提示忽略。
    """

    def make_runner(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(AD_PAGE + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(AD_PAGE + '.png').read_bytes())
        return r

    def test_bottom_cta_is_selected_with_15_seconds(self):
        node, seconds = self.make_runner().ad_browse_entry()
        self.assertEqual(seconds, 15)
        self.assertEqual(b.bounds(node), (358, 1773, 733, 1805))

    def test_top_text_skip_is_used_as_exit(self):
        r = self.make_runner()
        self.assertEqual(b.ad_exit_point(r.nodes, r.screen_size()[1]), (443, 125))

    def test_return_to_task_completes_cta_before_skip(self):
        # 15 秒奖励广告不能直接跳过，否则丢奖励并卡在落地页；应先点底部 CTA。
        r = self.make_runner()
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.last_activity = AD_ACTIVITY
        r.active_package = lambda: b.PACKAGE
        calls = []
        r.phone.foreground = lambda package: None
        r.phone.call = lambda *args: calls.append(args)
        r.read = lambda **kwargs: None
        taps = lambda: [c for c in calls if c[:3] == ('shell', 'input', 'tap')]
        r.at_task_page = lambda: bool(taps())
        r.return_to_task(max_steps=3)
        self.assertEqual(taps(), [('shell', 'input', 'tap', '545', '1789')])
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'keyevent')], [])


class OcrTitleTolerance(unittest.TestCase):
    """现场故障（2026-10-23 12:47 实跑）：

    看视频完成后，32 金币弹窗盖住顶部标题，OCR 把“金币中心”
    读成“金币中”，脚本因此拒绝确认奖励，空等到超时。
    安全边界仍由包名 + Activity 保证：广告 Activity 永远不确认。
    """

    def reward_runner(self, activity, texts):
        r = b.Runner.__new__(b.Runner)
        r.texts = texts
        r.before_balance = None
        r.phone = SimpleNamespace(last_image=Path(REWARD).read_bytes())
        r.active_activity = lambda: activity
        r.balance = lambda: None
        r.records = []
        return r

    def test_reward_confirmed_when_title_loses_last_char(self):
        r = self.reward_runner('com.tencent.qqmusic/com.tencent.qqmusic.activity.AppStarterActivity',
                               ['〈14．25w金币中，44．25元', '0金币收益', '恭喜您获得32金币'])
        with tempfile.TemporaryDirectory() as directory:
            r.output = Path(directory)
            self.assertIsNone(r.finish_reward())
            self.assertEqual(r.finish_reward(), 32)
            self.assertEqual(r.records[0]['displayed_reward'], 32)

    def test_ad_activity_never_confirms_reward(self):
        r = self.reward_runner(AD_ACTIVITY, ['恭喜您获得32金币'])
        with tempfile.TemporaryDirectory() as directory:
            r.output = Path(directory)
            self.assertIsNone(r.finish_reward())
            self.assertEqual(r.records, [])

    def test_prepare_entry_accepts_misread_title_and_finds_x(self):
        r = b.Runner.__new__(b.Runner)
        r.texts = ['〈14．25w金币中，44．25元', '恭喜您获得360金币', '浏览巧秒再领210金币']
        r.nodes = []
        r.dry_run = True
        r.category = b.CATEGORY_ORDER[0]
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.read = lambda **kwargs: None
        r.active_activity = lambda: ('com.tencent.qqmusic/'
                                     'com.tencent.qqmusic.activity.AppStarterActivity')
        image = Path(REWARD).read_bytes()
        r.phone = SimpleNamespace(last_image=image, call=lambda *a: image,
                                  screenshot=lambda: image,
                                  foreground=lambda p: None)
        # 试运行会在关闭前停下；能量到这一步说明标题缺字没有触发拒跑。
        self.assertIsNone(r.prepare_entry())


class ChestOverlay(unittest.TestCase):
    """现场浮层（2026-10-23 12:52）：

    关掉 32 金币弹窗后，金币中心出现“等待期间看广告额外领金币 /
    倒计时 00:20 后继续开宝箱”。倒计时归零后浮层仍不消失，
    挡住任务列表，只能点底部中央的 X 关闭。
    """

    def test_overlay_text_is_detected(self):
        r = b.Runner.__new__(b.Runner)
        r.texts = [n.get('text', '') for n in
                   ET.parse(CHEST + '.xml').getroot().iter('node')]
        self.assertTrue(r.chest_overlay())

    def test_overlay_cross_is_found_at_bottom_center(self):
        found = b.find_popup_close(Path(CHEST + '.png').read_bytes(), (540, 1611))
        self.assertIsNotNone(found)
        self.assertLessEqual(abs(found[0] - 540), 6)
        # 粗笔画叉号的真实中心约 (539,1685)，外圈白环半径约 46。
        self.assertTrue(1665 <= found[1] <= 1705, found)

    def test_overlay_close_cross_refines_to_x_center(self):
        raw = Path(CHEST + '.png').read_bytes()
        found = b.find_popup_close(raw, (540, 1611))
        x, y = b.close_cross(raw, found)
        self.assertLessEqual(abs(x - 539), 6)
        self.assertTrue(1670 <= y <= 1700, (x, y))

    def test_prepare_entry_closes_overlay_then_finds_video(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.active_activity = lambda: ('com.tencent.qqmusic/'
                                     'com.tencent.qqmusic.activity.AppStarterActivity')
        chest_nodes = list(ET.parse(CHEST + '.xml').getroot().iter('node'))
        coin_nodes = list(ET.parse(COIN + '.xml').getroot().iter('node'))
        frames = [
            ([n.get('text', '') for n in chest_nodes], chest_nodes,
             Path(CHEST + '.png').read_bytes()),
            ([n.get('text', '') for n in coin_nodes], coin_nodes,
             Path(COIN + '.png').read_bytes()),
        ]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            if frames:
                texts, nodes, image = frames.pop(0)
                r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        entry = r.prepare_entry()
        self.assertEqual(entry.get('text'), '看视频')
        self.assertEqual(len(closed), 1)
        self.assertTrue(1670 <= closed[0][1] <= 1700, closed)


class OcrBonusEntry(unittest.TestCase):
    """现场截图 artifacts/emulator_bonus/latest.png：

    35 金币奖励弹窗里的追加按钮文字是“浏览15秒再领155金币”，
    OCR 读成“浏览巧秒再领巧5金币”；仍应按已校准的 15 秒追加奖励处理。
    """

    def make_runner(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(BONUS + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(BONUS + '.png').read_bytes())
        return r

    def test_misread_bonus_button_is_found_with_15_seconds(self):
        entry = self.make_runner().bonus_entry()
        self.assertIsNotNone(entry)
        self.assertEqual(entry.get('text'), '浏览巧秒再领巧5金币')
        self.assertEqual(entry.get('bonus-seconds'), '15')


class ThinPopupCross(unittest.TestCase):
    """现场截图 artifacts/emulator_reward_thin/latest.png：

    120 金币领奖弹窗底部是细笔画白 X，外面一圈白环被红色红包染成粉灰，
    按纯白阈值找不到圆环；X 中心在 (540,1407)，也不在旧的 4 像素扫描网格上。
    """

    def make_runner(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(THIN + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(THIN + '.png').read_bytes())
        return r

    def test_thin_cross_is_found_and_refined(self):
        raw = Path(THIN + '.png').read_bytes()
        found = b.find_popup_close(raw, (540, 1611))
        self.assertIsNotNone(found, '细笔画叉号未识别')
        self.assertLessEqual(abs(found[0] - 540), 6)
        self.assertTrue(1395 <= found[1] <= 1420, found)
        x, y = b.close_cross(raw, found)
        self.assertLessEqual(abs(x - 540), 6)
        self.assertTrue(1395 <= y <= 1420, (x, y))

    def test_overlay_dimmed_video_button_is_not_tappable(self):
        r = self.make_runner()
        self.assertEqual(r.candidates(), [])

    def test_unmatched_bonus_falls_through_to_close(self):
        r = self.make_runner()
        self.assertIsNone(r.bonus_entry())

    def test_prepare_entry_closes_thin_popup_then_finds_video(self):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        thin_nodes = list(ET.parse(THIN + '.xml').getroot().iter('node'))
        welfare_nodes = list(ET.parse(WELFARE + '.xml').getroot().iter('node'))
        frames = [
            ([n.get('text', '') for n in thin_nodes], thin_nodes,
             Path(THIN + '.png').read_bytes()),
            ([n.get('text', '') for n in welfare_nodes], welfare_nodes,
             Path(WELFARE + '.png').read_bytes()),
        ]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            if frames:
                texts, nodes, image = frames.pop(0)
                r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        entry = r.prepare_entry()
        self.assertEqual(entry.get('text'), '看视频')
        self.assertEqual(len(closed), 1)
        self.assertTrue(1395 <= closed[0][1] <= 1420, closed)


class WatchedPopupCross(unittest.TestCase):
    """现场截图 artifacts/emulator_reward_done/latest.png：

    “观看完成 +79 金币”弹窗比领奖弹窗更矮，叉号中心在 (540,1207)，
    约 63% 屏高，落在旧扫描带 0.64h 的上方；奖励文字的数字与“金币”之间带空格。
    """

    def make_runner(self, texts=None):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(REWARD_DONE + '.xml').getroot().iter('node'))
        r.texts = texts if texts is not None else [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(REWARD_DONE + '.png').read_bytes())
        return r

    def prepare_runner(self, texts=None):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        done_nodes = self.make_runner().nodes
        done_texts = texts if texts is not None else [
            n.get('text', '') for n in done_nodes]
        welfare_nodes = list(ET.parse(WELFARE + '.xml').getroot().iter('node'))
        frames = [
            (done_texts, done_nodes, Path(REWARD_DONE + '.png').read_bytes()),
            ([n.get('text', '') for n in welfare_nodes], welfare_nodes,
             Path(WELFARE + '.png').read_bytes()),
        ]
        r.phone = SimpleNamespace(last_image=frames[0][2])

        def read(**kwargs):
            if frames:
                texts, nodes, image = frames.pop(0)
                r.texts, r.nodes, r.phone.last_image = list(texts), nodes, image
        r.read = read
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        return r, closed

    def test_cross_above_old_scan_band_is_found(self):
        raw = Path(REWARD_DONE + '.png').read_bytes()
        found = b.find_popup_close(raw, (540, 1344))
        self.assertIsNotNone(found, '观看完成弹窗叉号未识别')
        self.assertLessEqual(abs(found[0] - 540), 6)
        self.assertTrue(1196 <= found[1] <= 1218, found)
        x, y = b.close_cross(raw, found)
        self.assertLessEqual(abs(x - 540), 6)
        self.assertTrue(1196 <= y <= 1218, (x, y))

    def test_reward_amount_accepts_space_before_unit(self):
        self.assertEqual(b.reward_amount(['观看完成', '+79 金币']), 79)

    def test_overlay_dimmed_page_has_no_tappable_video(self):
        self.assertEqual(self.make_runner().candidates(), [])

    def test_prepare_entry_closes_watched_popup_then_finds_video(self):
        r, closed = self.prepare_runner()
        entry = r.prepare_entry()
        self.assertEqual(entry.get('text'), '看视频')
        self.assertEqual(len(closed), 1)
        self.assertTrue(1196 <= closed[0][1] <= 1218, closed)

    def test_unreadable_amount_still_closes_watched_popup(self):
        texts = [text if text != '+79 金币' else '+七九金币'
                 for text in [n.get('text', '') for n in self.make_runner().nodes]]
        r, closed = self.prepare_runner(texts)
        entry = r.prepare_entry()
        self.assertEqual(entry.get('text'), '看视频')
        self.assertEqual(len(closed), 1)


class GenericChooser(unittest.TestCase):
    def make_runner(self, labels, chooser='com.android.intentresolver'):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.clock = lambda: 1000.0
        calls = []
        r.phone = SimpleNamespace(call=lambda *a: calls.append(a), foreground=lambda p: None)
        packages = iter([chooser, 'com.example.ad'])
        r.active_package = lambda: next(packages)
        r.texts = ['打开方式'] + labels
        r.nodes = [ET.Element('node', text=text, bounds='[%d,800][%d,860]' % (100, 300))
                   for text in r.texts]
        r.read = lambda **kwargs: None
        r.return_to_task = lambda: None
        return r, calls

    def test_intent_resolver_taps_open_once(self):
        r, calls = self.make_runner(['仅此一次'])
        r.return_from_detail(0)
        taps = [c for c in calls if c[:3] == ('shell', 'input', 'tap')]
        self.assertEqual(taps, [('shell', 'input', 'tap', '200', '830')])

    def test_ambiguous_chooser_stops_without_tapping(self):
        r, calls = self.make_runner(['仅此一次', '仅打开一次'])
        with self.assertRaises(b.AutomationError):
            r.return_from_detail(0)
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')], [])

    def test_no_open_once_button_stops(self):
        r, calls = self.make_runner(['打开'])
        with self.assertRaises(b.AutomationError):
            r.return_from_detail(0)
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')], [])


class BonusColorRetry(unittest.TestCase):
    """现场 2026-10-24 10:23：奖励弹窗切换瞬间按钮短暂变暗，
    颜色校验一次失败就停止；前后帧实际都是亮橙色。"""

    def make_runner(self, frames):
        r = b.Runner.__new__(b.Runner)
        r.dry_run = False
        r.check_time = lambda: None
        r.nodes = list(ET.parse(BONUS_RETRY + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        node = next(n for n in r.nodes if n.get('text', '').startswith('浏览'))
        waits, calls = [], []
        r.wait = lambda seconds: waits.append(seconds)
        r.phone = SimpleNamespace(screenshot=lambda: frames.pop(0),
                                  foreground=lambda package: None,
                                  call=lambda *args: calls.append(args))
        return r, node, calls, waits

    def white_frame(self):
        out = BytesIO()
        with Image.open(BONUS_RETRY + '.png') as im:
            Image.new('RGB', im.size, 'white').save(out, format='PNG')
        return out.getvalue()

    def test_retries_animation_frame_then_taps(self):
        orange = Path(BONUS_RETRY + '.png').read_bytes()
        r, node, calls, waits = self.make_runner([self.white_frame(), orange])
        r.tap(node)
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '540', '998')])
        self.assertEqual(waits[0], .6)

    def test_persistent_color_change_stops(self):
        r, node, calls, waits = self.make_runner(
            [self.white_frame() for _ in range(3)])
        with self.assertRaises(b.AutomationError):
            r.tap(node)
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')], [])


class RecoverLoading(unittest.TestCase):
    """现场 14:37：点“首页”后标签栏还在加载，复查一次就判失败；
    多等两秒页面已回到金币中心。"""

    def test_waits_for_welfare_header_then_coin_center(self):
        r = b.Runner.__new__(b.Runner)
        home_texts = ['推荐', '首页', '我的']
        r.texts = list(home_texts)
        r.nodes = [ET.Element('node', text='首页', bounds='[98,1880][132,1904]'),
                   ET.Element('node', text='我的', bounds='[948,1880][982,1904]')]
        r.phone = SimpleNamespace(last_image=Path(WELFARE + '.png').read_bytes(),
                                  foreground=lambda package: None)
        r.check_time = lambda: None
        taps, waits = [], []
        r.tap = lambda node: taps.append(node.get('text'))
        r.wait = lambda seconds: waits.append(seconds)
        r.active_package = lambda: b.PACKAGE
        frames = [home_texts, ['金币中心', '看视频领金币']]

        def read(**kwargs):
            r.texts = list(frames.pop(0))
            r.nodes = []
        r.read = read
        self.assertTrue(r.recover_from_home())
        self.assertEqual(taps, ['首页'])
        self.assertGreaterEqual(waits.count(2), 2)


class ScrollLoading(unittest.TestCase):
    """从首页进入福利后可能先显示骨架，scroll_page 必须等内容出现再滑。"""

    def test_waits_for_coin_center_content(self):
        r = b.Runner.__new__(b.Runner)
        r.texts = ['首页', '我的']
        r.nodes = []
        r.check_time = lambda: None
        r.phone = SimpleNamespace(
            last_image=Path(WELFARE + '.png').read_bytes(),
            foreground=lambda package: None)
        calls, waits = [], []
        r.phone.call = lambda *args: calls.append(args)
        r.wait = lambda seconds: waits.append(seconds)
        frames = [
            (['首页', '我的']),
            (['金币收益', '赚金币', '看视频领金币']),
            (['金币收益', '赚金币', '看视频领金币']),
        ]

        def read(**kwargs):
            r.texts = list(frames.pop(0))
            r.nodes = []
        r.read = read
        r.scroll_page('down')
        self.assertIn(2, waits)
        swipes = [c for c in calls if c[:3] == ('shell', 'input', 'swipe')]
        self.assertEqual(swipes, [('shell', 'input', 'swipe',
                                   '540', '1574', '540', '806', '550')])


class ChestBonus(unittest.TestCase):
    """现场 17:23：开宝箱浮层有“浏览广告+100金币”，旧逻辑找不到 X 就停。"""

    def test_bonus_button_tapped_and_browsed(self):
        base = 'artifacts/emulator_chest_bonus/latest'
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.dry_run = False
        r.check_time = lambda: None
        calls, browsed = [], []
        r.phone = SimpleNamespace(last_image=Path(base + '.png').read_bytes(),
                                  foreground=lambda package: None,
                                  call=lambda *args: calls.append(args))
        r.return_from_detail = lambda seconds: browsed.append(seconds)
        self.assertTrue(r.chest_ad_bonus())
        self.assertEqual([c for c in calls if c[:3] == ('shell', 'input', 'tap')],
                         [('shell', 'input', 'tap', '540', '983')])
        self.assertEqual(len(browsed), 1)


class FlipCardPopup(unittest.TestCase):
    """现场 20:29：翻卡弹窗“当前翻出8金币 / 继续翻十位”，需要连续翻三次。"""

    def test_flips_three_times(self):
        base = 'artifacts/emulator_flip_popup/latest'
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
        self.assertTrue(r.flip_card_popup())
        taps = [c for c in calls if c[:3] == ('shell', 'input', 'tap')]
        self.assertEqual(len(taps), 3)
        self.assertTrue(all(c[3:] == ('540', '1080') for c in taps), taps)


class FlipCardButtons(unittest.TestCase):
    """现场 2026-10-28 15:14：第三步显示“浏览广告重翻个位卡”，
    旧逻辑只认“继续翻X位”，第一次翻完就把弹窗关掉了。"""

    def test_primary_and_ad_bonus_buttons_are_flips(self):
        self.assertTrue(b.FLIP_PRIMARY.fullmatch('继续翻十位'))
        self.assertTrue(b.FLIP_PRIMARY.fullmatch('继续翻百位'))
        self.assertTrue(b.FLIP_PRIMARY.fullmatch('继续翻个位'))
        self.assertTrue(b.FLIP_BONUS.fullmatch('浏览广告重翻个位卡'))
        self.assertTrue(b.FLIP_BONUS.fullmatch('浏览广告重翻十位卡'))

    def test_background_text_is_not_a_flip_button(self):
        self.assertIsNone(b.FLIP_PRIMARY.fullmatch('看视频继续翻卡，'))
        self.assertIsNone(b.FLIP_BUTTON.fullmatch('看视频继续翻卡，'))


class ChestOverlayStuck(unittest.TestCase):
    """现场 19:43：X 在 (540,1363)，细笔画不在掩码网格上，需要竖条兜底。"""

    def test_vertical_fallback_closes_overlay(self):
        base = 'artifacts/emulator_chest_stuck/latest'
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        self.assertTrue(r.chest_overlay())
        r.dry_run = True
        r.check_time = lambda: None
        r.wait = lambda seconds: None
        r.read = lambda **kwargs: None
        r.phone = SimpleNamespace(last_image=Path(base + '.png').read_bytes())
        closed = []
        r.close = lambda center, **kwargs: closed.append(center)
        self.assertTrue(r.close_chest_overlay())
        self.assertEqual(len(closed), 1)
        self.assertLessEqual(abs(closed[0][0] - 540), 4)
        self.assertLessEqual(abs(closed[0][1] - 1363), 4)


class BlankAdPage(unittest.TestCase):
    """现场 2026-10-26 11:52：GDT 广告只渲染上半屏，下半屏全白；
    天空色上出现假 X (1020,232)，脚本反复点击原地循环。"""

    def test_blank_lower_half_detected(self):
        self.assertTrue(b.blank_ad_page(Path(AD_BLANK + '.png').read_bytes()))

    def test_normal_ad_is_not_blank(self):
        self.assertFalse(b.blank_ad_page(Path(AD_PAGE + '.png').read_bytes()))


class BalanceDisplay(unittest.TestCase):
    """余额以 12.28w 紧凑格式显示时，也要能作为“静默到账”的进度依据。"""

    def test_compact_w_balance(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(BALANCE_W + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(BALANCE_W + '.png').read_bytes())
        self.assertEqual(r.balance_display(), 122800)


class LoginPage(unittest.TestCase):
    """现场 2026-10-24 10:06：新设备配置下 QQ 音乐未登录，
    点“领现金”直接进入 LoginActivity；金币任务依赖账号。"""

    def make_runner(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(LOGIN + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(LOGIN + '.png').read_bytes(),
                                  foreground=lambda package: None)
        return r

    def test_login_page_detected(self):
        self.assertTrue(self.make_runner().login_page())

    def test_run_stops_with_clear_error(self):
        r = self.make_runner()
        r.read = lambda **kwargs: None
        with self.assertRaises(b.AutomationError) as ctx:
            r.run()
        self.assertIn('未登录', str(ctx.exception))


class RewardAmountRepair(unittest.TestCase):
    """现场 2026-10-23 20:09：实际 1199 金币被 OCR 读成“H99”，
    弹窗无法识别、追加按钮也不会出现；放大标题行后能读回 1199。"""

    def make_runner(self, ocr_rows):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(GARBLED + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(GARBLED + '.png').read_bytes(),
                                  ocr_rows=ocr_rows)
        return r

    def test_garbled_amount_is_repaired_from_upscaled_title(self):
        calls = []

        def rows(image):
            calls.append(image)
            return [{'text': '恭 喜 您 获 得 1199 金 币', 'bounds': [0, 0, 100, 30]}]
        r = self.make_runner(rows)
        self.assertTrue(r.repair_reward_title())
        self.assertEqual(b.reward_amount(r.texts), 1199)
        self.assertEqual(len(calls), 1)

    def test_plain_amount_skips_extra_ocr(self):
        r = self.make_runner(lambda image: self.fail('正常金额不应再次 OCR'))
        title = next(n for n in r.nodes if '恭喜您获得' in n.get('text', ''))
        title.set('text', '恭喜您获得1199金币')
        r.texts = [n.get('text', '') for n in r.nodes]
        self.assertFalse(r.repair_reward_title())

    def test_garbled_amount_retries_with_larger_upscale(self):
        """现场 2026-10-26 11:40：150 被读成“巧0”，2 倍放大仍读错、3 倍才正确。"""
        calls = []

        def rows(image):
            calls.append(image)
            text = '恭喜您获得巧0金币' if len(calls) == 1 else '恭喜您获得150金币'
            return [{'text': text, 'bounds': [0, 0, 100, 30]}]
        r = self.make_runner(rows)
        title = next(n for n in r.nodes if '恭喜您获得' in n.get('text', ''))
        title.set('text', '恭喜您获得巧0金币')
        r.texts = [n.get('text', '') for n in r.nodes]
        self.assertTrue(r.repair_reward_title())
        self.assertEqual(b.reward_amount(r.texts), 150)
        self.assertEqual(len(calls), 2)

    def test_still_unreadable_amount_is_not_truncated(self):
        r = self.make_runner(lambda image: [
            {'text': '恭喜您获得H99金币', 'bounds': [0, 0, 100, 30]}])
        self.assertFalse(r.repair_reward_title())
        self.assertIsNone(b.reward_amount(r.texts))


class DualBrowseCta(unittest.TestCase):
    """现场 2026-10-23 20:17：广告页同时有说明文字“点击后浏览10秒可获得奖励哦”
    和实际按钮“点击浏览10秒”，旧逻辑按“按钮不唯一”停止。"""

    def make_runner(self):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(DUAL_CTA + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(DUAL_CTA + '.png').read_bytes())
        return r

    def test_exact_browse_button_preferred(self):
        entry, seconds = self.make_runner().ad_browse_entry()
        self.assertEqual(entry.get('text'), '点击浏览10秒')
        self.assertEqual(seconds, 10)
        self.assertEqual(b.bounds(entry), (419, 1764, 614, 1800))

    def test_two_exact_buttons_still_stop(self):
        r = self.make_runner()
        r.nodes.append(ET.Element('node', text='点击浏览10秒',
                                  bounds='[419,1500][614,1536]'))
        r.texts.append('点击浏览10秒')
        with self.assertRaises(b.AutomationError):
            r.ad_browse_entry()


class ScreenshotValidation(unittest.TestCase):
    """模拟器 screencap 偶发返回空文件；必须重试并给出可操作的错误。"""

    def make_phone(self, results):
        p = Phone('adb', None)
        queue = list(results)

        def call(*args, **kwargs):
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        p.call = call
        return p

    def test_retries_empty_capture(self):
        valid = Path(COIN + '.png').read_bytes()
        p = self.make_phone([b'', valid])
        self.assertEqual(p.screenshot(attempts=2), valid)

    def test_persistent_empty_capture_stops_with_restart_hint(self):
        p = self.make_phone([b'', b.AutomationError('screencap failed')])
        with self.assertRaises(b.AutomationError) as ctx:
            p.screenshot(attempts=2)
        self.assertIn('重启模拟器', str(ctx.exception))


class DeviceSelection(unittest.TestCase):
    class FakePhone(Phone):
        def __init__(self, devices):
            super().__init__('adb', None)
            self.devices = devices

        def call(self, *args, **kwargs):
            return ('List of devices attached\n' + self.devices).encode()

    def test_prefers_emulator_when_phone_also_connected(self):
        p = self.FakePhone('ABC123\tdevice\nemulator-5554\tdevice\n')
        p.connect()
        self.assertEqual(p.serial, 'emulator-5554')

    def test_prefers_loopback_emulator(self):
        p = self.FakePhone('ABC123\tdevice\n127.0.0.1:16384\tdevice\n')
        p.connect()
        self.assertEqual(p.serial, '127.0.0.1:16384')

    def test_single_phone_still_selected(self):
        p = self.FakePhone('ABC123\tdevice\n')
        p.connect()
        self.assertEqual(p.serial, 'ABC123')

    def test_two_phones_still_require_serial(self):
        p = self.FakePhone('ABC123\tdevice\nXYZ789\tdevice\n')
        with self.assertRaises(b.AutomationError):
            p.connect()


class ActivityParsing(unittest.TestCase):
    def test_android14_focus_line(self):
        r = b.Runner.__new__(b.Runner)
        raw = (b'mCurrentFocus=Window{8fd4b0f u0 com.tencent.qqmusic/'
               b'com.tencentmusic.ad.tmead.core.activity.TMECoreActivity}')
        r.phone = SimpleNamespace(call=lambda *a: raw)
        self.assertEqual(r.active_activity(),
                         'com.tencent.qqmusic/com.tencentmusic.ad.tmead.core.activity.TMECoreActivity')

    def test_older_focus_without_user_id(self):
        r = b.Runner.__new__(b.Runner)
        r.phone = SimpleNamespace(call=lambda *a: b'mCurrentFocus=Window{8fd4b0f com.example/.MainActivity}')
        self.assertEqual(r.active_activity(), 'com.example/.MainActivity')


class WelfareCoinPage(unittest.TestCase):
    """现场截图 artifacts/emulator_welfare/latest.png：

    从首页“福利”标签进入的金币中心没有“金币中心”标题，顶部是
    “金币收益 / 赚金币 / 兑好礼”，任务行“看视频领金币 / 看视频”仍可识别。
    该页底部同样有“首页/视频/星光/我的”，不能被误判成首页。
    """

    def page_runner(self, base):
        r = b.Runner.__new__(b.Runner)
        r.nodes = list(ET.parse(base + '.xml').getroot().iter('node'))
        r.texts = [n.get('text', '') for n in r.nodes]
        r.phone = SimpleNamespace(last_image=Path(base + '.png').read_bytes())
        return r

    def test_welfare_variant_is_coin_center_without_title(self):
        r = self.page_runner(WELFARE)
        self.assertNotIn('金币中心', r.texts)
        self.assertTrue(r.coin_center_page())

    def test_welfare_variant_is_not_home(self):
        r = self.page_runner(WELFARE)
        self.assertFalse(r.is_qq_home())

    def test_new_home_is_not_coin_center(self):
        r = self.page_runner(HOME)
        self.assertTrue(r.is_qq_home())
        self.assertFalse(r.coin_center_page())

    def test_mine_tab_is_home_even_when_ocr_misses_nav(self):
        # 现场 OCR 漏掉了“我的”页底部导航文字，靠会员中心等内容特征兜底。
        r = self.page_runner(MINE)
        self.assertTrue(r.is_qq_home())
        self.assertFalse(r.coin_center_page())

    def test_mine_tab_without_nav_text_cannot_recover_safely(self):
        # 找不到底部“首页”标签时不能用固定坐标盲点，恢复直接失败。
        r = self.page_runner(MINE)
        r.active_package = lambda: b.PACKAGE
        self.assertIsNone(r.home_tab())
        self.assertFalse(r.recover_from_home())

    def test_task_page_accepts_welfare_variant(self):
        r = self.page_runner(WELFARE)
        r.active_package = lambda: b.PACKAGE
        self.assertTrue(r.at_task_page())

    def test_scrolled_task_list_stays_coin_center(self):
        # 顶部统计滚出屏幕后只剩任务类别标题，仍必须允许继续滚动和返回。
        r = b.Runner.__new__(b.Runner)
        r.texts = ['看视频领金币', '看视频', '浏览巧秒']
        r.nodes = []
        self.assertTrue(r.coin_center_page())

    def test_welfare_variant_prepare_entry_finds_video(self):
        r = self.page_runner(WELFARE)
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.dry_run = False
        r.read = lambda **kwargs: None
        self.assertEqual(r.prepare_entry().get('text'), '看视频')

    def test_missing_video_swipes_up_then_finds_entry(self):
        r = self.page_runner(WELFARE)
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.dry_run = False
        r.deadline = None
        r.wait = lambda seconds: None
        calls = []
        r.phone = SimpleNamespace(last_image=Path(WELFARE + '.png').read_bytes(),
                                  foreground=lambda p: None,
                                  call=lambda *a: calls.append(a))
        without_video = [n for n in r.nodes
                         if n.get('text') not in ('看视频','领金币','待领取')]
        frames = [(without_video, None), (r.nodes, None)]
        def read(**kwargs):
            if frames:
                nodes, _ = frames.pop(0)
                r.nodes = nodes
                r.texts = [n.get('text', '') for n in nodes]
        r.read = read
        entry = r.prepare_entry()
        self.assertEqual(entry.get('text'), '看视频')
        swipes = [c for c in calls if c[:3] == ('shell', 'input', 'swipe')]
        # “向上滑”是手指从下往上，先向上滑一次就应找到入口。
        self.assertEqual(swipes, [('shell', 'input', 'swipe', '540', '1574',
                                   '540', '806', '550')])


if __name__ == '__main__':
    unittest.main()
