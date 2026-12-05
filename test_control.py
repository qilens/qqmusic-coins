"""回归：暂停冻结计时、结束后可解锁等待。"""
import threading
import time
import unittest
from control import RunControl, Stopped

class ControlTests(unittest.TestCase):
    def test_pause_freezes_clock_and_stop_unblocks(self):
        c=RunControl();c.pause();before=c.clock();done=[]
        def work():
            try:c.checkpoint()
            except Stopped:done.append('stopped')
        t=threading.Thread(target=work);t.start();time.sleep(.12)
        self.assertAlmostEqual(c.clock(),before,delta=.01)
        self.assertTrue(t.is_alive());c.stop();t.join(1)
        self.assertEqual(done,['stopped'])
    def test_resume_continues(self):
        c=RunControl();c.pause();done=[]
        t=threading.Thread(target=lambda:(c.checkpoint(),done.append(True)));t.start()
        time.sleep(.05);self.assertEqual(done,[]);c.resume();t.join(1);self.assertEqual(done,[True])
    def test_bonus_before_closing(self):
        import xml.etree.ElementTree as ET
        from pathlib import Path
        from types import SimpleNamespace
        from browse_coins import Runner
        r=Runner.__new__(Runner)
        r.nodes=list(ET.parse('artifacts/verify/screen.xml').getroot().iter('node'))
        r.texts=[n.get('text','') for n in r.nodes]
        r.phone=SimpleNamespace(last_image=Path('artifacts/verify/screen.png').read_bytes())
        r.read=lambda:None
        r.close=lambda _,**kwargs: self.fail('不能先关闭追加奖励')
        self.assertEqual(r.prepare_entry().get('text'),'浏览15秒再领2498金币')

    def test_explicit_browse_ad(self):
        import xml.etree.ElementTree as ET
        from browse_coins import Runner, AutomationError
        r=Runner.__new__(Runner)
        r.nodes=list(ET.parse('artifacts/click_browse15/screen.xml').getroot().iter('node'))
        r.texts=[n.get('text','') for n in r.nodes]
        button,seconds=r.ad_browse_entry()
        self.assertEqual(button.get('text'),'点击浏览15秒')
        self.assertEqual(seconds,15)
        button.set('text','立即下载')
        self.assertIsNone(r.ad_browse_entry())
        button.set('text','点击浏览30秒')
        with self.assertRaises(AutomationError):r.ad_browse_entry()

    def test_double_back_is_one_device_command(self):
        from types import SimpleNamespace
        from browse_coins import Runner, PACKAGE
        for package,expected in [('com.example.ad',('shell','input','keyevent','4')),
                                 (PACKAGE,('shell','input','keyevent','4')),
                                 ('com.android.launcher',('shell','input','keyevent','4'))]:
            r=Runner.__new__(Runner);r.dry_run=False;calls=[]
            r.phone=SimpleNamespace(call=lambda *args:calls.append(args))
            r.check_time=lambda:None;r.wait=lambda seconds:None
            r.read=lambda **kwargs:None
            # 已在任务页时不应再补发第二个返回键。
            r.at_task_page=lambda:True
            r.press_back(package,double=package=='com.example.ad')
            if package=='com.example.ad':
                # 分段返回：第一个键退出广告应用，确认已在任务页后不再补发。
                self.assertEqual(calls,[('shell','input','keyevent','4')])
            else:
                self.assertEqual(calls,[expected])

    def test_stopped_before_double_back_sends_nothing(self):
        from types import SimpleNamespace
        from browse_coins import Runner
        r=Runner.__new__(Runner);r.dry_run=False;calls=[]
        r.phone=SimpleNamespace(call=lambda *args:calls.append(args))
        def stopped():raise Stopped()
        r.check_time=stopped
        with self.assertRaises(Stopped):r.press_back('com.example.ad')
        self.assertEqual(calls,[])

    def test_double_back_only_after_fifth_failure(self):
        from types import SimpleNamespace
        from browse_coins import Runner
        for success_after in (5,6):
            r=Runner.__new__(Runner);r.dry_run=False;r.texts=[];r.nodes=[]
            calls=[]
            r.phone=SimpleNamespace(call=lambda *args:calls.append(args))
            r.check_time=lambda:None;r.wait=lambda seconds:None
            r.read=lambda **kwargs:None;r.active_package=lambda:'com.example.ad'
            r.at_task_page=lambda:len(calls)>=success_after
            r.return_to_task()
            self.assertEqual(calls[:5],[('shell','input','keyevent','4')]*5)
            if success_after==6:
                # 第一个键后仍在广告应用，补发第二个键。
                self.assertEqual(calls[5],('shell','input','keyevent','4'))
            else:self.assertEqual(len(calls),5)

    def test_stuck_external_app_restores_music_after_double(self):
        from types import SimpleNamespace
        from browse_coins import Runner, PACKAGE
        r=Runner.__new__(Runner);r.dry_run=False;r.texts=[];r.nodes=[]
        calls=[];restored=[False]
        def call(*args):
            calls.append(args)
            if args[:3]==('shell','am','start'):restored[0]=True
        r.phone=SimpleNamespace(call=call)
        r.check_time=lambda:None;r.wait=lambda seconds:None;r.read=lambda **kwargs:None
        # 始终停在外部应用，直到 QQ 音乐被重新拉起。
        r.active_package=lambda:PACKAGE if restored[0] else 'com.taobao.idlefish'
        r.at_task_page=lambda:restored[0]
        r.return_to_task()
        self.assertEqual(calls[:5],[('shell','input','keyevent','4')]*5)
        # 分段返回：第一个键未回到任务页，补发第二个键；随后恢复 QQ 音乐。
        self.assertEqual(calls[5],('shell','input','keyevent','4'))
        self.assertEqual(calls[6],('shell','input','keyevent','4'))
        self.assertEqual(calls[7][:3],('shell','am','start'))
        self.assertEqual(len(calls),8)

class RunnerLimits(unittest.TestCase):
    def make_runner(self, rounds, minutes):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from browse_coins import Runner
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Runner(SimpleNamespace(),rounds,minutes,Path(directory.name))

    def test_none_means_unlimited(self):
        from browse_coins import AutomationError
        r=self.make_runner(None,None)
        self.assertIsNone(r.rounds);self.assertIsNone(r.deadline)
        r.clock=lambda:10**9
        r.check_time()

    def test_zero_means_unlimited(self):
        r=self.make_runner(0,0)
        self.assertIsNone(r.rounds);self.assertIsNone(r.deadline)
        r.clock=lambda:10**9
        r.check_time()

    def test_positive_limits_still_stop(self):
        from browse_coins import AutomationError
        r=self.make_runner(5,10)
        self.assertEqual(r.rounds,5);self.assertIsNotNone(r.deadline)
        r.clock=lambda:r.deadline+1
        with self.assertRaises(AutomationError):r.check_time()

if __name__=='__main__':unittest.main()
