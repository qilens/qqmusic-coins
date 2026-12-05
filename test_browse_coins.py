"""主流程单元测试：白名单、奖励确认、关闭叉号、按钮颜色与遮罩判定。"""
import unittest
from io import BytesIO
from pathlib import Path
from PIL import Image
import browse_coins as b

class Rules(unittest.TestCase):
    def test_downloads_never_eligible(self):
        for text in ['下载并打开浏览15秒', '立即下载', '下载安装领奖', '开通会员', '去完成', '去看看']:
            self.assertFalse(b.entry_allowed(text),text)
        for text in ['浏览15秒再领2498金币','浏览15秒','看视频','观看下一条']:
            self.assertTrue(b.entry_allowed(text),text)
    def test_reward_must_be_completed(self):
        self.assertIsNone(b.reward_amount(['看广告后可领取','2618金币']))
        self.assertEqual(b.reward_amount(['恭喜您获得120金币']),120)
        self.assertEqual(b.reward_amount(['观看完成','+2498金币']),2498)
        # 现场 2026-10-30 18:22：狂欢节弹窗把标题和金额拆成两行。
        self.assertEqual(b.reward_amount(['恭喜您获得奖励','+45金币']),45)
        self.assertIsNone(b.reward_amount(['恭喜您获得奖励']))
    def test_close_requires_real_cross(self):
        for fn,center in [('artifacts/popup.png',(630,2350)),('artifacts/reward/screen.png',(1162,292))]:
            x,y=b.close_cross(Path(fn).read_bytes(),center)
            self.assertLessEqual(abs(x-center[0]),6)
        buf=BytesIO();Image.new('RGB',(1260,2800),'white').save(buf,format='PNG')
        with self.assertRaises(b.AutomationError):
            b.close_cross(buf.getvalue(),(630,2350))
    def test_old_reward_is_not_counted(self):
        runner=b.Runner.__new__(b.Runner)
        runner.texts=['金币中心','恭喜您获得120金币']
        runner.before_balance=83962
        runner.balance=lambda:83962
        self.assertIsNone(runner.finish_reward())
        runner.balance=lambda:83980
        self.assertIsNone(runner.finish_reward())
        runner.balance=lambda:84082
        # 首次匹配仍需等待下一帧再次确认。
        self.assertIsNone(runner.finish_reward())
        self.assertEqual(runner.reward_candidate,(83962,84082,120))

    def test_orange_main_button_excludes_red_and_overlay(self):
        import xml.etree.ElementTree as ET
        root=ET.parse('artifacts/close_adapt/latest.xml').getroot()
        nodes={n.get('text'):n for n in root.iter('node')}
        clear=Path('artifacts/close_adapt/latest.png').read_bytes()
        dark=Path('artifacts/close_adapt/screen.png').read_bytes()
        self.assertTrue(b.is_bright_orange(clear,nodes['看视频']))
        self.assertFalse(b.is_bright_orange(clear,nodes['领金币']))
        self.assertFalse(b.is_bright_orange(dark,nodes['看视频']))

    def test_reward_overlay_excludes_background_buttons(self):
        runner=b.Runner.__new__(b.Runner)
        runner.texts=['金币中心','观看完成','+2215金币']
        self.assertEqual(runner.candidates(),[])

    def test_daily_orange_claims_and_hidden_balance(self):
        import xml.etree.ElementTree as ET
        from types import SimpleNamespace
        runner=b.Runner.__new__(b.Runner)
        runner.nodes=list(ET.parse('artifacts/scroll_daily/screen.xml').getroot().iter('node'))
        runner.texts=[n.get('text','') for n in runner.nodes]
        runner.phone=SimpleNamespace(last_image=Path('artifacts/scroll_daily/screen.png').read_bytes())
        self.assertIsNone(runner.balance())
        claims=runner.candidates()
        self.assertGreaterEqual(len(claims),2)
        self.assertTrue(all(n.get('text') in ('领金币','去观看','去听歌','看视频')
                            for n in claims))

    def test_swipes_up_first_when_current_page_has_no_target(self):
        import xml.etree.ElementTree as ET
        runner=b.Runner.__new__(b.Runner)
        runner.texts=['金币中心']
        runner.nodes=[]
        runner.dry_run=False
        runner.read=lambda:None
        seen=[]
        target=ET.Element('node',text='看视频',bounds='[900,1000][1100,1050]')
        calls=[0]
        def entries():
            calls[0]+=1
            return [target] if calls[0] > 1 else []
        runner.category_entries=entries
        runner.finished_categories=set()
        runner.exhaustion_reason=lambda:None
        runner.scroll_page=lambda direction:seen.append(direction)
        self.assertIs(runner.prepare_entry(),target)
        # 目标在首屏第二次检查就出现，不再做任何上下滑动。
        self.assertEqual(seen,[])

    def test_video_priority_ignores_visible_daily_claims(self):
        import xml.etree.ElementTree as ET
        from types import SimpleNamespace
        runner=b.Runner.__new__(b.Runner)
        runner.category=b.CATEGORY_ORDER[0]
        runner.nodes=list(ET.parse('artifacts/scroll_daily/screen.xml').getroot().iter('node'))
        runner.texts=[n.get('text','') for n in runner.nodes]
        runner.phone=SimpleNamespace(last_image=Path('artifacts/scroll_daily/screen.png').read_bytes())
        self.assertTrue(runner.candidates())
        self.assertEqual(runner.category_entries(),[])
        runner.category='定时领金币'
        self.assertEqual(len(runner.category_entries()),1)

    def make_exhaustion_runner(self, text, y=690, category='看视频领金币'):
        import xml.etree.ElementTree as ET
        runner=b.Runner.__new__(b.Runner)
        runner.category=category
        root=ET.Element('hierarchy')
        ET.SubElement(root,'node',text='看视频领金币',bounds='[60,600][260,640]')
        ET.SubElement(root,'node',text=text,bounds=f'[60,{y}][260,{y+30}]')
        runner.nodes=list(root.iter('node'))
        runner.texts=[n.get('text','') for n in runner.nodes]
        return runner

    def test_other_row_exhaustion_does_not_end_current_category(self):
        # 现场 2026-10-26 20:38：听歌得金币已“明日再来”，但看视频还有任务。
        import xml.etree.ElementTree as ET
        runner=b.Runner.__new__(b.Runner)
        runner.category='看视频领金币'
        root=ET.Element('hierarchy')
        ET.SubElement(root,'node',text='看视频领金币',bounds='[60,600][260,640]')
        ET.SubElement(root,'node',text='听歌得金币',bounds='[60,1300][260,1330]')
        ET.SubElement(root,'node',text='明日再来',bounds='[900,1370][990,1400]')
        runner.nodes=list(root.iter('node'))
        runner.texts=[n.get('text','') for n in runner.nodes]
        self.assertIsNone(runner.exhaustion_reason(in_task=True))

    def test_only_explicit_exhaustion_advances_category(self):
        runner=self.make_exhaustion_runner('看视频')
        runner.finished_categories=set()
        for text in ['任务已完成','观看完成','暂无广告','超时','找不到按钮']:
            probe=self.make_exhaustion_runner(text)
            self.assertIsNone(probe.exhaustion_reason(in_task=True))
            with self.assertRaises(b.AutomationError):
                runner.complete_category(text)
            self.assertEqual(runner.category,'看视频领金币')
        self.assertEqual(self.make_exhaustion_runner('今日次数已用完')
                         .exhaustion_reason(in_task=True),'今日次数已用完')
        runner.complete_category('今日次数已用完')
        self.assertEqual(runner.category,'看视频得高额金币')
        runner.complete_category('今日已完成')
        self.assertEqual(runner.category,'抽奖赢金币')
        runner.complete_category('今日已完成')
        self.assertEqual(runner.category,'去观看')
        runner.complete_category('今日已完成')
        self.assertEqual(runner.category,'听歌得金币')
        runner.complete_category('今日已完成')
        self.assertEqual(runner.category,'红包雨来啦')
        runner.complete_category('今日已完成')
        self.assertEqual(runner.category,'定时领金币')

    def make_return_runner(self, pages):
        from types import SimpleNamespace
        import xml.etree.ElementTree as ET
        runner=b.Runner.__new__(b.Runner)
        runner.dry_run=False
        runner.check_time=lambda:None
        runner.wait=lambda seconds:None
        runner.active_package=lambda:b.PACKAGE
        calls=[]
        runner.phone=SimpleNamespace(call=lambda *args:calls.append(args))
        frames=iter(pages)
        def read(**kwargs):
            runner.texts=next(frames)
            runner.nodes=[ET.Element('node',text=t,bounds='[0,800][100,900]') for t in runner.texts]
        runner.read=read
        return runner,calls

    def test_return_checks_page_not_package(self):
        runner,calls=self.make_return_runner([
            ['广告详情','立即下载'],['广告播放','任务已完成'],
            ['金币中心','恭喜您获得120金币']])
        runner.return_to_task()
        self.assertEqual(calls,[('shell','input','keyevent','4')]*2)

    def test_already_on_tasks_does_not_press_back(self):
        runner,calls=self.make_return_runner([['金币中心','看视频领金币']])
        runner.return_to_task()
        self.assertEqual(calls,[])

    def test_return_is_bounded(self):
        runner,calls=self.make_return_runner([['广告详情']]*4)
        with self.assertRaises(b.AutomationError):
            runner.return_to_task(max_steps=3)
        self.assertEqual(len(calls),3)

    def test_video_without_reward_number_is_eligible(self):
        import xml.etree.ElementTree as ET
        from types import SimpleNamespace
        runner=b.Runner.__new__(b.Runner)
        root=ET.parse('artifacts/close_adapt/latest.xml').getroot()
        runner.nodes=[n for n in root.iter('node') if n.get('text') in ('金币中心','看视频领金币','看视频')]
        runner.texts=[n.get('text') for n in runner.nodes]
        runner.phone=SimpleNamespace(last_image=Path('artifacts/close_adapt/latest.png').read_bytes())
        self.assertEqual([n.get('text') for n in runner.candidates()],['看视频'])

    def test_download_row_is_skipped(self):
        import xml.etree.ElementTree as ET
        runner=b.Runner.__new__(b.Runner)
        runner.nodes=[ET.Element('node',text='看视频',bounds='[900,1000][1100,1050]'),ET.Element('node',text='下载并打开应用',bounds='[100,995][800,1055]')]
        self.assertEqual(runner.candidates(),[])

unittest.main()
