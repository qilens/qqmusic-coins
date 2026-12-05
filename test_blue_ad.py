"""回归：广告页只认蓝色“立即体验/浏览15秒”入口，下载类按钮一律拒绝。"""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from browse_coins import Runner, AutomationError

class BlueAdTests(unittest.TestCase):
    def setUp(self):
        self.r = Runner.__new__(Runner)
        self.r.nodes = list(ET.parse('artifacts/blue_cta/screen.xml').getroot().iter('node'))
        self.r.phone = SimpleNamespace(last_image=Path('artifacts/blue_cta/screen.png').read_bytes())
        self.button = next(n for n in self.r.nodes if n.get('text') == '立即预约')
    def test_real_booking_ad(self):
        node, seconds = self.r.ad_browse_entry()
        self.assertIs(node, self.button)
        self.assertEqual(seconds, 5)
    def test_download_rejected(self):
        self.button.set('text','立即下载')
        self.assertIsNone(self.r.ad_browse_entry())
    def test_anchor_required(self):
        self.r.nodes = [n for n in self.r.nodes if '第三方应用' not in n.get('text','')]
        self.assertIsNone(self.r.ad_browse_entry())
    def test_ad_context_required(self):
        self.r.nodes = [n for n in self.r.nodes if '可获得奖励' not in n.get('text','')]
        self.assertIsNone(self.r.ad_browse_entry())
    def test_nonblue_rejected(self):
        from PIL import Image
        from io import BytesIO
        out=BytesIO();Image.new('RGB',(1260,2800),'white').save(out,format='PNG')
        self.r.phone.last_image=out.getvalue()
        self.assertIsNone(self.r.ad_browse_entry())
    def test_details_preferred(self):
        node=ET.Element('node',text='了解详情',bounds='[100,2400][300,2460]')
        self.r.nodes.append(node)
        self.assertIs(self.r.ad_browse_entry()[0],node)
    def test_changed_page_never_tapped(self):
        node,_=self.r.ad_browse_entry();calls=[]
        self.r.check_time=lambda:None
        self.r.phone.foreground=lambda _:None
        self.r.phone.call=lambda *args:calls.append(args)
        self.r.read=lambda:self.r.nodes.clear()
        with self.assertRaises(AutomationError):self.r.tap(node)
        self.assertEqual(calls,[])

if __name__=='__main__':unittest.main()
