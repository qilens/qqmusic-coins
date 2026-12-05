"""回归：详情页滑动时长、区域与禁滑包名名单。"""
import unittest
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
import browse_coins as b

@contextmanager
def deterministic_random(rng,random_value):
    """临时替换 random 模块的取值接口，让概率行为可重复。"""
    original=rng.random
    rng.random=random_value
    try:
        yield
    finally:
        rng.random=original

def make_runner(texts=('广告详情',),package=b.PACKAGE,size=(1260,2800)):
    """构造不触碰真机的 Runner；wait 推进虚拟时钟。"""
    r=b.Runner.__new__(b.Runner)
    r.dry_run=False;r.texts=list(texts);r.nodes=[]
    now=[1000.0]
    r.clock=lambda:now[0]
    r.wait=lambda seconds:now.__setitem__(0,now[0]+seconds)
    r.check_time=lambda:None
    r.read=lambda **kwargs:None
    r.active_package=lambda:package
    r.return_to_task=lambda:None
    buf=BytesIO();Image.new('RGB',size,'white').save(buf,format='PNG')
    calls=[]
    r.phone=SimpleNamespace(last_image=buf.getvalue(),call=lambda *a:calls.append(a),
                            foreground=lambda p:None)
    return r,calls

def swipes(calls):
    return [c for c in calls if c[:3]==('shell','input','swipe')]

class DetailSeconds(unittest.TestCase):
    def test_buffer_plus_random_fraction(self):
        values=[b.detail_seconds(15) for _ in range(5000)]
        self.assertTrue(all(16<=v<=18 for v in values))
        self.assertGreater(len(set(values)),4900)
    def test_scales_with_page_demand(self):
        for demand in (5,15,30,60):
            values=[b.detail_seconds(demand) for _ in range(500)]
            self.assertTrue(all(demand+1<=v<=demand+3 for v in values),demand)

class TapPoint(unittest.TestCase):
    def test_scattered_buttons_spread_inside_area(self):
        # 指定的四类按钮外加原有的了解详情，都应在各自区域内扩散。
        for text in ('了解详情','点击浏览15秒','立即预约','放弃福利','看视频'):
            node=ET.Element('node',text=text,bounds='[100,2400][300,2460]')
            points={b.tap_point(node) for _ in range(2000)}
            self.assertGreater(len(points),150,text)
            self.assertTrue(all(100<x<300 and 2400<y<2460 for x,y in points),text)

    def test_browse_button_matches_any_duration(self):
        for text in ('点击浏览15秒','点击浏览30秒','点击浏览5s'):
            node=ET.Element('node',text=text,bounds='[100,2400][300,2460]')
            self.assertGreater(len({b.tap_point(node) for _ in range(500)}),100,text)

    def test_other_buttons_stay_centred(self):
        for text in ('仅打开一次','领金币','观看下一条','金币中心','已获得奖励','下载安装'):
            node=ET.Element('node',text=text,bounds='[100,2400][300,2460]')
            self.assertEqual(b.tap_point(node),(200,2430),text)

    def test_tiny_button_falls_back_to_centre(self):
        for text in ('了解详情','看视频'):
            node=ET.Element('node',text=text,bounds='[10,20][12,22]')
            self.assertEqual(b.tap_point(node),(11,21),text)

class DetailScroll(unittest.TestCase):
    def test_swipes_stay_in_safe_band(self):
        r,calls=make_runner()
        top,bottom=int(2800*.28),int(2800*.72)
        for _ in range(300):
            r.detail_scroll()
        moves=swipes(calls)
        self.assertTrue(moves)
        for move in moves:
            self.assertTrue(all(top<=int(y)<=bottom for y in (move[4],move[6])),move)
            self.assertEqual(move[3],move[5])          # 固定中线，避免误触边缘返回手势
            self.assertIn(int(move[7]),(180,260,340,520))

    def test_both_directions_and_mixed_durations(self):
        r,calls=make_runner()
        for _ in range(300):
            r.detail_scroll()
        moves=swipes(calls)
        self.assertEqual({('向下' if int(m[6])>int(m[4]) else '向上') for m in moves},{'向上','向下'})
        self.assertGreater(len({m[7] for m in moves}),1)

    def test_scrolls_inside_third_party_app(self):
        # 跳转进入的第三方应用详情页同样要滑动；含系统自带浏览器。
        for package in ('com.taobao.idlefish','com.sankuai.meituan','com.example.ad',
                        'com.vivo.browser'):
            r,calls=make_runner(texts=('广告详情',),package=package)
            self.assertTrue(r.detail_scroll(),package)
            self.assertTrue(swipes(calls),package)

    def test_third_party_rereads_before_scrolling(self):
        # 不能沿用跳转前的旧识别结果，必须重新读取页面。
        r,calls=make_runner(package='com.example.ad')
        reads=[]
        r.read=lambda **kwargs:reads.append(kwargs)
        r.detail_scroll()
        self.assertEqual(reads,[{'allow_external':True}])

    def test_never_scrolls_system_or_download_pages(self):
        for package in ('com.android.vending','com.android.packageinstaller',
                        'com.android.permissioncontroller','com.vivo.appfilter',
                        'com.android.launcher3','com.android.systemui',
                        'com.android.inputmethod','com.bbk.launcher2'):
            r,calls=make_runner(package=package)
            self.assertFalse(r.detail_scroll(),package)
            self.assertEqual(swipes(calls),[])

    def test_blocklist_covers_risk_tokens(self):
        # 下载、权限、系统选择框、桌面、输入法等关键字必须都在拦截名单内。
        for token in ('installer','permissioncontroller','appfilter','launcher',
                      'systemui','inputmethod','com.android.'):
            self.assertTrue(b.UNSAFE_SCROLL.search('com.vivo.'+token),token)

    def test_never_scrolls_on_task_page_or_reward(self):
        for texts in (['金币中心','看视频领金币'],['金币中心','恭喜您获得120金币'],
                      ['金币中心','观看完成','+120金币']):
            r,calls=make_runner(texts)
            self.assertFalse(r.detail_scroll(),texts)
            self.assertEqual(swipes(calls),[])

    def test_never_scrolls_on_popup_pages(self):
        for texts in (['放弃福利'],['已获得奖励','金币中心']):
            r,calls=make_runner(texts)
            self.assertFalse(r.detail_scroll(),texts)
            self.assertEqual(swipes(calls),[])

    def test_third_party_task_page_still_blocked(self):
        # 第三方应用里若已回到金币中心或出现领奖弹窗，同样停止滑动。
        for texts in (['金币中心','看视频领金币'],['金币中心','恭喜您获得120金币']):
            r,calls=make_runner(texts=texts,package='com.example.ad')
            r.read=lambda **kwargs:None
            r.texts=list(texts)
            self.assertFalse(r.detail_scroll(),texts)
            self.assertEqual(swipes(calls),[])

    def test_dry_run_sends_nothing(self):
        r,calls=make_runner();r.dry_run=True
        self.assertFalse(r.detail_scroll())
        self.assertEqual(calls,[])

class Browsing(unittest.TestCase):
    def test_swipes_interleaved_and_returns(self):
        r,calls=make_runner()
        returned=[]
        r.return_to_task=lambda:returned.append(True)
        # 滑动是概率触发的，测试里固定随机源为“每次都触发”，
        # 否则会出现约 0.7% 的概率本轮一次都不滑，断言偶发失败。
        with deterministic_random(b.random,lambda:0.0):
            r.return_from_detail(16.5)
        moves=swipes(calls)
        # 每次都触发时，滑动次数只会顶到上限。
        self.assertEqual(len(moves),b.DETAIL_SWIPE_MAX)
        self.assertTrue(returned)

    def test_no_swipe_still_returns_cleanly(self):
        # 一次都不触发滑动时，停留时间照走，返回流程照常执行。
        r,calls=make_runner()
        returned=[]
        r.return_to_task=lambda:returned.append(True)
        with deterministic_random(b.random,lambda:0.999):
            r.return_from_detail(16.5)
        self.assertEqual(swipes(calls),[])
        self.assertTrue(returned)

    def test_swipes_never_overrun_the_stay(self):
        r,calls=make_runner()
        r.return_from_detail(16.2)
        # 停止前留出 2 秒余量，最后一次滑动后仍需走完返回流程。
        self.assertTrue(all(int(m[4])<=int(2800*.72) for m in swipes(calls)))
        self.assertTrue(all(int(m[6])<=int(2800*.72) for m in swipes(calls)))

    def test_pause_frozen_clock_still_ends(self):
        r,calls=make_runner()
        frozen=[500.0]
        r.clock=lambda:frozen[0]
        r.wait=lambda seconds:frozen.__setitem__(0,frozen[0]+seconds)
        r.return_from_detail(16.4)
        self.assertAlmostEqual(frozen[0]-500.0,16.4,delta=1.0)

if __name__=='__main__':unittest.main()