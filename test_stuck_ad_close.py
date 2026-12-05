"""回归：广告页拦截返回键时，改用右上角叉号关闭。

现场来自 artifacts/gui-20261016-211510 与 gui-20261016-211409：
两次运行都在浏览结束后连按 7 次返回键仍停在京东广告页，最终报错停止。
根因是广告顶部提示被 OCR 读成“爰恭喜获得奖励”，与硬编码的“已获得奖励”不匹配。
"""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
import browse_coins as b

STUCK = ('artifacts/gui-20261016-211510/latest',
         'artifacts/gui-20261016-211409/latest')

def load(base):
    r=b.Runner.__new__(b.Runner)
    r.nodes=list(ET.parse(base+'.xml').getroot().iter('node'))
    r.texts=[n.get('text','') for n in r.nodes]
    r.phone=SimpleNamespace(last_image=Path(base+'.png').read_bytes())
    return r

class RewardHintText(unittest.TestCase):
    def test_matches_ocr_variants(self):
        for text in ('恭喜已获得奖励','爰恭喜获得奖励','恭喜获得奖励','已获得奖励',
                     '奖励已恭喜','欢迎恭喜获得奖励'):
            self.assertTrue(b.AD_REWARD_HINT.search(text),text)

    def test_ignores_ordinary_words(self):
        for text in ('金币中心','看视频领金币','点击卡片','跳转详情页或第三方应用',
                     '恭喜发财','奖励已领取金币中心','今日次数已用完'):
            self.assertFalse(b.AD_REWARD_HINT.search(text),text)

    def test_qq_popup_is_separated(self):
        # QQ 音乐自身领奖弹窗虽然也含“恭喜…奖励”，但必须能被单独区分出来。
        for text in ('恭喜已获得奖励，继续做任务得额外奖励','恭喜您获得120金币'):
            self.assertTrue(b.QQ_REWARD_POPUP.search(text),text)
        self.assertFalse(b.QQ_REWARD_POPUP.search('爰恭喜获得奖励'))

class StuckFrames(unittest.TestCase):
    def test_real_stuck_frames_hit_hint_and_x(self):
        for base in STUCK:
            r=load(base)
            top='\n'.join(n.get('text','') for n in r.nodes if b.bounds(n)[3]<500)
            self.assertTrue(b.AD_REWARD_HINT.search(top),base)
            self.assertFalse(b.QQ_REWARD_POPUP.search('\n'.join(r.texts)),base)
            # 必须在第一个候选坐标就找到右上角叉号。
            x,y=b.close_cross(r.phone.last_image,(1162,292))
            self.assertGreater(x,1100)
            self.assertLess(y,400)

    def test_task_pages_never_look_like_ad_reward(self):
        for base in ('artifacts/scroll_daily/screen','artifacts/close_adapt/latest',
                     'artifacts/verify/screen'):
            r=load(base)
            top='\n'.join(n.get('text','') for n in r.nodes if b.bounds(n)[3]<500)
            self.assertFalse(b.AD_REWARD_HINT.search(top),base)

    def return_runner(self, frames):
        """return_to_task 的离线替身：按给定页面序列驱动。"""
        r=b.Runner.__new__(b.Runner)
        r.dry_run=False;r.check_time=lambda:None;r.wait=lambda s:None
        r.active_package=lambda:b.PACKAGE
        calls=[]
        r.phone=SimpleNamespace(call=lambda *a:calls.append(a),
                                foreground=lambda p:None,last_image=b'')
        closed=[]
        r.close=lambda center,**kwargs:closed.append(center)
        r.at_task_page=lambda:False
        seq=iter(frames)
        def read(**kwargs):
            texts,nodes=next(seq)
            r.texts=list(texts)
            r.nodes=[ET.Element('node',text=t,bounds='[%d,%d][%d,%d]'%box)
                     for t,box in zip(texts,nodes)]
        r.read=read
        return r,calls,closed

    def test_closes_ad_on_first_step_instead_of_back(self):
        # 第一次返回就应该点叉号，而不是先按返回键。
        # 关闭后页面会变化，所以给足帧；这里断言首帧就走叉号分支。
        base=STUCK[0]
        real=load(base)
        boxes=[b.bounds(n) for n in real.nodes]
        r,calls,closed=self.return_runner([(real.texts,boxes)]*6)
        r.phone.last_image=real.phone.last_image
        # 第二帧变成任务页，模拟叉号点击成功后的结果。
        r.at_task_page=lambda:len(closed)>0
        r.return_to_task(max_steps=3)
        self.assertTrue(closed,'未点击广告关闭叉号')
        self.assertEqual([c for c in calls if c[:3]==('shell','input','keyevent')],[],
                         '命中广告领奖提示时不应再按返回键')

    def test_back_key_still_used_without_reward_hint(self):
        # 普通广告页没有领奖提示时，仍然按原逻辑用返回键。
        r,calls,closed=self.return_runner([(['广告详情','点击卡片'],
                                            [(0,800,100,900),(0,900,100,1000)])]*5)
        with self.assertRaises(b.AutomationError):
            r.return_to_task(max_steps=3)
        # 没有领奖提示时，必须仍然逐次按返回键，且一次叉号都不点。
        self.assertEqual([c for c in calls if c[:3]==('shell','input','keyevent')],
                         [('shell','input','keyevent','4')]*3)
        self.assertEqual(closed,[])

if __name__=='__main__':unittest.main()