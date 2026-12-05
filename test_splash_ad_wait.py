"""回归：回到 QQ 音乐后停在开屏广告时只等待，不按返回。

现场来自 artifacts/gui-20261022-120455（停在开屏广告）与 gui-20261022-121433（退到首页）。
两次运行都是连按返回键把 QQ 音乐退过头，最终报“多次返回后仍未确认金币中心”停止。
"""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
import browse_coins as b

SPLASH = 'artifacts/gui-20261022-120455/latest'
HOME = 'artifacts/gui-20261022-121433/latest'
TASK = 'artifacts/scroll_daily/screen'

def load(base):
    r=b.Runner.__new__(b.Runner)
    r.nodes=list(ET.parse(base+'.xml').getroot().iter('node'))
    r.texts=[n.get('text','') for n in r.nodes]
    return r

class SplashDetection(unittest.TestCase):
    def test_real_splash_frame_detected(self):
        for base in (SPLASH,'artifacts/run-20261005-223457/latest'):
            r=load(base)
            self.assertTrue(r.is_splash_ad(),base)

    def test_home_frame_is_not_splash(self):
        r=load(HOME)
        self.assertFalse(r.is_splash_ad())

    def test_task_page_is_not_splash(self):
        r=load(TASK)
        self.assertFalse(r.is_splash_ad())

    def test_requires_both_skip_and_ad_markers(self):
        # 只有“跳过”没有广告特征时不算开屏广告，避免误判普通页面。
        r=b.Runner.__new__(b.Runner)
        r.texts=['首页','跳过']; r.nodes=[]
        self.assertFalse(r.is_splash_ad())
        # 只有广告特征没有“跳过”时也不算。
        r.texts=['倾斜手机或点击','跳转详情页或第三方应用']; r.nodes=[]
        self.assertFalse(r.is_splash_ad())

    def test_task_page_never_splash_even_with_skip(self):
        r=b.Runner.__new__(b.Runner)
        r.texts=['金币中心','看视频领金币','跳过']; r.nodes=[]
        self.assertFalse(r.is_splash_ad())

    def test_home_detection(self):
        self.assertTrue(load(HOME).is_qq_home())
        self.assertTrue(load('artifacts/gui-20261011-104952/latest').is_qq_home())
        self.assertFalse(load(SPLASH).is_qq_home())
        self.assertFalse(load(TASK).is_qq_home())

class SplashReturnFlow(unittest.TestCase):
    def runner(self, frames, packages):
        """按给定页面序列驱动 return_to_task，记录各类动作。"""
        r=b.Runner.__new__(b.Runner)
        r.dry_run=False;r.check_time=lambda:None
        waited=[]
        r.wait=lambda s:waited.append(s)
        calls=[]
        r.phone=SimpleNamespace(call=lambda *a:calls.append(a),foreground=lambda p:None,
                                last_image=Path(SPLASH+'.png').read_bytes())
        r.close=lambda c,**kwargs:None
        seq=iter(frames)
        def read(**kwargs):
            texts,boxes=next(seq)
            r.texts=list(texts)
            r.nodes=[ET.Element('node',text=t,bounds='[%d,%d][%d,%d]'%box)
                     for t,box in zip(texts,boxes)]
        r.read=read
        pkgs=iter(packages)
        r.active_package=lambda:next(pkgs)
        r.at_task_page=lambda:False
        return r,calls,waited

    def test_waits_instead_of_pressing_back(self):
        # 第 1 帧是开屏广告：应当等待，且不按返回键。
        splash=load(SPLASH)
        boxes=[b.bounds(n) for n in splash.nodes]
        r,calls,waited=self.runner([(splash.texts,boxes)]*12,[b.PACKAGE]*12)
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=2)
        taps=[c for c in calls if c[:3]==('shell','input','tap')]
        self.assertTrue(taps,'未点击开屏广告的跳过/退出')
        backs=[c for c in calls if c[:3]==('shell','input','keyevent')]
        self.assertEqual(backs,[],'停在开屏广告时不应按返回键')

    def test_waits_only_while_still_on_splash(self):
        # 开屏广告持续存在时可以重复等待，但全程都不按返回键。
        splash=load(SPLASH)
        boxes=[b.bounds(n) for n in splash.nodes]
        r,calls,waited=self.runner([(splash.texts,boxes)]*12,[b.PACKAGE]*12)
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=3)
        taps=[c for c in calls if c[:3]==('shell','input','tap')]
        self.assertTrue(waited or taps,'开屏广告既未点击跳过也未等待')
        backs=[c for c in calls if c[:3]==('shell','input','keyevent')]
        self.assertEqual(backs,[],'停在开屏广告时不应按返回键')

    def test_home_without_welfare_tab_stops_without_back(self):
        # 旧版首页没有“福利”标签，无法安全自救；只停止，不按返回也不空转 am start。
        home=load(HOME)
        boxes=[b.bounds(n) for n in home.nodes]
        r,calls,waited=self.runner([(home.texts,boxes)]*10,[b.PACKAGE]*10)
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=3)
        backs=[c for c in calls if c[:3]==('shell','input','keyevent')]
        self.assertEqual(backs,[],'退到首页时不应继续按返回键')
        self.assertEqual([c for c in calls if c[:3]==('shell','am','start')],[], 
                         '首页已在前台时 am start 无效，不应空转')

    def test_new_home_recovers_through_welfare_tab(self):
        # 新版首页顶部有“福利”，点它进入福利式金币中心（无“金币中心”标题）。
        home=load('artifacts/emulator_home/latest')
        welfare=load('artifacts/emulator_welfare/latest')
        r,calls,waited=self.runner(
            [(home.texts,[b.bounds(n) for n in home.nodes])] +
            [(welfare.texts,[b.bounds(n) for n in welfare.nodes])]*4,
            [b.PACKAGE]*6)
        # 首页坐标来自 1080×1920 模拟器截图，判定底部导航要用同尺寸画面。
        r.phone.last_image = Path('artifacts/emulator_home/latest.png').read_bytes()
        # runner() 默认把任务页固定为 False；恢复流程要按福利页真实判定。
        r.at_task_page = b.Runner.at_task_page.__get__(r)
        r.return_to_task(max_steps=3)
        taps=[c for c in calls if c[:3]==('shell','input','tap')]
        self.assertEqual(taps,[('shell','input','tap','641','163')],'应点击顶部福利标签')
        backs=[c for c in calls if c[:3]==('shell','input','keyevent')]
        self.assertEqual(backs,[],'恢复过程中不应按返回键')

    def test_normal_ad_still_uses_back_key(self):
        # 普通广告页（无跳过、无首页特征）仍按原逻辑用返回键。
        r,calls,waited=self.runner([(['广告详情','点击卡片'],
                                       [(0,800,100,900),(0,900,100,1000)])]*4,
                                   [b.PACKAGE]*4)
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=3)
        self.assertEqual([c for c in calls if c[:3]==('shell','input','keyevent')],
                         [('shell','input','keyevent','4')]*3)

if __name__=='__main__':unittest.main()