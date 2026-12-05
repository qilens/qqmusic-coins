"""回归测试：浏览结束后在广告应用被卡住时，不应因双返回误关领奖弹窗而空等。

真实故障（2026-10-22 12:39）：第 5 轮在京东（com.jingdong.app.mall）浏览后，
5 次单返回都没退出广告应用，于是触发了双返回
`input keyevent --delay 50 4 4`。第一个返回键退出京东回到 QQ 音乐，
领奖弹窗随即弹出，50 毫秒后的第二个返回键把这个弹窗按掉了。
结果脚本回到金币中心却再也等不到"恭喜您获得N金币"，
在完全无日志输出的等待循环里空转，看起来像卡死。
"""
import unittest
from types import SimpleNamespace
from browse_coins import Runner, PACKAGE, AutomationError


def make_runner(packages, at_task_after=None):
    """构造不触碰真机的 Runner。packages 为前台包名序列，逐次返回。"""
    r = Runner.__new__(Runner)
    r.dry_run = False
    r.texts = []
    r.nodes = []
    calls = []
    state = {'i': 0}

    def active_package():
        index = min(state['i'], len(packages) - 1)
        return packages[index]

    def call(*args):
        calls.append(args)
        if args[:3] == ('shell', 'input', 'keyevent'):
            state['i'] += 1

    r.phone = SimpleNamespace(call=call, foreground=lambda p: None)
    r.check_time = lambda: None
    r.wait = lambda seconds: None
    r.read = lambda **kwargs: None
    r.active_package = active_package
    if at_task_after is None:
        r.at_task_page = lambda: False
    else:
        r.at_task_page = lambda: state['i'] >= at_task_after
    return r, calls


class SegmentedDoubleBack(unittest.TestCase):
    def test_second_key_skipped_when_already_back(self):
        """第一个返回键已回到任务页时，绝不能再发第二个键去关弹窗。"""
        # 前台包名一直停在广告应用，但第 1 个键之后已在任务页。
        r, calls = make_runner(['com.jingdong.app.mall'], at_task_after=1)
        r.press_back('com.jingdong.app.mall', double=True)
        self.assertEqual(calls, [('shell', 'input', 'keyevent', '4')])

    def test_second_key_sent_when_still_in_ad(self):
        """第一个键之后仍停在广告应用时，必须补发第二个键，否则退不出去。"""
        r, calls = make_runner(['com.jingdong.app.mall'], at_task_after=99)
        r.press_back('com.jingdong.app.mall', double=True)
        self.assertEqual(calls, [('shell', 'input', 'keyevent', '4')] * 2)

    def test_never_uses_blind_double_command(self):
        """不能再使用 --delay 连发两个键：它会按掉刚弹出的领奖弹窗。"""
        r, calls = make_runner(['com.jingdong.app.mall'], at_task_after=99)
        r.press_back('com.jingdong.app.mall', double=True)
        for call in calls:
            self.assertNotIn('--delay', call)

    def test_single_back_is_unchanged(self):
        """普通单返回行为不变，仍是一条设备端命令。"""
        r, calls = make_runner(['com.example.ad'])
        r.press_back('com.example.ad', double=False)
        self.assertEqual(calls, [('shell', 'input', 'keyevent', '4')])


class ReturnFlowKeepsPopup(unittest.TestCase):
    def test_fifth_failure_then_double_does_not_overpress(self):
        """第 5 次单返回失败后触发分段返回，键数不超出必要范围。"""
        r, calls = make_runner(['com.jingdong.app.mall'], at_task_after=6)
        r.return_to_task()
        # 5 次单返回 + 1 个补发键，之后已在任务页并停止。
        self.assertEqual(calls, [('shell', 'input', 'keyevent', '4')] * 6)
        self.assertTrue(all('--delay' not in c for c in calls))

    def test_dry_run_sends_nothing(self):
        r, calls = make_runner(['com.jingdong.app.mall'])
        r.dry_run = True
        r.press_back('com.jingdong.app.mall', double=True)
        self.assertEqual(calls, [])


class WaitLoopIsObservable(unittest.TestCase):
    def test_wait_loop_emits_progress(self):
        """等待奖励确认时必须输出心跳日志，否则界面看起来像卡死。"""
        import browse_coins as b
        import logging

        r = Runner.__new__(Runner)
        r.dry_run = False
        r.texts = ['金币中心', '看视频领金币']
        r.nodes = []
        r.records = []
        r.category = b.CATEGORY_ORDER[0]
        r.finished_categories = set()
        r.reward_candidate = None
        r.before_balance = None
        r.output = None
        r.deadline = b.time.monotonic() + 30
        r.rounds = 1
        # 虚拟时钟：让等待循环瞬间跑完 150 秒，不必真的等 30 秒。
        now = [1000.0]
        r.clock = lambda: now[0]
        r.deadline = now[0] + 150
        r.check_time = lambda: None
        r.read = lambda **kwargs: None
        r.balance = lambda: None
        r.ad_browse_entry = lambda: None
        r.exhaustion_reason = lambda in_task=False: None
        r.prepare_entry = lambda: {'text': '浏览15秒再领100金币'}
        r.tap = lambda node: None
        r.return_from_detail = lambda seconds: None
        r.return_to_task = lambda: None
        r.wait = lambda seconds: now.__setitem__(0, now[0] + seconds)

        records = []

        class Handler(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        logger = logging.getLogger()
        handler = Handler()
        logger.addHandler(handler)
        old_level = logger.level
        logger.setLevel(logging.INFO)
        try:
            # 单轮未确认奖励现在记一次 miss 后跳过；轮次用完正常结束。
            r.run()
        finally:
            logger.removeHandler(handler)
            logger.setLevel(old_level)

        heartbeats = [m for m in records if '等待奖励确认' in m]
        self.assertTrue(heartbeats, '等待奖励确认期间没有任何心跳日志')


if __name__ == '__main__':
    unittest.main()
