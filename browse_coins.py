"""按白名单执行 QQ 音乐浏览/视频任务；不点击下载、安装、开通或支付。"""
from __future__ import annotations
import argparse
from io import BytesIO
import json
import logging
import math
from pathlib import Path
import random
import re
import sys
import time
import xml.etree.ElementTree as ET
from PIL import Image, ImageChops, ImageFilter
from qqmusic_adb import Phone, AutomationError

BASE = (Path(sys.executable).resolve().parent
        if getattr(sys, 'frozen', False) else Path(__file__).resolve().parent)
BUNDLE_BASE = Path(getattr(sys, '_MEIPASS', BASE))
PACKAGE = 'com.tencent.qqmusic'
CATEGORY_ORDER = ('看视频领金币', '看视频得高额金币', '抽奖赢金币', '去观看',
                  '听歌得金币', '红包雨来啦', '定时领金币', '宝箱领金币')
EXHAUSTED = re.compile(r'今日.*(?:次数.*用完|已达.*上限|任务.*全部完成)|任务次数已用完|明日再来|今日已完成|今日已达上限|今日次数已用尽')
# 翻卡按钮：只有“继续翻X位”推进三次翻卡；“浏览广告重翻X位卡”是可选的
# 广告加翻，按用户要求不点，也不计入三次。
FLIP_PRIMARY = re.compile(r'继续翻[十百个位卡牌]{0,3}')
FLIP_BONUS = re.compile(r'浏览广告重翻[十百个位卡牌]{0,3}')
FLIP_BUTTON = re.compile(r'(?:继续翻|浏览广告重翻)[十百个位卡牌]{0,3}')
# 真机校准基准分辨率；其他分辨率（如模拟器 1080×1920）按比例换算。
REFERENCE_SIZE = (1260, 2800)
# 系统“打开方式”选择框：真机 vivo 叫 appfilter，模拟器通常是 intentresolver/chooser。
CHOOSER = re.compile(r'appfilter|intentresolver|chooser|resolver')
OPEN_ONCE_LABELS = ('仅打开一次', '仅此一次', '仅一次')

BLOCKED = re.compile(r'下载|安装|开通|支付|购买|充值|授权|同意|领取礼包|投保|办理')
# 看广告浏览停留 = 页面要求时长 + 3 秒（任意秒数统一）。
# 落点随机扩散的按钮：这些按钮周围常有并列入口，固定坐标容易被判为机器行为。
SCATTERED_TAPS = ('了解详情', '点击浏览15秒', '立即预约', '放弃福利', '看视频')
# 详情页停留期间，每秒触发滑动的概率，以及整段停留的滑动次数上限。
DETAIL_SWIPE_CHANCE = .3
DETAIL_SWIPE_MAX = 4
# 这些页面即使不是 QQ 音乐也绝不滑动：系统选择框、安装与权限页、桌面与输入法。
UNSAFE_SCROLL = re.compile(r'installer|permissioncontroller|appfilter|intentresolver|chooser|resolver|launcher|systemui|inputmethod|com\.android\.')
# 广告页顶部的领奖提示。OCR 常见“恭喜已获得奖励 / 爰恭喜获得奖励”等变体，
# 字序与用词都不稳定，因此只要求“恭喜”与“奖励”同时出现，不匹配固定文案。
AD_REWARD_HINT = re.compile(r'恭喜.*奖励|奖励.*恭喜|已获得奖励')
# QQ 音乐自己的领奖弹窗。它同样含“恭喜…奖励”，但关闭方式不同，不能当广告处理。
QQ_REWARD_POPUP = re.compile(r'继续做任务得额外奖励|恭喜您获得\d+金币')
# 金币中心的开宝箱等待浮层：倒计时归零后仍不自动消失，需点底部叉号关闭。
CHEST_OVERLAY = re.compile(r'后继续开宝箱|等待期间看广告额外领金币')
# 金币中心也可能从首页“福利”标签直接展开，此时没有“金币中心”标题；
# 用页面内同时出现的多个固定栏目判断，避免把它当成普通首页。
COIN_CENTER_HINTS = ('金币收益', '看视频领金币', '赚金币', '兑好礼')
# 首页各标签页的稳定内容特征；OCR 偶尔会漏掉底部导航文字，用它兜底识别首页。
HOME_HINTS = ('最近播放', '自建歌单', '每日推荐', '超级会员', '更多会员推荐', '会员中心', '雷达')
# QQ 音乐开屏广告：右上角有“跳过”，且页面提示跳转详情页或第三方应用。
# OCR 常把“一键免广告”和“跳过”连读成“键免广告《跳过”，因此只认“跳过”两字。
SPLASH_AD = re.compile(r'跳过')
# QQ 音乐自己的全屏广告 Activity。与金币中心的领奖弹窗顶栏文字几乎相同，
# 只能靠 Activity 区分，识别后用右上角叉号关闭广告页。
MUSIC_AD_ACTIVITY = re.compile(r'tmead|\.ad\.|TMECore|ADActivity')
# 离线测试替身没有 adb 通道时，领取动作返回该哨兵表示“未实际点击”。
NO_TAP = object()
# 广告提前关闭后的挽留弹窗：10 秒版是蓝底“点击继续浏览”，
# 15 秒版是红底“点击立即浏览”；都只接受亮色按钮。
CONTINUE_BROWSE_BUTTONS = ('点击继续浏览', '点击立即浏览', '点击去浏览',
                           '继续观看', '继续浏览', '查看广告详情')
ABANDON_REWARD_BUTTONS = ('放弃领取', '放弃奖励')
# 命中开屏广告后等待它自己放完的秒数上限。
SPLASH_AD_WAIT = 8


def bounds(node):
    return tuple(map(int, re.findall(r'\d+', node.get('bounds', ''))))


def entry_allowed(text):
    if BLOCKED.search(text):
        return False
    return bool(re.fullmatch(r'浏览\d+秒(?:再?领\d+金币)?|看视频|去观看|去听歌|观看下一条', text))


def has_reward_popup(texts):
    """页面上是否有领奖弹窗；金额读不出来（如“巧0金币”）也算。

    只看金额会把整个弹窗当成不存在，导致带着追加浏览按钮直接空闲刷新。
    """
    if reward_amount(texts) is not None:
        return True
    joined = '\n'.join(texts)
    return bool(re.search(r'恭喜.*金币|翻倍后|看广告后可领取', joined))


def reward_amount(texts):
    for text in texts:
        # “恭喜您获得120金币”；狂欢节弹窗写成“恭喜您获得奖励”+“+45金币”两行。
        match = re.fullmatch(r'恭喜(?:您)?获得(?:奖励)?\s*(?:[+＋]\s*)?(\d+)金币', text)
        if match:
            return int(match[1])
    if '观看完成' in texts or any('恭喜' in t for t in texts):
        for text in texts:
            match = re.fullmatch(r'[+＋]\s*(\d+)\s*金币', text)
            if match:
                return int(match[1])
    return None


def tap_point(node):
    """点击坐标；指定按钮在可点击区域内随机扩散，其余按钮保持正中。"""
    x1, y1, x2, y2 = bounds(node)
    text = node.get('text', '')
    scattered = text in SCATTERED_TAPS or re.fullmatch(r'点击浏览[0-9０-９]+(?:秒|s|S)', text)
    if not scattered:
        return (x1+x2)//2, (y1+y2)//2
    inset_x, inset_y = max(2, (x2-x1)//4), max(2, (y2-y1)//4)
    if x2-inset_x <= x1+inset_x or y2-inset_y <= y1+inset_y:
        return (x1+x2)//2, (y1+y2)//2
    return random.randint(x1+inset_x, x2-inset_x), random.randint(y1+inset_y, y2-inset_y)


def detail_seconds(seconds):
    """看广告浏览时长：页面要求时长 + 3 秒（任意秒数统一规则）。"""
    return seconds + 3


def is_bright_orange(image_bytes, node):
    """文字区域周围的橙色背景占比；排除红色和蒙层压暗的按钮。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    x1,y1,x2,y2 = bounds(node)
    if not (0 <= x1 < x2 <= im.width and 0 <= y1 < y2 <= im.height):
        return False
    region = im.crop((max(0,x1-10),max(0,y1-10),min(im.width,x2+10),min(im.height,y2+10)))
    pixels = [region.getpixel((x,y)) for y in range(0,region.height,2) for x in range(0,region.width,2)]
    orange = sum(r >= 230 and 95 <= g <= 195 and b <= 65 and r-g >= 45 for r,g,b in pixels)
    return bool(pixels) and orange/len(pixels) >= 0.4


def is_bright_red(image_bytes, node):
    """按钮文字周围的亮红色背景占比；挽留弹窗的“点击立即浏览”是红底白字。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    x1,y1,x2,y2 = bounds(node)
    if not (0 <= x1 < x2 <= im.width and 0 <= y1 < y2 <= im.height):
        return False
    region = im.crop((max(0,x1-10),max(0,y1-10),min(im.width,x2+10),min(im.height,y2+10)))
    pixels = [region.getpixel((x,y)) for y in range(0,region.height,2) for x in range(0,region.width,2)]
    red = sum(r >= 230 and g <= 110 and b <= 110 and r-g >= 80 for r,g,b in pixels)
    return bool(pixels) and red/len(pixels) >= 0.4


def is_bright_blue(image_bytes, node):
    """按钮文字周围的亮蓝色背景占比；排除深色蒙层和白色文字。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    x1,y1,x2,y2 = bounds(node)
    if not (0 <= x1 < x2 <= im.width and 0 <= y1 < y2 <= im.height):
        return False
    region = im.crop((max(0,x1-10),max(0,y1-10),min(im.width,x2+10),min(im.height,y2+10)))
    pixels = [region.getpixel((x,y)) for y in range(0,region.height,2) for x in range(0,region.width,2)]
    blue = sum(b >= 200 and r <= 120 and 90 <= g <= 200 and b-r >= 80 for r,g,b in pixels)
    return bool(pixels) and blue/len(pixels) >= 0.4


def blue_ad_buttons(image_bytes, nodes):
    """只识别跳转提示正上方具有蓝色底的可读按钮。"""
    anchors = [n for n in nodes if re.search(r'(?:进入|跳转).*详情页.*第三方应用', n.get('text',''))]
    if not anchors or not image_bytes:
        return []
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    matches = []
    for node in nodes:
        text = node.get('text','').strip()
        if not text or BLOCKED.search(text) or node in anchors:
            continue
        x1,y1,x2,y2 = bounds(node)
        if not (0 <= x1 < x2 <= im.width and 0 <= y1 < y2 <= im.height):
            continue
        if not any(0 < bounds(a)[1]-y2 <= im.height*.12
                   and abs((x1+x2)-(bounds(a)[0]+bounds(a)[2])) <= im.width*.3 for a in anchors):
            continue
        pad = max(4, round(im.width*.008))
        crop = im.crop((max(0,x1-pad),max(0,y1-pad),min(im.width,x2+pad),min(im.height,y2+pad)))
        pixels = _image_pixels(crop)
        blue = sum(b >= 170 and 60 <= g <= 210 and b-r >= 80 and g-r >= 35 for r,g,b in pixels)
        if pixels and blue/len(pixels) >= .4:
            matches.append(node)
    return matches


def _image_pixels(im):
    """兼容 Pillow 14：优先 get_flattened_data，避免 getdata 弃用警告。"""
    if hasattr(im, 'get_flattened_data'):
        return list(im.get_flattened_data())
    return list(im.getdata())


def scale_px(value, actual, reference):
    """把参考分辨率下的坐标换算到当前截图尺寸。"""
    return round(value * actual / reference)


def _cross_at(im, cx, cy, radii=(8, 12, 15), tolerance=0, need=11, axial_max=1):
    """在指定位置附近寻找白色 X 叉号，找不到返回 None。

    tolerance 允许采样点与笔画偏移 1～2 像素，用于分辨率缩放或抗锯齿后
    笔画较细、落点常在笔画边缘的图标。
    """
    def white(x, y):
        if not (0 <= x < im.width and 0 <= y < im.height):
            return False
        rgb = im.getpixel((x, y))
        return min(rgb) > 210 and max(rgb) - min(rgb) < 35

    def sample(x, y):
        if not tolerance:
            return white(x, y)
        return any(white(x+dx, y+dy)
                   for dx in range(-tolerance, tolerance+1)
                   for dy in range(-tolerance, tolerance+1))
    for ox in range(-6, 7, 2):
        for oy in range(-6, 7, 2):
            x, y = cx + ox, cy + oy
            diag = sum(sample(x+dx, y+dy) for d in radii
                       for dx, dy in ((-d,-d),(-d,d),(d,-d),(d,d)))
            axial = sum(sample(x+dx, y+dy) for d in radii
                        for dx, dy in ((0,-d),(0,d),(-d,0),(d,0)))
            if diag >= need and axial <= axial_max:
                return x, y
    return None


def _cross_at_any_scale(im, cx, cy):
    """基准分辨率保持原判定；其他尺寸额外尝试不同笔画半径，适配模拟器图标。"""
    found = _cross_at(im, cx, cy)
    if found or im.size == REFERENCE_SIZE:
        return found
    for radii in ((6, 9, 12), (4, 6, 8), (12, 14, 16)):
        found = _cross_at(im, cx, cy, radii=radii)
        if found:
            return found
    # 模拟器上的叉号笔画更细，采样点常落在笔画边缘；扩大邻域后再试一次。
    return _cross_at(im, cx, cy, radii=(6, 8, 10), tolerance=2,
                     need=9, axial_max=2)


def close_cross(image_bytes, center):
    """仅在指定位置检测到白色 X，才提供关闭坐标。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    found = _cross_at_any_scale(im, *center)
    if found:
        return found
    raise AutomationError('未确认关闭叉号，停止以免误点。')


# 广告页右上角叉号的已校准位置，以及供兜底搜索的右上角区域（1260×2800 基准）。
AD_CLOSE_CANDIDATES = ((1162,292),(1162,254),(1160,320),(1160,264))
AD_CLOSE_REGION = (1080, 210, 1250, 370)


def _icon_disk_at(im, cx, cy, radius=20, samples=36):
    """关闭图标通常压在深色或中性灰的半透明圆底上。

    广告背景可能是彩色图案，装饰 X 周围不是中性色；这里接受深色或
    低饱和度的灰底，浅绿/粉色等广告画面会被排除。
    """
    hit = 0
    for index in range(samples):
        angle = 2 * math.pi * index / samples
        x, y = round(cx+radius*math.cos(angle)), round(cy+radius*math.sin(angle))
        if not (0 <= x < im.width and 0 <= y < im.height):
            continue
        r, g, b = im.getpixel((x, y))
        brightness = (r+g+b)/3
        spread = max(r, g, b) - min(r, g, b)
        if brightness < 150 or (spread <= 30 and brightness <= 230):
            hit += 1
    return hit / samples >= .6


def blank_ad_page(image_bytes):
    """广告页下半屏几乎全白：WebView 未渲染，找不到真实 X，应直接按返回。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    width, height = im.size
    crop = im.crop((0, height//2, width, height)).resize((80, 72))
    pixels = _image_pixels(crop)
    white = sum(1 for r, g, b in pixels if min(r, g, b) > 240)
    return white / len(pixels) > .97


def find_ad_close(image_bytes, region=None):
    """在广告页右上角寻找关闭叉号；找不到返回 None。

    叉号必须呈 X 形（对角白点多、轴向白点少），音量等圆形图标不会被误判。
    模拟器上还要求图标外有深色圆底，排除广告画面里的装饰 X。
    其他分辨率按 1260×2800 基准等比换算搜索区域。
    """
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    width, height = im.size
    for x, y in AD_CLOSE_CANDIDATES:
        found = _cross_at_any_scale(im, scale_px(x, width, 1260),
                                    scale_px(y, height, 2800))
        if found and (im.size == REFERENCE_SIZE or _icon_disk_at(im, *found)):
            return found
    if region is None:
        region = (scale_px(AD_CLOSE_REGION[0], width, 1260),
                  scale_px(AD_CLOSE_REGION[1], height, 2800),
                  scale_px(AD_CLOSE_REGION[2], width, 1260),
                  scale_px(AD_CLOSE_REGION[3], height, 2800))
    x1, y1, x2, y2 = region
    if im.size == REFERENCE_SIZE:
        for cy in range(y1, y2, 6):
            for cx in range(x1, x2, 6):
                found = _cross_at(im, cx, cy)
                if found:
                    return found
        return None
    # 非基准分辨率用膨胀掩码扫描，避免逐个候选点做宽容差检测导致卡顿。
    # 广告加载页的 X 只有约 18 像素宽，按 4 像素网格会漏掉中心（实测 1030,218）；
    # 区域很小，逐 2 像素扫描约 0.1 秒。
    step = max(2, round(3 * min(width/1260, height/2800)))
    mask = _white_mask(im)
    right = []
    for cy in range(y1, y2, step):
        for cx in range(x1, x2, step):
            found = _mask_cross_at(mask, cx, cy)
            if found and _icon_disk_at(im, *found):
                right.append(found)
    if right:
        # 关闭键在右上角最右侧；广告图案里的装饰 X 通常在它左边。
        return max(right, key=lambda point: point[0])
    # 广告落地页的关闭叉号可能在左上角（深色圆底，实测 63,111）。
    lx1, lx2 = round(width*.02), round(width*.13)
    ly1, ly2 = round(height*.03), round(height*.11)
    left = []
    for cy in range(ly1, ly2, step):
        for cx in range(lx1, lx2, step):
            found = _mask_cross_at(mask, cx, cy)
            if found and _icon_disk_at(im, *found):
                left.append(found)
    if left:
        return min(left, key=lambda point: point[0])
    return None


def _white_mask(im, tolerance=2):
    """白色像素掩码；tolerance 膨胀笔画，吸收缩放和抗锯齿造成的偏移。"""
    import cv2
    import numpy as np
    arr = np.asarray(im, dtype=np.uint8)
    low = arr.min(axis=2)
    high = arr.max(axis=2)
    white = ((low > 210) & ((high - low) < 35)).astype(np.uint8) * 255
    k = 2 * tolerance + 1
    return Image.fromarray(cv2.dilate(white, np.ones((k, k), np.uint8)), mode='L')


def _light_mask(im, tolerance=1):
    """浅色像素掩码，用于细白 X 外那圈低对比圆环。

    白环叠在红色红包或金色卡片上时会混成粉灰（如 200,150,148），
    达不到纯白阈值，但圆环形状仍然完整，用较宽的颜色范围单独提取。
    """
    import cv2
    import numpy as np
    arr = np.asarray(im, dtype=np.uint8)
    low = arr.min(axis=2)
    high = arr.max(axis=2)
    light = ((low > 120) & ((high - low) < 80)).astype(np.uint8) * 255
    k = 2 * tolerance + 1
    return Image.fromarray(cv2.dilate(light, np.ones((k, k), np.uint8)), mode='L')


def _mask_cross_at(mask, cx, cy, radii=(6, 8, 10), need=9, axial_max=2):
    """在膨胀后的白色掩码上判断 X 形，供大范围扫描使用。"""
    if not (15 <= cx < mask.width - 15 and 15 <= cy < mask.height - 15):
        return None
    diag = sum(mask.getpixel((cx+dx, cy+dy)) > 0 for d in radii
               for dx, dy in ((-d,-d),(-d,d),(d,-d),(d,d)))
    axial = sum(mask.getpixel((cx+dx, cy+dy)) > 0 for d in radii
                for dx, dy in ((0,-d),(0,d),(-d,0),(d,0)))
    return (cx, cy) if diag >= need and axial <= axial_max else None


def _ring_coverage(mask, cx, cy, radius, samples=36):
    """圆环在若干角度上的白色覆盖率；半径允许 ±1 像素抖动。"""
    hit = 0
    for index in range(samples):
        angle = 2 * math.pi * index / samples
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        for step in (radius-1, radius, radius+1):
            x, y = round(cx+step*cos_a), round(cy+step*sin_a)
            if 0 <= x < mask.width and 0 <= y < mask.height and mask.getpixel((x, y)):
                hit += 1
                break
    return hit / samples


def _ring_at(mask, cx, cy, width):
    """验证候选中心外是否有白色圆环，返回 (覆盖率, 半径) 或 None。

    真实弹窗的叉号外面有一圈白环：普通领奖弹窗半径约 33 像素，
    开宝箱浮层约 46 像素（1080 宽）。页面文字、按钮和纯白装饰
    即使碰巧凑出 X 形，圆环内外也会被白色填满，借此排除。
    """
    radii = range(round(width*.024), round(width*.050)+1, 2)
    coverage, radius = max(
        ((_ring_coverage(mask, cx, cy, r), r) for r in radii),
        key=lambda item: item[0])
    if coverage < .85:
        return None
    inner = sum(_ring_coverage(mask, cx, cy, r)
                for r in range(max(8, radius-9), radius-4, 2)) / 3
    outer = sum(_ring_coverage(mask, cx, cy, r)
                for r in range(radius+5, radius+10, 2)) / 3
    if inner > .65 or outer > .5:
        return None
    return coverage, radius, outer


def find_popup_close(image_bytes, center):
    """领奖弹窗的关闭叉号；非基准分辨率下允许在换算中心附近扩大搜索。"""
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    found = _cross_at_any_scale(im, *center)
    if found or im.size == REFERENCE_SIZE:
        return found
    # 模拟器 16:9 的弹窗比真机矮，叉号可能低到屏高 90% 附近；
    # “观看完成”领奖弹窗更矮，叉号在约 63% 屏高处，因此上界放宽到 60%；
    # 只在屏幕中心竖条内找。弹窗装饰里也有形似 X 的白点，
    # 因此要求候选外有完整白环，并在通过验证的候选里按
    # 圆环完整度、环外背景干净程度排序。
    width, height = im.size
    mask = _white_mask(im)
    light = _light_mask(im)
    span = round(width*.04)
    y1 = round(height*.60)
    y2 = round(height*.97)
    candidates = {}
    # 细笔画的叉号只有在正中采样时才能命中，因此按 1 像素横向扫描、纵向 2 像素；
    # 用 NumPy 向量化预筛全部 X 候选，耗时从 ~3 秒降到 ~20 毫秒。
    import numpy as np
    m = np.asarray(mask) > 0
    for radii in ((6, 8, 10), (12, 14, 16)):
        margin = max(15, max(radii))
        ys = np.arange(max(margin, y1), min(height - margin, y2), 2)
        xs = np.arange(max(margin, center[0] - span),
                       min(width - margin, center[0] + span + 1))
        if not (ys.size and xs.size):
            continue
        yy, xx = np.meshgrid(ys, xs, indexing='ij')
        diag = np.zeros(yy.shape, dtype=np.int8)
        axial = np.zeros(yy.shape, dtype=np.int8)
        for d in radii:
            diag += m[yy - d, xx - d]
            diag += m[yy - d, xx + d]
            diag += m[yy + d, xx - d]
            diag += m[yy + d, xx + d]
            axial += m[yy, xx - d]
            axial += m[yy, xx + d]
            axial += m[yy - d, xx]
            axial += m[yy + d, xx]
        for r_idx, c_idx in np.argwhere((diag >= 9) & (axial <= 2)):
            found = (int(xs[c_idx]), int(ys[r_idx]))
            if found in candidates:
                continue
            # 白环可能被红底染成粉灰，纯白掩码失败时用浅色掩码复核。
            ring = _ring_at(mask, *found, width) or _ring_at(light, *found, width)
            if ring is not None:
                candidates[found] = ring
    if not candidates:
        return None
    return max(candidates, key=lambda point: (
        candidates[point][0], -candidates[point][2],
        -abs(point[0]-center[0]), -abs(point[1]-center[1])))


def find_chest_close(image_bytes):
    """开宝箱等待浮层的关闭叉号；找不到返回 None。

    这个叉号是浮层下方、屏幕中线上的独立白圈 X，笔画很细：
    膨胀掩码扫描（find_popup_close）经常漏掉，因此沿中线逐像素验证 X 形，
    再放宽到中线两侧 16 像素（图标整体约 60 像素宽）。
    两道都失败时用白色圆环反向定位，避免叉号笔画被抗锯齿打断。
    """
    im = Image.open(BytesIO(image_bytes)).convert('RGB')
    width, height = im.size
    x = width // 2
    y1, y2 = round(height*.60), round(height*.92)

    mask = _white_mask(im)

    def collect(centers):
        hits, seen = [], set()
        for cx in centers:
            for cy in range(y1, y2, 2):
                # 膨胀白掩码先做 1 像素预筛，避免对整条中线做昂贵采样。
                if not mask.getpixel((cx, cy)):
                    continue
                found = _cross_at_any_scale(im, cx, cy)
                if found and found not in seen:
                    seen.add(found)
                    hits.append(found)
        return hits

    # 先只扫中线；X 的斜笔画会让上下两段都命中，白环验证负责区分
    # 真正圆心（如 540,1363）和笔画边缘（如 536,1343）。
    hits = collect((x,))
    if not hits:
        hits = collect((x-8, x+8, x-16, x+16))
    if not hits:
        for cy in range(y1, y2, 2):
            if _ring_at(mask, x, cy, width) is None:
                continue
            for dy in range(-14, 15):
                found = _cross_at_any_scale(im, x, cy+dy)
                if found:
                    return found
        return None
    light = _light_mask(im)
    verified = []
    for point in hits:
        ring = _ring_at(mask, *point, width) or _ring_at(light, *point, width)
        if ring is not None:
            verified.append((ring[0], -abs(point[0]-x), point))
    if verified:
        return max(verified)[2]
    # 没有候选通过白环验证时，交给 find_popup_close 的圆环复核，
    # 避免把浮层上方装饰性的白色 X 当成关闭键。
    return None


def ad_exit_point(nodes, height):
    """全屏广告页顶部的“跳过/退出”文字，返回文字右端的点击坐标。"""
    limit = scale_px(500, height, 2800)
    matches = [n for n in nodes if bounds(n)[3] < limit
               and re.search(r'跳过|退出', n.get('text',''))]
    if len(matches) != 1:
        return None
    x1, y1, x2, y2 = bounds(matches[0])
    return max(x1+2, x2-12), (y1+y2)//2


class Runner:
    def __init__(self, phone, rounds, minutes, output, dry_run=False, control=None):
        self.phone = phone
        self.control = control
        # None 或 0 表示不限制；只有明确给出正整数才启用上限。
        self.rounds = rounds or None
        self.deadline = self.clock() + minutes * 60 if minutes else None
        self.output = output
        self.output.mkdir(parents=True, exist_ok=True)
        self.dry_run = dry_run
        self.records = []
        self.category = CATEGORY_ORDER[0]
        self.finished_categories = set()
        self.claim_cooldowns = {}
        self.claim_seen = {}
        self._progress = False

    def clock(self):
        control = getattr(self,'control',None)
        return control.clock() if control else time.monotonic()

    def check_time(self):
        control = getattr(self,'control',None)
        if control:
            control.checkpoint()
        if self.deadline is not None and self.clock() >= self.deadline:
            raise AutomationError('达到总运行时限。')

    def screen_size(self):
        """当前截图的像素尺寸；没有截图时按真机基准处理。"""
        image = getattr(getattr(self, 'phone', None), 'last_image', None)
        if not image:
            return REFERENCE_SIZE
        return Image.open(BytesIO(image)).size

    def top_text(self, reference_cutoff=500):
        """页面顶部区域的文字；不同分辨率按 1260×2800 基准换算。"""
        height = self.screen_size()[1]
        limit = scale_px(reference_cutoff, height, 2800)
        return '\n'.join(n.get('text','') for n in self.nodes if bounds(n)[3] < limit)

    def active_activity(self):
        """当前前台 Activity，形如 包名/Activity 名。

        广告页是 QQ 音乐自己的独立 Activity，包名仍是 com.tencent.qqmusic，
        因此必须连 Activity 一起看才能把广告页和金币中心区分开。
        """
        raw = self.phone.call('shell','dumpsys','window') or b''
        raw = raw.decode(errors='replace')
        match = re.search(r'mCurrentFocus=Window\{[^\n]*?(?:\su\d+\s+|\s)'
                          r'([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)',raw)
        if match:
            return match.group(1)
        # 应用退出动画中窗口焦点可能为空，使用恢复中的 Activity 作为补充。
        activities = self.phone.call('shell','dumpsys','activity','activities') or b''
        match = re.search(r'(?:topResumedActivity|mResumedActivity|mFocusedApp)=[^\n]*?'
                          r'(?:\su\d+\s+|\s)([A-Za-z0-9_.]+/[A-Za-z0-9_.$]+)',
                          activities.decode(errors='replace'))
        return match.group(1) if match else ''

    def active_package(self):
        """当前前台包名；顺带缓存完整 Activity，供广告页判定复用。"""
        activity = self.active_activity()
        self.last_activity = activity
        return activity.split('/')[0]

    def balance_increased(self, before, now):
        """余额显示是否确实增加：单轮奖励不会超过 5 万，防止 OCR 把
        “11.6w”读成“116w”时把余额放大 10 倍、误判成大幅到账。"""
        return (before is not None and now is not None and now > before
                and now - before <= 50000)

    def balance(self):
        # 只有“金币收益”标签紧邻上方的数字才是余额，避免下滑后读到任务金额。
        labels = [n for n in self.nodes if '金币收益' in n.get('text','')]
        if not labels:
            return None
        label_y = bounds(labels[0])[1]
        left_limit = scale_px(600, self.screen_size()[0], 1260)
        values = [int(n.get('text')) for n in self.nodes
                  if re.fullmatch(r'\d+',n.get('text','')) and bounds(n)[0] < left_limit
                  and 0 <= label_y-bounds(n)[3] <= 130]
        return values[0] if len(values) == 1 else None

    def balance_display(self):
        """顶部余额的完整显示，兼容 12.28w/万 的紧凑格式；读不到返回 None。"""
        labels = [n for n in self.nodes if '金币收益' in n.get('text','')]
        if not labels:
            return None
        label_y = bounds(labels[0])[1]
        left_limit = scale_px(600, self.screen_size()[0], 1260)
        values = []
        for n in self.nodes:
            text = (n.get('text','').replace('．','.').replace('，','')
                    .replace(',','').replace(' ', ''))
            match = re.fullmatch(r'(\d+(?:\.\d+)?)([wW万]?)', text)
            if not match or bounds(n)[0] >= left_limit:
                continue
            if not 0 <= label_y - bounds(n)[3] <= 160:
                continue
            value = float(match.group(1))
            if match.group(2):
                value *= 10000
            values.append(round(value))
        if len(values) != 1:
            return None
        value = values[0]
        # OCR 偶尔漏掉“11.6w”的小数点，读成“116w”就放大 10 倍；
        # 余额超过 100 元（100 万金币）视为误读，宁可返回 None。
        if value > 1_000_000:
            return None
        return value

    def read(self, allow_chooser=False, allow_external=False):
        self.check_time()
        if not allow_external and not (allow_chooser and CHOOSER.search(self.active_package())):
            self.phone.foreground(PACKAGE)
        raw, root = self.phone.hierarchy()
        self.root = root
        self.nodes = list(root.iter('node'))
        self.texts = [n.get('text', '') for n in self.nodes]
        if self.repair_reward_title():
            raw = ET.tostring(root, encoding='utf-8')
        (self.output/'latest.png').write_bytes(self.phone.last_image)
        (self.output/'latest.xml').write_bytes(raw)
        self.check_time()
        return self.texts

    def repair_reward_title(self):
        """奖励金额被 OCR 读成字母时（如 1199→H99），放大标题行重新识别。

        只处理“恭喜您获得…金币”和观看完成的“+…金币”两种固定句式；
        正常数字不触发，避免每次读页面都额外跑一次 OCR。
        """
        ocr = getattr(self.phone, 'ocr_rows', None)
        image = getattr(self.phone, 'last_image', None)
        if ocr is None or not image:
            return False
        targets = []
        for index, node in enumerate(self.nodes):
            text = node.get('text', '')
            match = re.fullmatch(r'(?:恭喜您获得|[+＋])(.+?)金币', text)
            if match and not re.fullmatch(r'\d+', match.group(1).strip()):
                targets.append((index, node))
        if not targets:
            return False
        im = Image.open(BytesIO(image)).convert('RGB')
        repaired = False
        for index, node in targets:
            x1, y1, x2, y2 = bounds(node)
            if not (0 <= x1 < x2 <= im.width and 0 <= y1 < y2 <= im.height):
                continue
            pad = max(8, round(im.width*.02))
            base = im.crop((max(0, x1-pad), max(0, y1-pad),
                            min(im.width, x2+pad), min(im.height, y2+pad)))
            found = None
            # 2 倍放大对多数“H99”已够用；个别字体（如“巧0”→150）2 倍仍读错，
            # 3 倍才正确，因此逐级放大直到读出纯数字金额。
            for scale in (2, 3):
                crop = base.resize((base.width*scale, base.height*scale),
                                   Image.LANCZOS)
                out = BytesIO()
                crop.save(out, format='PNG')
                try:
                    rows = ocr(out.getvalue())
                except Exception as exc:
                    logging.warning('奖励金额重新识别失败：%s', exc)
                    continue
                for row in rows:
                    # 必须整行都是金额，避免把仍然读错的“H99”截成 99。
                    match = re.fullmatch(
                        r'(?:恭喜您获得|恭喜获得|获得|领取|[+＋])?(\d+)金币',
                        re.sub(r'\s+', '', row.get('text','')))
                    if match:
                        found = match.group(1)
                        break
                if found:
                    break
            if not found:
                continue
            prefix = '恭喜您获得' if node.get('text','').startswith('恭喜您获得') else '+'
            node.set('text', f'{prefix}{found}金币')
            self.texts[index] = node.get('text')
            logging.info('奖励金额 OCR 修复：%s', self.texts[index])
            repaired = True
        return repaired

    def wait(self, seconds):
        end = self.clock() + seconds
        while self.clock() < end:
            self.check_time()
            time.sleep(min(0.1, max(0, end-self.clock())))

    def tap(self, node):
        text = node.get('text', '')
        if BLOCKED.search(text):
            raise AutomationError('拒绝点击下载/安装/付费按钮：' + text)
        self.check_time()
        self.phone.foreground(PACKAGE)
        if node.get('ad-blue-cta') == 'true':
            # 重新读取文字、位置和颜色，避免广告换页后点击旧按钮。
            # 入场动画会让按钮上下浮动十几像素，容差内直接采用新坐标；
            # 连续 3 次都对不上才停止，避免动画帧上频繁中断整段运行。
            for attempt in range(3):
                self.read()
                entry = self.ad_browse_entry()
                if (entry is not None and entry[0].get('text') == text
                        and abs(bounds(entry[0])[1] - bounds(node)[1]) <= 20
                        and abs(bounds(entry[0])[3] - bounds(node)[3]) <= 20):
                    node = entry[0]
                    break
                if attempt < 2:
                    logging.info('广告蓝色按钮仍在变化，等待后重试')
                    self.wait(.6)
            else:
                raise AutomationError('广告蓝色按钮已变化，停止点击。')
        elif text in ('看视频','去观看','去听歌','立即抽奖','领金币') or text.startswith('浏览'):
            # 刚读完的当前帧已验证为亮橙色时直接点击，省去一次重复截屏；
            # 若缓存帧未通过则重新截屏重试，连续 3 次不过仍停止。
            cached = getattr(self.phone, 'last_image', None)
            if not (cached and is_bright_orange(cached, node)):
                for attempt in range(3):
                    current = self.phone.screenshot()
                    if is_bright_orange(current,node):
                        break
                    if attempt < 2:
                        logging.info('按钮颜色校验未通过，等待后重试')
                        self.wait(.6)
                else:
                    raise AutomationError('按钮颜色已变化，停止点击。')
        x, y = tap_point(node)
        logging.info('%s：%s', '试运行定位' if self.dry_run else '点击', text)
        if not self.dry_run:
            self.phone.call('shell','input','tap',str(x),str(y))
            self.wait(1)

    def exact(self, text):
        nodes = [n for n in self.nodes if n.get('text') == text]
        if len(nodes) != 1:
            raise AutomationError(f'按钮不唯一或不存在：{text}')
        return nodes[0]

    def close(self, center, finder=None):
        self.check_time()
        self.phone.foreground(PACKAGE)
        # 当前帧已确认 X 时直接点击，避免重复截屏拖慢关弹窗；未通过再拍新图复查。
        cached = getattr(self.phone, 'last_image', None)
        try:
            if not cached:
                raise AutomationError('no cached image')
            x, y = close_cross(cached, center)
        except AutomationError:
            current = self.phone.screenshot()
            try:
                x, y = close_cross(current, center)
            except AutomationError:
                refined = finder(current, center) if finder is not None else None
                if refined is None:
                    raise
                x, y = close_cross(current, refined)
        logging.info('关闭已识别弹窗')
        if not self.dry_run:
            self.phone.call('shell','input','tap',str(x),str(y))
            self.wait(0.8)

    def detail_scroll(self):
        """详情页内的安全随机滑动；QQ 音乐与第三方应用详情页均生效，避开系统与危险页面。"""
        if self.dry_run:
            return False
        package = self.active_package()
        # 系统选择框、安装页、桌面等一律不滑动，避免误触确认或返回桌面。
        if not package or UNSAFE_SCROLL.search(package):
            logging.info('当前应用不适合滑动：%s',package or '未知')
            return False
        # 第三方应用内不能沿用 QQ 音乐的旧识别结果，需重新确认页面性质；
        # 若 QQ 音乐内置 WebView 里 self.texts 仍残留点按钮前的“金币中心/奖励弹窗”，
        # 也先重读一次，避免把已加载的详情页误判为任务页而整段不滑动。
        if package != PACKAGE or ('金币中心' in self.texts
                                  or reward_amount(self.texts) is not None):
            self.read(allow_external=True)
        if '金币中心' in self.texts or reward_amount(self.texts) is not None:
            logging.info('已回到任务页或出现领奖弹窗，不再滑动')
            return False
        if '放弃福利' in self.texts or AD_REWARD_HINT.search('\n'.join(self.texts)):
            logging.info('当前是弹窗页面，不再滑动')
            return False
        size = Image.open(BytesIO(self.phone.last_image)).size
        width,height = size
        # 只在页面中部竖直区域滑动：上缘避开关闭叉号与状态栏，下缘避开广告按钮。
        top,bottom = int(height*.28), int(height*.72)
        start = random.randint(top,bottom)
        distance = random.randint(int(height*.12), int(height*.3))
        end = start - distance if start - distance > top else start + distance
        end = min(max(end,top),bottom)
        # 时长越短越接近惯性快滑，越长越接近匀速拖动。
        duration = random.choice((180,260,340,520))
        logging.info('浏览详情 · %s 随机%s滑动 %s 毫秒',
                     package,'向下' if end>start else '向上',duration)
        self.check_time()
        self.phone.call('shell','input','swipe',str(width//2),str(start),
                        str(width//2),str(end),str(duration))
        return True

    def return_from_detail(self, seconds):
        started = self.clock()
        # 系统跳转确认只允许一次打开，不修改默认行为。
        chooser = self.active_package()
        if CHOOSER.search(chooser):
            self.read(allow_chooser=True)
            if chooser == 'com.vivo.appfilter' and not any(
                    'QQ音乐' in text and '想要打开' in text for text in self.texts):
                raise AutomationError('不是 QQ 音乐发起的浏览跳转。')
            nodes = [n for n in self.nodes if n.get('text') in OPEN_ONCE_LABELS]
            if len(nodes) != 1:
                raise AutomationError('检测到系统打开方式选择框，但未唯一确认“仅此一次/仅打开一次”，请手动处理后重试。')
            x1,y1,x2,y2 = bounds(nodes[0])
            logging.info('系统选择框：%s', nodes[0].get('text'))
            self.phone.call('shell','input','tap',str((x1+x2)//2),str((y1+y2)//2))
            self.wait(3)
            started = self.clock()
            target = self.active_package()
        else:
            target = chooser
        if any(token in target.lower() for token in ('installer','permissioncontroller')):
            self.phone.call('shell','input','keyevent','4')
            raise AutomationError('检测到安装或权限页面，取消并停止。')
        if target == PACKAGE:
            self.read()
            if '金币中心' in self.texts:
                raise AutomationError('点击后没有进入浏览页面，未计入奖励。')
        logging.info('浏览详情 %s 秒；不点击详情页上的任何按钮', round(seconds,1))
        end = started + seconds
        scrolls = 0
        while True:
            remaining = end - self.clock()
            if remaining <= 0:
                break
            logging.info('浏览详情 · 剩余 %s 秒',round(remaining,1))
            self.wait(min(1, remaining))
            # 停留期间随机穿插滑动，最多 DETAIL_SWIPE_MAX 次，且不侵占收尾时间。
            if scrolls < DETAIL_SWIPE_MAX and end-self.clock() > 2 \
                    and random.random() < DETAIL_SWIPE_CHANCE:
                scrolls += 1
                self.detail_scroll()
        self.return_to_task()

    def at_task_page(self):
        on_task = (self.active_package() == PACKAGE
                   and ('金币中心' in self.texts or self.coin_center_page())
                   and (reward_amount(self.texts) is not None
                        or any(t in self.texts for t in
                               ('赚金币','看视频领金币','每日任务','做任务得金币'))))
        return on_task or self.on_qq_reward_page()

    def login_page(self):
        """QQ 音乐登录页：金币中心依赖账号，未登录时直接给出明确提示。"""
        joined = '\n'.join(self.texts)
        return ('手机号登录' in joined and '扫码登录' in joined
                and '用户协议' in joined)

    def coin_center_page(self):
        """金币中心主页面，兼容没有“金币中心”标题的“福利”标签样式。

        页面向下滑到任务列表后，顶部“金币收益/赚金币/兑好礼”会被滚出屏幕，
        此时只要还能看到任务类别标题，仍应视为金币中心，否则返回和滚动都会误停。
        """
        joined = '\n'.join(self.texts)
        if sum(hint in joined for hint in COIN_CENTER_HINTS) >= 2:
            return True
        # OCR 偶发把“兑好礼”读成“兕好礼”，只剩“赚金币”一个提示；
        # “赚金币 + 活动任务/还有N个任务”是金币中心独有的组合。
        if '赚金币' in joined and ('好礼' in joined or '活动任务' in joined
                                   or re.search(r'还有\s*\d+\s*个任务', joined)):
            return True
        return any(category in joined for category in CATEGORY_ORDER)

    def on_qq_coin_page(self):
        """前台是 QQ 音乐本身，而不是广告 Activity。"""
        activity = self.active_activity()
        return activity.startswith(PACKAGE + '/') and not MUSIC_AD_ACTIVITY.search(activity)

    def on_qq_reward_page(self):
        """明确的金币领奖弹窗，且不在广告 Activity。

        领奖弹窗会盖住顶部标题，OCR 偶尔把“金币中心”读成“金币中”，
        此时仍应以包名和 Activity 为准，不能因为标题缺字就拒绝确认奖励。
        """
        return reward_amount(self.texts) is not None and self.on_qq_coin_page()

    def chest_overlay(self):
        """金币中心的开宝箱等待浮层；会挡住任务列表，但可安全关闭。"""
        return bool(CHEST_OVERLAY.search('\n'.join(self.texts)))

    def press_back(self, package, double=False):
        self.check_time()
        if self.dry_run:
            return
        if double:
            # 5 次单返回都没退出，说明该广告会吞掉单个返回键，需要补发。
            # 但不能盲目连发：第一个键退出广告应用回到 QQ 音乐后，
            # 领奖弹窗随即弹出，第二个键会把这个弹窗按掉，
            # 结果就是奖励已经到账却永远等不到弹窗确认。
            # 因此先发一个键并确认页面，只有仍停在广告应用时才补发。
            logging.info('第 5 次单返回失败，改为分段返回')
            self.phone.call('shell','input','keyevent','4')
            # 回到金币中心后页面还要渲染，留足时间再决定是否补发返回键。
            self.wait(1.5)
            self.read(allow_external=True)
            if (self.at_task_page() or self.coin_center_page()
                    or '金币中心' in self.texts):
                logging.info('已回到金币中心，停止返回键')
                return
            logging.info('仍在广告应用，补发一个返回键')
            self.phone.call('shell','input','keyevent','4')
        else:
            self.phone.call('shell','input','keyevent','4')
        self.wait(1.5)

    def is_splash_ad(self):
        """判断当前是否停在 QQ 音乐开屏广告页。

        依据是右上角“跳过”标记与广告提示文案同时出现；两个条件缺一不可，
        避免把任务页或普通广告页误判成开屏广告而白等。
        """
        if '金币中心' in self.texts or self.is_music_ad_page():
            return False
        joined = '\n'.join(self.texts)
        if not SPLASH_AD.search(joined):
            return False
        # 开屏广告会带广告说明或跳转提示之一。
        return bool(re.search(r'跳转详情页或第三方应用|倾斜手机或点击|免广告|广告', joined))

    def is_qq_home(self):
        """判断是否已退到 QQ 音乐首页。

        旧版首页底部是“首页/刷歌/我的”，新版是“首页/视频/星光/我的”。
        福利标签打开的金币中心也保留同一条底部导航，因此必须先排除金币中心特征，
        否则会把金币中心误判成首页，继续按返回键退出应用。
        """
        if self.coin_center_page():
            return False
        joined = '\n'.join(self.texts)
        if re.search(r'首页.{0,12}(刷歌|唱歌|我的)|刷歌.{0,12}我的', joined, re.S):
            return True
        height = self.screen_size()[1]
        bottom = {n.get('text','') for n in self.nodes
                  if len(bounds(n)) == 4 and bounds(n)[1] >= height*.93}
        if {'首页','我的'} <= bottom:
            return True
        return sum(hint in joined for hint in HOME_HINTS) >= 2

    def home_tab(self):
        """底部导航里的“首页”标签；不唯一或不在底部时返回 None。"""
        height = self.screen_size()[1]
        found = [n for n in self.nodes if n.get('text') == '首页'
                 and len(bounds(n)) == 4 and bounds(n)[1] >= height*.9]
        return found[0] if len(found) == 1 else None

    def welfare_tab(self):
        """顶部导航里的金币入口：旧版叫“福利”，新版直接叫“金币”。"""
        height = self.screen_size()[1]
        def top(label):
            return [n for n in self.nodes if n.get('text') == label
                    and len(bounds(n)) == 4 and bounds(n)[3] < height*.15]
        for label in ('福利','金币'):
            found = top(label)
            if len(found) == 1:
                return found[0]
            if len(found) > 1:
                return None
        return None

    def recover_from_home(self):
        """停在首页任一标签页时，切到“首页”再点顶部“福利”进入金币中心。

        点完每一步都重新读取页面并核对，确认不了任务页就返回 False，不再盲按返回键。
        """
        if self.at_task_page():
            return True
        if self.welfare_tab() is None and self.home_tab() is None:
            return False
        if self.welfare_tab() is None:
            # 顶部标签栏可能在加载：先等它渲染，避免多点一次“首页”造成页面跳动。
            for _ in range(3):
                self.wait(1)
                self.read()
                if self.welfare_tab() is not None:
                    break
        if self.welfare_tab() is None:
            tab = self.home_tab()
            if tab is None:
                return False
            logging.info('停在 QQ 音乐首页标签页，先切回“首页”')
            self.tap(tab)
            self.wait(2)
            self.read()
            # 切回首页后顶部标签栏可能还在加载，多复查几次再判定失败。
            for attempt in range(4):
                if self.at_task_page():
                    logging.info('已回到金币中心')
                    return True
                if self.is_qq_home() and self.welfare_tab() is not None:
                    break
                if attempt == 3:
                    return False
                logging.info('首页仍在加载，等待后重试')
                self.wait(2)
                self.read()
        if self.at_task_page():
            return True
        tab = self.welfare_tab()
        if tab is None:
            return False
        logging.info('点击顶部“%s”进入金币中心', tab.get('text'))
        self.tap(tab)
        for attempt in range(3):
            self.wait(2)
            self.read()
            if self.at_task_page():
                logging.info('已通过“%s”入口进入金币中心', tab.get('text'))
                return True
        return False

    def recover_to_coin_center(self):
        """从广告/空白/兑好礼页逐步恢复到金币任务页，最多尝试 5 步。

        每一步都重新读取页面；不主动点“兑好礼”。广告页先点跳过/X，
        首页走“福利”，其余页面按返回，仍不行才返回 False。
        """
        if getattr(self.phone, 'call', None) is None:
            return False
        close_taps = 0
        for _ in range(5):
            if ('金币中心' in self.texts or self.coin_center_page()
                    or '金币抽奖' in self.texts or '做任务得金币' in self.texts
                    or '每日任务' in self.texts
                    or self.on_qq_reward_page() or self.chest_overlay()
                    # 领奖弹窗会遮住金币中心标题，但页面本身就在金币中心；
                    # 直接放行，交给 prepare_entry 领取/关闭。
                    or has_reward_popup(self.texts)
                    or '观看完成' in self.texts):
                return True
            back_tab = [n for n in self.nodes if n.get('text') == '赚金币']
            if len(back_tab) == 1:
                logging.info('恢复金币中心：切回“赚金币”')
                self.tap(back_tab[0])
                self.wait(2)
                self.read()
                continue
            # 幸运大转盘是内嵌 WebView，返回键无效，点左上角返回箭头；
            # 金币中心里的“金币抽奖/翻卡”只是分区文字，绝不能在这里点 (40,75)。
            if '幸运大转盘' in '\n'.join(self.texts):
                logging.info('遇到幸运大转盘：先把今日抽奖次数抽完')
                if not self.lottery_all_draws():
                    # 转盘页暂时无法继续（弹窗/广告遮挡）：退回金币中心，
                    # 避免恢复循环连续空转后把整段运行停掉。
                    logging.info('转盘页暂时无法继续，返回金币中心')
                    self.phone.call('shell','input','tap','40','75')
                    self.wait(2)
                self.read()
                continue
            if (self.is_music_ad_page(self.active_activity())
                    or self.ad_loading_page()):
                point = (ad_exit_point(self.nodes, self.screen_size()[1])
                         or self.completed_ad_exit_point())
                if point is not None:
                    self.phone.call('shell','input','tap',str(point[0]),str(point[1]))
                    self.wait(2)
                    self.read()
                    continue
                if blank_ad_page(self.phone.last_image):
                    logging.info('广告页未渲染（下半屏空白），按一次返回')
                    self.phone.call('shell','input','keyevent','4')
                    self.wait(2)
                    self.read()
                    continue
                center = find_ad_close(self.phone.last_image)
                if center is not None and close_taps < 2:
                    close_taps += 1
                    self.close(center, finder=lambda image, _center: find_ad_close(image))
                    self.wait(2)
                    self.read()
                    continue
                # H5 广告的 X 可能是假候选：点两次仍停在广告页就按返回。
                close_taps = 0
            if self.active_package() == PACKAGE and self.is_qq_home():
                return self.recover_from_home()
            logging.info('恢复金币中心：按一次返回')
            self.phone.call('shell','input','keyevent','4')
            self.wait(2)
            self.read()
        return False

    def completed_ad_exit_point(self):
        """广告页底部已显示“已完成任务”但左上角“退出”被浅色水印遮挡时的兜底坐标。"""
        if not self.is_music_ad_page() or '已完成任务' not in self.texts:
            return None
        width, height = self.screen_size()
        return scale_px(240, width, 1080), scale_px(125, height, 1920)

    def is_music_ad_page(self, activity=None):
        """判断是否停在 QQ 音乐自己的全屏广告页。

        广告页是独立 Activity（com.tencentmusic.ad.tmead.core.activity.TMECoreActivity），
        包名仍是 com.tencent.qqmusic，靠包名分不出来；而且它的顶部横幅
        “恭喜已获得奖励，继续做任务得额外奖励”与金币中心的领奖弹窗几乎一样，
        只能靠 Activity 区分。广告页右上角有叉号，用来关闭它。

        activity 为空时用 active_package 缓存下来的值；没有缓存就当作不是广告页，
        宁可漏判也不误判成广告而点错位置。
        """
        if activity is None:
            activity = getattr(self,'last_activity','')
        if not activity.startswith(PACKAGE + '/'):
            return False
        return bool(MUSIC_AD_ACTIVITY.search(activity))

    def ad_loading_page(self):
        """广告加载态页面：Activity 读不到时用页面文案兜底。

        TMECore 加载广告时窗口焦点可能不在广告 Activity 上，按 Activity
        会漏判，随后只按返回键又会被广告吞掉。这里只认广告页独有文案，
        识别后仍只点顶部“跳过/退出”或右上角已验证的 X，绝不碰下载按钮。
        """
        joined = '\n'.join(self.texts)
        return ('广告正在加载中' in joined
                or ('额外福利' in joined and '下载并打开浏览' in joined))

    def dismiss_giveup_dialog(self):
        """关闭广告后的挽留弹窗：只点“放弃福利”，绝不碰“立即下载”。"""
        for _ in range(3):
            if '放弃福利' not in self.texts:
                return False
            logging.info('广告福利弹窗，点击“放弃福利”')
            self.tap(self.exact('放弃福利'))
            self.wait(2)
            self.read()
        return True

    def continue_ad_browse(self):
        """广告提前关闭后的挽留弹窗：点“点击继续浏览”完成剩余浏览时长。

        弹窗文案为“点击广告浏览 N 秒可获得奖励 / 点击继续浏览 / 放弃领取”，
        顶部 X 和返回键都无效。只接受唯一的“点击继续浏览”且必须是亮蓝色按钮；
        点完按弹窗标注的时长等待，再重新读取页面。
        """
        match = re.search(r'点击(?:广告|跳转后|后)?浏览\s*(\d+)\s*秒[，,]?\s*(?:可|将)?(?:获得奖励|完成任务)',
                          '\n'.join(self.texts))
        buttons = [n for n in self.nodes if n.get('text') in CONTINUE_BROWSE_BUTTONS]
        if len(buttons) != 1:
            return False
        seconds = int(match.group(1)) if match else 15
        if not 1 <= seconds <= 120:
            return False
        button = buttons[0]
        # 颜色会随主题/动画变化，文本唯一即可点击，不再因颜色异常误停。
        logging.info('广告挽留弹窗：继续观看 %s 秒以保留奖励', seconds)
        self.check_time()
        self.phone.foreground(PACKAGE)
        x, y = tap_point(button)
        self.phone.call('shell','input','tap',str(x),str(y))
        self.wait(2)
        self.read()
        self.wait(seconds)
        self.read()
        # 看满时长后若仍停在广告页，点左上角 X 退出。
        if (self.is_music_ad_page(self.active_activity())
                or self.ad_loading_page()):
            center = find_ad_close(self.phone.last_image)
            if center is not None:
                logging.info('看满 %s 秒后关闭广告：%s', seconds, center)
                self.close(center, finder=lambda image, _center: find_ad_close(image))
                self.wait(2)
                self.read()
        return True

    def abandon_ad_reward(self):
        """挽留弹窗重复出现时放弃本轮奖励，返回任务页避免死循环。"""
        nodes = [n for n in self.nodes if n.get('text') in ABANDON_REWARD_BUTTONS]
        if len(nodes) != 1:
            return False
        logging.info('挽留弹窗再次出现，点击“%s”返回任务页', nodes[0].get('text'))
        self.tap(nodes[0])
        self.wait(2)
        self.read()
        return True

    def return_to_task(self, max_steps=8):
        """浏览结束后逐层返回，每一步重新识别，任务页出现就立即停。"""
        if self.dry_run:
            logging.info('试运行：不执行返回键。')
            return
        logging.info('浏览结束，开始按返回键回到金币任务页')
        single_returns = 0
        double_used = False
        restored_music = False
        splash_waited = False
        home_recovered = False
        continued_ad = False
        skipped_ad = False
        ad_clicked = False
        for step in range(max_steps+1):
            self.check_time()
            self.read(allow_external=True)
            if self.at_task_page():
                logging.info('已回到金币中心，停止返回键')
                return
            if step == max_steps:
                break
            # active_package 会顺带缓存完整 Activity，两种判定共用一次查询。
            package = self.active_package()
            # 回到 QQ 音乐后若停在开屏广告，先等它自己放完，不要按返回把它退过头。
            # 开屏广告期间可能反复出现，因此这里允许多次等待，但每次都重新识别。
            if package == PACKAGE and self.is_splash_ad():
                # 先处理 2 秒/15 秒广告挽留弹窗，再点“跳过”或 X；
                # 都没有才等待开屏广告自己放完。
                if self.continue_ad_browse():
                    continue
                point = ad_exit_point(self.nodes, self.screen_size()[1])
                if point is not None:
                    logging.info('开屏广告：点击“跳过/退出” %s', point)
                    self.phone.call('shell','input','tap',str(point[0]),str(point[1]))
                    self.wait(2)
                    self.read()
                    continue
                if getattr(self.phone, 'last_image', None):
                    center = find_ad_close(self.phone.last_image)
                    if center is not None:
                        logging.info('开屏广告关闭叉号：%s', center)
                        self.close(center, finder=lambda image, _center: find_ad_close(image))
                        continue
                if not splash_waited:
                    logging.info('停在 QQ 音乐开屏广告，等待 %s 秒后重试',SPLASH_AD_WAIT)
                else:
                    logging.info('仍在开屏广告，再等待 %s 秒',SPLASH_AD_WAIT)
                self.wait(SPLASH_AD_WAIT)
                splash_waited = True
                continue
            # 在 QQ 音乐里却既不是金币中心也不是开屏广告，说明已经退过头到了首页。
            # 继续按返回只会越退越深甚至退出应用；而首页此时已在前台，
            # am start 只会把 intent 投递给当前实例、不会回到金币中心。
            # 新版首页顶部有唯一的“福利”标签，点它可直接进入金币中心并核对。
            if package == PACKAGE and self.is_qq_home():
                if home_recovered or not self.recover_from_home():
                    raise AutomationError('已退到 QQ 音乐首页，无法安全回到金币中心，已停止。')
                home_recovered = True
                return
            if double_used and not restored_music and package != PACKAGE:
                logging.info('双返回后尚未确认回到 QQ 音乐，恢复应用并核对任务页')
                self.phone.call('shell','am','start','-n',PACKAGE+'/com.tencent.qqmusic.activity.AppStarterActivity')
                restored_music = True
                self.wait(3)
                continue
            if package == PACKAGE and '放弃福利' in self.texts:
                self.tap(self.exact('放弃福利'))
                continue
            # 提前关闭广告会弹“点击继续浏览”挽留框；先继续浏览保留奖励，
            # 该弹窗再次出现时说明广告计时异常，放弃本轮奖励返回任务页。
            if package == PACKAGE and not continued_ad and self.continue_ad_browse():
                continued_ad = True
                continue
            # 挽留弹窗的“放弃领取”能直接回金币中心；按返回会把 QQ 音乐
            # 退到推荐页，所以优先用弹窗自带的按钮退出。
            if package == PACKAGE and self.abandon_ad_reward():
                continue
            # 某些广告拦截返回键：只要顶部出现领奖提示就改用已校准的关闭叉号。
            # 文案按“恭喜+奖励”宽松匹配，且不限制步数——第 1 步就能识别出来，
            # 否则会一直按返回键直到耗尽次数。
            top = self.top_text()
            # QQ 音乐自身的领奖弹窗不按广告处理，避免误点广告页的关闭位。
            # 但广告页是独立 Activity，即使横幅文案与领奖弹窗相似也必须点叉号，
            # 否则包名始终是 com.tencent.qqmusic，会一直按返回键退不出去。
            music_ad = package == PACKAGE and (self.is_music_ad_page()
                                               or self.ad_loading_page())
            popup_hint = (package == PACKAGE and AD_REWARD_HINT.search(top)
                          and not QQ_REWARD_POPUP.search('\n'.join(self.texts)))
            if music_ad or popup_hint:
                # 挽留弹窗先继续看满时长，再考虑 CTA/跳过。
                if self.continue_ad_browse():
                    continue
                if not ad_clicked and self.click_ad_card():
                    ad_clicked = True
                    continue
                # 未完看的奖励广告先点 CTA 看满时长；提前跳过会丢奖励并卡在落地页。
                # 用宽松正则 AD_REWARD_HINT 判断顶部领奖横幅，避免 OCR 漏“已”字误重进。
                browse = self.ad_browse_entry()
                if (browse is not None
                        and not AD_REWARD_HINT.search('\n'.join(self.texts))):
                    node, seconds = browse
                    logging.info('广告未完成，先完成 %s 秒浏览', seconds)
                    self.tap(node)
                    self.wait(seconds + 2)
                    self.read()
                    continue
                # 跳过只用一次；失败后改点关闭叉号（可能在右上或左上）。
                if music_ad and not skipped_ad:
                    point = (ad_exit_point(self.nodes, self.screen_size()[1])
                             or self.completed_ad_exit_point())
                    if point is not None:
                        logging.info('广告页顶部“跳过/退出”：%s',point)
                        self.phone.call('shell','input','tap',str(point[0]),str(point[1]))
                        skipped_ad = True
                        self.wait(2)
                        continue
            # 任何一步都先找广告关闭叉号（右上/左上深色圆底）；
            # TMECore 落地页不响应返回键，只能点 X。
            if getattr(self.phone, 'last_image', None):
                center = find_ad_close(self.phone.last_image)
                if center is not None:
                    logging.info('广告页关闭叉号：%s',center)
                    self.close(center, finder=lambda image, _center: find_ad_close(image))
                    continue
            if 'launcher' in package.lower():
                self.phone.call('shell','am','start','-n',PACKAGE+'/com.tencent.qqmusic.activity.AppStarterActivity')
                self.wait(1)
                continue
            # 第 1 次返回已回到 QQ 音乐主容器（AppStarterActivity）但金币中心/弹窗
            # 还在渲染时，先等 1.5 秒复读一次，避免盲按第 2 次返回退回首页再点“福利”。
            if (single_returns >= 1 and package == PACKAGE
                    and getattr(self, 'last_activity', '').endswith('AppStarterActivity')
                    and not self.is_qq_home() and not music_ad):
                self.wait(1.5)
                self.read(allow_external=True)
                if self.at_task_page():
                    logging.info('已回到金币中心，停止返回键')
                    return
            double = single_returns >= 5 and not double_used
            if not double:
                logging.info('第 %s 次单返回；当前应用：%s',single_returns+1,package or '未知')
            self.press_back(package, double=double)
            if double:
                double_used = True
            else:
                single_returns += 1
        raise AutomationError('多次返回后仍未确认金币中心，已停止并保存现场。')

    def candidates(self):
        # 只在弹窗已关闭的金币中心查找这两种亮橙色按钮。
        if reward_amount(getattr(self,'texts',[])) is not None:
            return []
        rows = [n for n in self.nodes if n.get('text','') in
                ('看视频','去观看','去听歌','立即抽奖','领金币')]
        result = []
        for n in rows:
            _, y1, _, y2 = bounds(n)
            blocked_row = any(BLOCKED.search(other.get('text','')) and
                abs((bounds(other)[1]+bounds(other)[3])/2-(y1+y2)/2) < 100
                for other in self.nodes)
            if not blocked_row and is_bright_orange(self.phone.last_image,n):
                result.append(n)
        return sorted(result,key=lambda n:(n.get('text') != '看视频', bounds(n)[1]))

    def category_nodes(self, category):
        if category == '去观看':
            # 卡片标题可读，右侧按钮文字常被宝箱图标遮挡。
            return [n for n in self.nodes if '去观看' in n.get('text','')
                    or ('点击广告' in n.get('text','')
                        and '领福利' in n.get('text',''))]
        if category == '宝箱领金币':
            return [n for n in self.nodes if '制作人' in n.get('text','')
                    or '宝箱' in n.get('text','')]
        return [n for n in self.nodes if category in n.get('text','')]

    def card_ad_entry(self):
        """“点击广告 即可领福利”卡片的浏览入口。

        OCR 读不到被宝箱遮挡的“去观看”文字，按卡片标题定位右侧亮橙色按钮，
        只在卡片范围内找橙色矩形，找不到就返回 None，不猜坐标。
        """
        anchors = [n for n in self.nodes if '点击广告' in n.get('text','')
                   and '领福利' in n.get('text','')]
        if len(anchors) != 1 or not getattr(self.phone, 'last_image', None):
            return None
        im = Image.open(BytesIO(self.phone.last_image)).convert('RGB')
        _, y1, _, _ = bounds(anchors[0])
        bx1 = round(im.width*.78)
        bx2 = im.width - 4
        by1 = max(0, y1-10)
        by2 = min(im.height, y1+120)
        xs, ys = [], []
        for y in range(by1, by2, 2):
            for x in range(bx1, bx2, 2):
                r, g, b = im.getpixel((x, y))
                if r >= 230 and 95 <= g <= 195 and b <= 65:
                    xs.append(x); ys.append(y)
        if len(xs) < 40:
            return None
        node = ET.Element('node', text='去观看',
                          bounds=f'[{min(xs)},{min(ys)}][{max(xs)},{max(ys)}]')
        if not is_bright_orange(self.phone.last_image, node):
            return None
        return node

    def claim_candidates(self):
        """领取类按钮：定时领金币是橙色，宝箱领金币是红色。"""
        if reward_amount(self.texts) is not None:
            return []
        rows = [n for n in self.nodes if n.get('text') in ('领金币','待领取')]
        result = []
        for n in rows:
            _, y1, _, y2 = bounds(n)
            blocked_row = any(BLOCKED.search(other.get('text','')) and
                abs((bounds(other)[1]+bounds(other)[3])/2-(y1+y2)/2) < 100
                for other in self.nodes)
            if not blocked_row and (is_bright_orange(self.phone.last_image, n)
                                    or is_bright_red(self.phone.last_image, n)):
                result.append(n)
        return result

    def category_entries(self):
        category = getattr(self,'category',CATEGORY_ORDER[0])
        anchors = self.category_nodes(category)
        label = {'看视频领金币':'看视频','看视频得高额金币':'看视频',
                 '抽奖赢金币':'立即抽奖','去观看':'去观看',
                 '听歌得金币':'去听歌'}.get(category,'领金币')
        if category in ('定时领金币','宝箱领金币'):
            if self.clock() < getattr(self,'claim_cooldowns',{}).get(category,0):
                return []
            entries = self.claim_candidates()
        else:
            entries = [n for n in self.candidates() if n.get('text') == label]
        if category == '去观看' and not entries:
            fallback = self.card_ad_entry()
            if fallback is not None:
                entries = [fallback]
        limit = 200 if category in ('去观看','宝箱领金币') else 120
        return [n for n in entries if any(
            abs((bounds(n)[1]+bounds(n)[3])/2-(bounds(a)[1]+bounds(a)[3])/2) < limit
            for a in anchors)]

    def exhaustion_reason(self, in_task=False):
        # 耗尽提示必须位于当前类别自己的任务行附近；“听歌得金币 明日再来”
        # 之类的其他任务提示不能用来结束正在做的看视频类别。
        anchors = self.category_nodes(getattr(self,'category',CATEGORY_ORDER[0]))
        if in_task and not anchors:
            return None
        return next((n.get('text') for n in self.nodes if EXHAUSTED.search(n.get('text',''))
                     and any(abs((bounds(n)[1]+bounds(n)[3])/2-
                                 (bounds(a)[1]+bounds(a)[3])/2) < 160 for a in anchors)),None)

    def complete_category(self, reason, forced=False):
        if not forced and (not reason or not EXHAUSTED.search(reason)):
            raise AutomationError('缺少类别已完成的明确证据，禁止切换任务。')
        current = getattr(self,'category',CATEGORY_ORDER[0])
        self.finished_categories.add(current)
        logging.info('类别 %s 已无法继续：%s',current,reason)
        remaining = [c for c in CATEGORY_ORDER if c not in self.finished_categories]
        if not remaining:
            self.category = None
            return
        self.category = remaining[0]
        logging.info('开始下一类任务：%s',self.category)

    def ad_browse_entry(self):
        # 挽留弹窗里的标题“点击广告浏览15秒”不是按钮；有继续按钮时
        # 交给 continue_ad_browse 处理，不能当 CTA 反复点击。
        if any(n.get('text') in CONTINUE_BROWSE_BUTTONS for n in self.nodes):
            return None
        # 挽留弹窗（“放弃奖励 / 继续浏览”等）遮挡广告页时，交由 continue_ad_browse /
        # abandon_ad_reward 处理，避免弹窗标题与底部按钮同时命中导致“不唯一”。
        if any(t in getattr(self, 'texts', ()) for t in ABANDON_REWARD_BUTTONS):
            return None
        top = self.top_text()
        if BLOCKED.search(top):
            return None
        top_limit = scale_px(500, self.screen_size()[1], 2800)
        explicit = [n for n in self.nodes if bounds(n)[1] >= top_limit
                    and not BLOCKED.search(n.get('text',''))
                    and re.fullmatch(r'点击.*?浏览[0-9０-９]+(?:秒|s|S).*',n.get('text',''))]
        seconds = None
        if '点击' in top and re.search(r'可获得奖励|完成任务', top):
            duration = re.search(r'(?:浏览|看)([0-9０-９]+)(?:秒|s|S)', top)
            if duration and 1 <= int(duration.group(1)) <= 120:
                seconds = int(duration.group(1))
        if seconds is None:
            # 顶部横幅偶尔被浅色视频水印（如白色 TRIPO Logo）遮挡导致 OCR 读不出；
            # 若底部按钮本身已明确写出“点击跳转后浏览N秒”且不在金币中心，直接按按钮时长进入。
            if (not explicit or '金币中心' in self.texts or self.coin_center_page()):
                return None
            if len(explicit) != 1:
                exact = [n for n in explicit
                         if re.fullmatch(r'点击(?:继续|广告|后)?浏览[0-9０-９]+(?:秒|s|S)',
                                         n.get('text','').strip())]
                if len(exact) == 1:
                    explicit = exact
                else:
                    return None
            button_seconds = int(re.search(r'浏览([0-9０-９]+)',explicit[0].get('text')).group(1))
            if not 1 <= button_seconds <= 120:
                return None
            return explicit[0], button_seconds
        # 广告页顶部提示也含“点击浏览15秒”，只接受位于页面下方的实际按钮。
        if explicit:
            if len(explicit) != 1:
                # 现场页面同时有说明文字“点击后浏览10秒可获得奖励哦”和按钮
                # “点击浏览10秒”；优先取文本最简洁、精确匹配的实际按钮。
                # 实际按钮可能写“点击继续浏览3秒”，提示文字则带“可获得奖励”后缀。
                exact = [n for n in explicit
                         if re.fullmatch(r'点击(?:继续|广告|后)?浏览[0-9０-９]+(?:秒|s|S)',
                                         n.get('text','').strip())]
                if len(exact) == 1:
                    explicit = exact
                else:
                    raise AutomationError('点击浏览按钮不唯一，停止。')
            button_seconds = int(re.search(r'浏览([0-9０-９]+)',explicit[0].get('text')).group(1))
            if seconds != button_seconds:
                raise AutomationError('顶部与按钮的浏览时长不一致，停止。')
            return explicit[0], seconds
        details = [n for n in self.nodes if n.get('text') == '了解详情'
                   and bounds(n)[1] >= top_limit]
        if len(details) == 1:
            return details[0], seconds
        if details:
            raise AutomationError('了解详情按钮不唯一，停止。')
        blue = blue_ad_buttons(getattr(getattr(self,'phone',None),'last_image',None), self.nodes)
        if len(blue) > 1:
            raise AutomationError('跳转提示上方存在多个蓝色按钮，停止以免误点。')
        if blue:
            blue[0].set('ad-blue-cta','true')
            logging.info('识别广告蓝色入口：%s，浏览 %s 秒',blue[0].get('text'),seconds)
            return blue[0], seconds
        return None

    def bonus_entry(self):
        if not has_reward_popup(self.texts):
            return None
        # 弹窗式浏览领取：浏览N秒再领M金币，N 可能是 5/15/30…，
        # OCR 还会把“15”读成“巧”，按句式解析实际时长。
        pattern = re.compile(r'浏览(?:([0-9０-９]+)|巧)(?:秒|s|S)再领[0-9０-９巧]+金币')
        matches = []
        for n in self.nodes:
            match = pattern.fullmatch(n.get('text',''))
            if not match or not is_bright_orange(self.phone.last_image, n):
                continue
            if match.group(1):
                digits = match.group(1).translate(
                    str.maketrans('０１２３４５６７８９','0123456789'))
                seconds = int(digits)
            else:
                seconds = 15
            if not 1 <= seconds <= 120:
                continue
            n.set('bonus-seconds', str(seconds))
            matches.append(n)
        if len(matches) > 1:
            raise AutomationError('追加浏览按钮不唯一，停止以免误点。')
        return matches[0] if matches else None

    def ad_download_cta(self):
        """广告页唯一的“立即下载/立即安装”CTA；模拟器有下载保护，用户确认可点。"""
        if ('放弃福利' in self.texts or '恭喜已获得奖励' in self.texts
                or reward_amount(self.texts) is not None):
            return None
        if not (self.is_music_ad_page(self.active_activity())
                or self.ad_loading_page()):
            return None
        # 只认“立即下载”（模拟器授权范围）；“立即安装”会拉起系统安装器，绝不触碰。
        nodes = [n for n in self.nodes if n.get('text') == '立即下载']
        return nodes[0] if len(nodes) == 1 else None

    def tap_ad_download(self, node):
        """点击广告的下载 CTA；模拟器上不会真正下载，也没有安装提示。"""
        foreground = getattr(self.phone, 'foreground', None)
        call = getattr(self.phone, 'call', None)
        if foreground is None or call is None:
            return False
        self.check_time()
        foreground(PACKAGE)
        x, y = tap_point(node)
        logging.info('广告下载 CTA（模拟器不会真正下载）：%s', node.get('text'))
        self.phone.call('shell','input','tap',str(x),str(y))
        self.wait(2)
        self.read()
        return True

    def click_ad_card(self):
        """“点一下广告可获得奖励”：在全屏广告画面中央点一次领奖。"""
        joined = '\n'.join(self.texts)
        if '奖励' not in joined:
            return False
        if not any(k in joined for k in
                   ('点下广','点一下广','点击一下广','点击广告','点一下广告')):
            return False
        logging.info('“点一下广告”领奖：点击广告画面')
        self.check_time()
        foreground = getattr(self.phone, 'foreground', None)
        if foreground is not None:
            foreground(PACKAGE)
        call = getattr(self.phone, 'call', None)
        if call is None:
            return False
        call('shell','input','tap','540','850')
        self.wait(2)
        self.read()
        return True

    def chest_ad_bonus(self):
        """开宝箱浮层的“浏览广告+N金币”：点击并浏览广告领取额外奖励。"""
        matches = [n for n in self.nodes
                   if re.fullmatch(r'浏览广告\s*[+＋]?\s*[0-9０-９]+\s*金币',
                                   n.get('text',''))]
        if len(matches) != 1 or not hasattr(self.phone, 'foreground'):
            return False
        node = matches[0]
        self.check_time()
        self.phone.foreground(PACKAGE)
        x, y = tap_point(node)
        logging.info('开宝箱浮层：点击“%s”领取额外奖励', node.get('text'))
        self.phone.call('shell','input','tap',str(x),str(y))
        self.wait(2)
        self.return_from_detail(detail_seconds(15))
        self._progress = True
        return True

    def close_chest_overlay(self):
        """关闭开宝箱等待浮层；返回是否因试运行而停在关闭前。"""
        if not self.chest_overlay():
            return False
        # 浮层上有“浏览广告+N金币”时先领额外奖励，再考虑关闭。
        if self.chest_ad_bonus():
            self.read()
            if not self.chest_overlay():
                return False
        width, height = self.screen_size()
        # “等待期间看广告额外领金币”浮层的 X 很细，中心线逐像素扫描
        # 才稳定（实测 1080×1920 在 540,1363）；先试这条快路径。
        center = find_chest_close(self.phone.last_image)
        if center is not None:
            logging.info('开宝箱浮层关闭叉号（中心线扫描）：%s', center)
        else:
            center = find_popup_close(self.phone.last_image,
                                      (width//2, scale_px(2350, height, 2800)))
        if center is None:
            # 可能是浮层淡入过程中的截图；重新截图再找两次。
            for attempt in range(2):
                self.wait(2)
                self.read()
                if not self.chest_overlay():
                    return False
                center = find_chest_close(self.phone.last_image)
                if center is not None:
                    logging.info('重新截图后定位开宝箱浮层关闭叉号：%s', center)
                    break
        if center is None:
            # 浮层标题已由 OCR 确认，但叉号仍无法识别：按实测固定位置
            # （屏幕中线、屏高 71%）点一次。该位置在任务列表空白处，
            # 即使浮层消失也不会触发下载等敏感按钮。
            logging.info('未识别开宝箱浮层关闭叉号，按固定位置尝试关闭')
            self.phone.call('shell','input','tap',
                            str(width//2), str(round(height*.71)))
            self.wait(2)
            self.read()
            if not self.chest_overlay():
                return False
            raise AutomationError('开宝箱浮层仍未关闭，停止。')
        logging.info('检测到开宝箱等待浮层，先关闭再继续任务')
        self.close(center, finder=lambda image, _center: find_chest_close(image))
        if self.dry_run:
            logging.info('试运行在关闭前停止；关闭后需重新读取页面。')
            return True
        self.read()
        if self.chest_overlay():
            raise AutomationError('开宝箱浮层尚未关闭，停止。')
        if not self.on_qq_coin_page() and reward_amount(self.texts) is None:
            raise AutomationError('关闭开宝箱浮层后已不在金币中心，停止。')
        return False

    def category_cooled(self, category):
        """类别冷却中（连续无奖励被暂停）时不再优先选择它。"""
        return self.clock() < getattr(self,'claim_cooldowns',{}).get(category, 0)

    def video_button_visible(self):
        """屏上已有“看视频”按钮（哪怕颜色暂未通过）时，绝不下滑。"""
        return any(n.get('text','') == '看视频' for n in self.nodes)

    def popup_browse_entry(self):
        """页面上的浏览领金币卡片：点击广告领福利、完成广告任务领奖励。

        这类入口反复出现、过期就换，必须先做完；它们不是弹窗，白名单按
        卡片标题定位同行的橙色按钮，找不到就返回 None，不猜坐标。
        """
        if reward_amount(getattr(self,'texts',[])) is not None:
            return None
        anchors = [n for n in self.nodes
                   if ('点击广告' in n.get('text','') and '领福利' in n.get('text',''))
                   or '完成广告任务' in n.get('text','')]
        if not anchors:
            return None
        image = getattr(getattr(self,'phone',None),'last_image',None)
        found = []
        for n in self.nodes:
            text = n.get('text','')
            if text not in ('浏览广告','待领取','去观看'):
                continue
            cy = (bounds(n)[1]+bounds(n)[3])/2
            if not any(abs(cy-(bounds(a)[1]+bounds(a)[3])/2) < 140 for a in anchors):
                continue
            if any(BLOCKED.search(other.get('text','')) and
                   abs((bounds(other)[1]+bounds(other)[3])/2-cy) < 100
                   for other in self.nodes):
                continue
            if text == '待领取':
                found.append(n)
            elif image is not None and (is_bright_orange(image,n)
                                        or is_bright_red(image,n)):
                found.append(n)
        return sorted(found,key=lambda n: bounds(n)[1])[0] if found else None

    def prepare_entry(self):
        if not hasattr(self,'finished_categories'):
            self.finished_categories = set()
        if not hasattr(self,'claim_cooldowns'):
            self.claim_cooldowns = {}
        if not hasattr(self,'claim_seen'):
            self.claim_seen = {}
        if not hasattr(self,'deadline'):
            self.deadline = None
        if getattr(self, '_fresh_screen', False) and getattr(self, 'texts', None):
            self._fresh_screen = False
        else:
            self.read()
        if ('金币中心' not in self.texts and not self.coin_center_page()
                and not self.on_qq_reward_page() and not self.chest_overlay()):
            if not self.recover_to_coin_center():
                raise AutomationError('请从金币中心开始。')
        # 关闭领奖弹窗后可能露出开宝箱浮层，反过来关闭浮层后也可能弹出奖励。
        # 反复交替时最多处理 3 次，仍不收敛就停止。
        for _ in range(3):
            if self.close_chest_overlay():
                return None
            # “观看完成”弹窗即使金额没读出来，也要先关掉再找任务入口。
            if not has_reward_popup(self.texts) and '观看完成' not in self.texts:
                # 没有奖励弹窗了：下一个弹窗可以重新领追加奖励。
                self._bonus_done = False
                break
            # 同一个奖励弹窗的追加浏览只领一次；领过就直接关掉弹窗，
            # 否则会反复点同一个按钮，把看视频任务无限往后拖。
            bonus = self.bonus_entry()
            if bonus is not None and not getattr(self, '_bonus_done', False):
                self._bonus_done = True
                logging.info('继续当前任务的追加浏览奖励：%s',bonus.get('text'))
                return bonus
            width, height = self.screen_size()
            expected_y = scale_px(1960 if '观看完成' in self.texts else 2350, height, 2800)
            center = None
            for delta in (0,-8,8,-16,16,-24,24,-32,32):
                center = find_popup_close(self.phone.last_image,
                                          (width//2, expected_y+scale_px(delta, height, 2800)))
                if center is not None:
                    break
            if center is None:
                raise AutomationError('未定位领奖弹窗关闭叉号。')
            self.close(center, finder=find_popup_close)
            self._bonus_done = False
            if self.dry_run:
                logging.info('试运行在关闭前停止；关闭后的按钮需重新读取页面。')
                return None
            # 必须重新截图，不能点击遮罩背后的旧坐标。
            # 弹窗有淡出动画，点击后可能还要几秒才从 OCR 里消失；
            # 最多再等 6 秒，仍能看到弹窗才停止。
            self.read()
            for attempt in range(4):
                still_open = (has_reward_popup(self.texts)
                              or '观看完成' in self.texts
                              or ('金币中心' not in self.texts
                                  and not self.coin_center_page()
                                  and not self.on_qq_coin_page()))
                if not still_open:
                    break
                if attempt == 2:
                    # 带内嵌广告位的奖励弹窗会吞掉 X 的点击（实测点 X 和点空白
                    # 都无反应），只有返回键能退出；奖励在弹窗出现时已到账。
                    if (has_reward_popup(self.texts)
                            or '观看完成' in self.texts):
                        logging.info('弹窗关闭叉号无效，改按返回退出浮层')
                        self.phone.call('shell','input','keyevent','4')
                        self.wait(2)
                        self.read()
                    self._bonus_done = False
                    if ('金币中心' not in self.texts and not self.coin_center_page()
                            and not self.on_qq_reward_page()):
                        self.recover_to_coin_center()
                        self.read()
                    break
                if attempt == 3:
                    raise AutomationError('尚未确认弹窗关闭，停止。')
                logging.info('弹窗仍在关闭中，等待后重试')
                self.wait(2)
                self.read()
        else:
            raise AutomationError('奖励弹窗反复出现，停止。')
        # 单次页内扫描：每到一个位置先看能否领取，再按优先级找任务。
        # 有可领取的就停下领取，不再按类别重复上下滑动。
        for step in range(7):
            if self.resolve_overlay():
                return self.prepare_entry()
            # 弹窗式浏览领金币（广告卡片）先做完，再做看视频。
            card = None if self.category_cooled('弹窗浏览') else self.popup_browse_entry()
            if card is not None:
                self.category = '弹窗浏览'
                logging.info('优先弹窗式浏览领金币：%s', card.get('text'))
                return card
            # 当前屏有“看视频领金币”就优先做，不先领取、也不下滑；冷却期跳过。
            self.category = CATEGORY_ORDER[0]
            entries = [] if self.category_cooled(self.category) else self.category_entries()
            if not entries and self.video_button_visible():
                # 按钮在屏上但颜色/弹窗残影暂时没通过：重读复判，不下滑。
                for _ in range(3):
                    self.wait(2)
                    self.read()
                    entries = self.category_entries()
                    if entries:
                        break
                if (not entries and not self.category_cooled(self.category)):
                    # 区块标题被轮播挤掉时，按唯一亮橙色“看视频”按钮直接执行。
                    direct = [n for n in self.nodes if n.get('text') == '看视频'
                              and is_bright_orange(self.phone.last_image, n)]
                    if len(direct) == 1:
                        entries = direct
            if entries:
                logging.info('优先看视频领金币：%s', entries[0].get('text'))
                return entries[0]
            result = self.claim_any_reward()
            if isinstance(result, ET.Element):
                return result
            if result:
                return self.prepare_entry()
            entry = self.scan_screen_once()
            if entry is not None:
                return entry
            fallback = self.fallback_bonus_actions()
            if isinstance(fallback, ET.Element):
                return fallback
            if fallback:
                return self.prepare_entry()
            if step < 6 and not self.video_button_visible():
                self.scroll_page('down')
        for step in range(6):
            if self.resolve_overlay():
                return self.prepare_entry()
            # 弹窗式浏览领金币（广告卡片）先做完，再做看视频。
            card = None if self.category_cooled('弹窗浏览') else self.popup_browse_entry()
            if card is not None:
                self.category = '弹窗浏览'
                logging.info('优先弹窗式浏览领金币：%s', card.get('text'))
                return card
            # 当前屏有“看视频领金币”就优先做，不先领取、也不下滑；冷却期跳过。
            self.category = CATEGORY_ORDER[0]
            entries = [] if self.category_cooled(self.category) else self.category_entries()
            if not entries and self.video_button_visible():
                for _ in range(3):
                    self.wait(2)
                    self.read()
                    entries = self.category_entries()
                    if entries:
                        break
                if (not entries and not self.category_cooled(self.category)):
                    direct = [n for n in self.nodes if n.get('text') == '看视频'
                              and is_bright_orange(self.phone.last_image, n)]
                    if len(direct) == 1:
                        entries = direct
            if entries:
                logging.info('优先看视频领金币：%s', entries[0].get('text'))
                return entries[0]
            result = self.claim_any_reward()
            if isinstance(result, ET.Element):
                return result
            if result:
                return self.prepare_entry()
            entry = self.scan_screen_once()
            if entry is not None:
                return entry
            fallback = self.fallback_bonus_actions()
            if isinstance(fallback, ET.Element):
                return fallback
            if fallback:
                return self.prepare_entry()
            if step < 5 and not self.video_button_visible():
                self.scroll_page('up')
        logging.info('所有已适配任务类别均已完成。')
        # 广告任务可能临时耗尽，定时/宝箱领取也要等刷新；进入低频刷新等待，
        # 任务恢复就继续，直到运行时限或 3 小时。
        if self.dry_run or getattr(self, '_idle_retry', False):
            return None
        self._idle_retry = True
        try:
            for _ in range(180):
                self.check_time()
                # 先立即检查可领取按钮，有就连续领，不空等 60 秒。
                result = self.claim_any_reward()
                if isinstance(result, ET.Element):
                    return result
                if result:
                    continue
                # 空闲时也要把抽奖/翻卡这类兜底入口走一遍，否则今日剩余
                # 抽奖次数会在“所有类别已完成”后一整天都没人点。
                if self.fallback_bonus_actions():
                    continue
                logging.info('暂无可接任务/领取按钮，等待 60 秒后刷新金币中心')
                self.wait(60)
                self.refresh_coin_center()
                self.read()
                if ('金币中心' not in self.texts and not self.coin_center_page()
                        and not self.on_qq_reward_page() and not self.chest_overlay()):
                    logging.info('刷新后不在金币中心，继续等待')
                    continue
                self.finished_categories.clear()
                self.category = CATEGORY_ORDER[0]
                entry = self.prepare_entry()
                if entry is not None:
                    return entry
            return None
        finally:
            self._idle_retry = False

    def listen_task(self, node):
        """听歌任务：点“去听歌”后播放 30 秒，再回金币中心领取待领取奖励。"""
        logging.info('听歌任务：%s，播放约 35 秒', node.get('text'))
        self.tap(node)
        self.wait(35)
        self.read()
        if ('金币中心' not in self.texts and not self.coin_center_page()
                and not self.on_qq_reward_page()):
            self.return_to_task()
        return self.claim_any_reward()

    def lottery_task(self, node):
        """金币抽奖：点“立即抽奖”，能正常返回就领取奖励；空白 H5 则返回。"""
        logging.info('金币抽奖：%s', node.get('text'))
        self.tap(node)
        self.wait(10)
        self.read()
        bonus = self.bonus_entry()
        if bonus is not None:
            logging.info('抽奖后出现追加奖励：%s', bonus.get('text'))
            return bonus
        amount = reward_amount(self.texts)
        if amount is not None:
            logging.info('抽奖显示 %s 金币', amount)
        if ('金币中心' not in self.texts and not self.coin_center_page()
                and not self.on_qq_reward_page()):
            self.return_to_task()
        return self.claim_any_reward()

    def dismiss_current_ad(self):
        """关闭当前广告页：优先继续观看，其次跳过/X。"""
        if self.continue_ad_browse():
            return True
        point = ad_exit_point(self.nodes, self.screen_size()[1])
        if point is not None:
            self.phone.call('shell','input','tap',str(point[0]),str(point[1]))
            self.wait(2)
            self.read()
            return True
        if getattr(self.phone, 'last_image', None):
            center = find_ad_close(self.phone.last_image)
            if center is not None:
                self.close(center, finder=lambda image, _center: find_ad_close(image))
                self.wait(2)
                self.read()
                return True
        return False

    def lottery_all_draws(self):
        """幸运大转盘：按今日剩余次数连续抽完，再回金币中心。"""
        joined = '\n'.join(self.texts)
        # 结果弹窗/广告可能遮住“今日剩余抽奖次数”；只要还在转盘页就继续，
        # 由循环里的弹窗/广告分支处理，次数读不到时再重试。
        if '幸运大转盘' not in joined and '今日剩余抽奖次数' not in joined:
            return False
        call = getattr(self.phone, 'call', None)
        if call is None:
            return False
        popup_stuck = 0
        unreadable = 0
        blind = 0
        for _ in range(30):
            joined = '\n'.join(self.texts)
            match = re.search(r'今日剩余抽奖次数\s*(\d+)', joined)
            remaining = int(match.group(1)) if match else None
            if remaining == 0:
                self._lottery_done = True
                break
            # 结果弹窗有“恭喜您获得”和“恭喜获得”两种写法；弹窗挡住计数时
            # 必须先关掉，否则会把剩余次数当成读不到而提前退出。
            result_popup = ('翻倍后' in joined
                            or ('恭喜' in joined and '金币' in joined))
            if result_popup:
                width, height = self.screen_size()
                center = find_popup_close(self.phone.last_image, (width//2, height//2))
                if center is not None:
                    logging.info('关闭抽奖结果弹窗：%s', center)
                    self.close(center, finder=find_popup_close)
                else:
                    logging.info('抽奖结果弹窗：按固定关闭位 (539,1718)')
                    call('shell','input','tap','539','1718')
                self.wait(2)
                self.read()
                popup_stuck += 1
                if popup_stuck >= 3 and ('恭喜' in '\n'.join(self.texts)):
                    logging.info('抽奖结果弹窗无法关闭，先返回金币中心')
                    break
                continue
            popup_stuck = 0
            if (self.is_music_ad_page(self.active_activity())
                    or self.ad_loading_page()):
                if ('恭喜已获得奖励' in joined
                        or reward_amount(self.texts) is not None):
                    logging.info('广告已提示恭喜获得奖励，点 X 退出')
                    center = find_ad_close(self.phone.last_image)
                    if center is not None:
                        self.close(center, finder=lambda image, _c: find_ad_close(image))
                    self.wait(2)
                    self.read()
                    continue
                self.continue_ad_browse()
                self.read()
                if (self.is_music_ad_page(self.active_activity())
                        or self.ad_loading_page()):
                    cta = self.ad_download_cta()
                    if cta is not None:
                        logging.info('广告下载 CTA（模拟器不会真正下载）')
                        self.tap_ad_download(cta)
                if (self.is_music_ad_page(self.active_activity())
                        or self.ad_loading_page()):
                    center = find_ad_close(self.phone.last_image)
                    if center is not None:
                        self.close(center, finder=lambda image, _c: find_ad_close(image))
                self.read()
                continue
            if remaining is None:
                # 抽奖广告有时跳到外部应用/落地页；先返回 QQ 音乐再继续抽，
                # 否则会一直读不到次数而把剩余次数落下。
                if self.active_package() != PACKAGE:
                    logging.info('抽奖页被外部广告覆盖，先返回再继续')
                    self.phone.call('shell','input','keyevent','4')
                    self.wait(2)
                    self.read()
                    continue
                # 结果弹窗/广告会遮住计数；只要还在转盘页就重新截图再读。
                # 注意不能只凭“抽奖”二字判断：金币中心也有“金币抽奖”分区。
                if '幸运大转盘' in joined:
                    unreadable += 1
                    if unreadable >= 10:
                        # 计数被结果弹窗/广告长期遮挡时，只要抽奖按钮还在就继续点，
                        # 否则会把“今日剩余次数”整批落下。
                        draw = [n for n in self.nodes if '抽' in n.get('text','')
                                and not any(word in n.get('text','')
                                            for word in ('剩余','抽奖赢金币','金币抽奖'))
                                and bounds(n)[1] > 900]
                        if draw and blind < 8:
                            blind += 1
                            unreadable = 0
                            logging.info('计数不可读，仍点击一次抽奖（第 %s 次）', blind)
                            self.check_time()
                            self.phone.foreground(PACKAGE)
                            x, y = tap_point(draw[0])
                            call('shell','input','tap',str(x),str(y))
                            self.wait(6)
                            self.read()
                            continue
                        logging.info('多次读不到剩余抽奖次数，退出转盘')
                        break
                    self.wait(3)
                    self.read()
                    continue
                break
            unreadable = 0
            draw = [n for n in self.nodes
                    if re.fullmatch(r'(?:立即抽奖|抽一次|抽十次|抽奖)', n.get('text',''))
                    and bounds(n)[1] > 900]
            if len(draw) != 1:
                draw = [n for n in self.nodes
                        if '抽' in n.get('text','')
                        and not any(word in n.get('text','')
                                    for word in ('剩余', '抽奖赢金币', '金币抽奖'))
                        and bounds(n)[1] > 900]
            if draw:
                x, y = tap_point(draw[0])
            else:
                x, y = 540, 1170
            self.check_time()
            self.phone.foreground(PACKAGE)
            logging.info('金币抽奖：点击一次（剩余 %s 次）', remaining)
            call('shell','input','tap',str(x),str(y))
            self.wait(6)
            self.read()
        call('shell','input','tap','40','75')
        self.wait(2)
        self.read()
        return True

    def signin_popup(self):
        """每日签到弹窗：先点“立即签到”，再按用户规则看广告加奖，最后关闭。"""
        joined = '\n'.join(self.texts)
        if '签到领金币' not in joined and not (
                '签到领取' in joined and '立即签到' in joined):
            return False
        call = getattr(self.phone, 'call', None)
        if call is None:
            return False
        sign = [n for n in self.nodes if n.get('text') in ('立即签到', '签到')]
        if len(sign) == 1:
            # 新的签到日：加奖广告可以再领一次。
            self._signin_ad_done = False
            logging.info('签到弹窗：点击“%s”', sign[0].get('text'))
            x, y = tap_point(sign[0])
            call('shell','input','tap',str(x),str(y))
            self.wait(3)
            self.read()
        ad = [n for n in self.nodes
              if re.fullmatch(r'看广告\s*\d+\s*秒领奖励', n.get('text',''))]
        if len(ad) == 1 and not getattr(self, '_signin_ad_done', False):
            self._signin_ad_done = True
            logging.info('签到弹窗：看广告加奖（%s）', ad[0].get('text'))
            x, y = tap_point(ad[0])
            call('shell','input','tap',str(x),str(y))
            self.wait(8)
            self.read()
            if (self.is_music_ad_page(self.active_activity())
                    or self.ad_loading_page()):
                self.complete_flip_ad()
                self.read()
        if '签到领金币' in '\n'.join(self.texts):
            width, height = self.screen_size()
            center = find_popup_close(self.phone.last_image, (width//2, height//2))
            if center is not None:
                self.close(center, finder=find_popup_close)
                self.read()
        return True

    def flip_card_popup(self):
        """翻卡弹窗：连续翻三次（十位/百位/个位），领取后关闭。

        第三步按钮常显示为“浏览广告重翻个位卡”，同样算一次翻卡；
        只要有翻卡按钮就继续，绝不会在三次翻完前关闭弹窗。
        """
        joined = '\n'.join(self.texts)
        if '当前翻出' not in joined and not any(
                FLIP_BUTTON.fullmatch(t) for t in self.texts):
            return False
        call = getattr(self.phone, 'call', None)
        if call is None:
            return False
        flips = 0
        for _ in range(12):
            # 同屏常同时出现“继续翻十位”和“浏览广告重翻个位卡”；
            # 只点免费的“继续翻X位”，广告重翻是可选的加翻，不计入三次。
            buttons = [n for n in self.nodes
                       if FLIP_PRIMARY.fullmatch(n.get('text',''))]
            if buttons and flips < 3:
                self.check_time()
                self.phone.foreground(PACKAGE)
                x, y = tap_point(buttons[0])
                logging.info('翻卡：%s', buttons[0].get('text'))
                call('shell','input','tap',str(x),str(y))
                self.wait(5)
                self.read()
                flips += 1
                continue
            # 翻卡过程中弹广告：看完/关掉留在翻卡页，不能按返回退出活动。
            if (self.is_music_ad_page(self.active_activity())
                    or self.ad_loading_page()):
                if not self.complete_flip_ad():
                    return True
                self.read()
                continue
            break
        # 三次没翻完且仍有“继续翻”按钮：保留弹窗，下一轮继续翻。
        if flips < 3 and any(FLIP_PRIMARY.fullmatch(n.get('text',''))
                             for n in self.nodes):
            logging.info('翻卡尚未完成（%s/3），保留弹窗等待下一轮继续', flips)
            return True
        for text in ('领取','开心收下','收下'):
            nodes = [n for n in self.nodes if n.get('text') == text]
            if len(nodes) == 1:
                x, y = tap_point(nodes[0])
                call('shell','input','tap',str(x),str(y))
                self.wait(2)
                self.read()
                break
        if '当前翻出' in '\n'.join(self.texts) and hasattr(self.phone, 'screenshot'):
            width, height = self.screen_size()
            center = find_popup_close(self.phone.last_image, (width//2, height//2))
            if center is not None:
                self.close(center, finder=find_popup_close)
                self.read()
        return True

    def complete_flip_ad(self):
        """翻卡广告：让广告自然看完再关，但不按返回退出翻卡活动。

        实测广告刚出现就点 X，会让翻卡 H5 会话作废，第三次翻卡永远做不到；
        因此先等广告自行结束（最多约 20 秒），仍未结束才走下载 CTA/X。
        """
        self.continue_ad_browse()
        for _ in range(10):
            if not (self.is_music_ad_page(self.active_activity())
                    or self.ad_loading_page()):
                self.read()
                return True
            self.wait(2)
            self.read()
        cta = self.ad_download_cta()
        if cta is not None:
            logging.info('翻卡广告下载 CTA（模拟器不会真正下载）')
            self.tap_ad_download(cta)
            self.read()
        if getattr(self.phone, 'last_image', None):
            center = find_ad_close(self.phone.last_image)
            if center is not None:
                self.close(center, finder=lambda image, _c: find_ad_close(image))
                self.wait(2)
                self.read()
                return True
        return False

    def resolve_overlay(self):
        """当前屏有宝箱浮层/奖励弹窗时先处理；返回 True 表示应重新进入 prepare_entry。"""
        if self.signin_popup():
            return True
        if self.flip_card_popup():
            return True
        if self.chest_overlay():
            if self.chest_ad_bonus():
                self.read()
            else:
                self.close_chest_overlay()
            return True
        if has_reward_popup(self.texts) or '观看完成' in self.texts:
            return True
        # 金币狂欢节等活动盲盒弹窗：只关叉号，不点“立即领取”。
        if ('现金盲盒' in '\n'.join(self.texts) and '立即领取' in self.texts
                and hasattr(self.phone, 'foreground')):
            width, height = self.screen_size()
            logging.info('关闭活动盲盒弹窗（不领取）')
            self.close((width//2, int(height*0.62)), finder=find_popup_close)
            return True
        return False

    def fallback_bonus_actions(self):
        """没有其他可领取时的兜底：金币抽奖的“领额外奖励”、看视频翻卡的“去翻卡”。

        返回 True/None 表示已处理/无动作；返回节点表示出现了追加浏览奖励，
        调用方应立即去点它。
        """
        if not hasattr(self.phone, 'foreground') or not hasattr(self.phone, 'call'):
            return False
        now = self.clock()
        seen = getattr(self, 'claim_seen', None)
        if seen is None:
            seen = self.claim_seen = {}
        def cooled(key):
            return now >= seen.get(key, 0)
        # 已经进入幸运大转盘：抽一次，有追加奖励就交给主循环。
        if ('幸运大转盘' in '\n'.join(self.texts)
                and '今日剩余抽奖次数' in '\n'.join(self.texts)):
            key = ('转盘连抽', 0)
            if cooled(key):
                # 抽奖 H5 常在一次广告后自动退回金币中心；只要今日次数没清零
                # 就立即再进，抽完才进入长冷却，避免一天里反复等冷却。
                seen[key] = now + (1800 if getattr(self, '_lottery_done', False) else 5)
                logging.info('兜底：幸运大转盘连续抽完今日次数')
                self.lottery_all_draws()
                return True
        # 金币抽奖：先点“领额外奖励”进入转盘。
        for node in [n for n in self.nodes if n.get('text') == '领额外奖励']:
            key = ('领额外奖励', bounds(node)[1] // 120)
            if not cooled(key):
                continue
            seen[key] = now + 300
            logging.info('兜底：点击“领额外奖励”')
            self.phone.foreground(PACKAGE)
            x, y = tap_point(node)
            self.phone.call('shell','input','tap',str(x),str(y))
            self.wait(3)
            self.read()
            if '幸运大转盘' in '\n'.join(self.texts):
                return self.fallback_bonus_actions()
            return True
        # 看视频翻卡：点“去翻卡”后按广告页处理。
        for node in [n for n in self.nodes if n.get('text') in ('去翻卡','去翻牌')]:
            key = ('翻卡', bounds(node)[1] // 120)
            if not cooled(key):
                continue
            seen[key] = now + 300
            logging.info('兜底：点击“%s”', node.get('text'))
            self.phone.foreground(PACKAGE)
            x, y = tap_point(node)
            self.phone.call('shell','input','tap',str(x),str(y))
            self.wait(3)
            self.read()
            if self.flip_card_popup():
                return True
            if self.is_music_ad_page(self.active_activity()) or self.ad_loading_page():
                self.return_to_task()
            else:
                self.claim_any_reward()
            return True
        return False

    def scan_screen_once(self):
        """当前屏按优先级找任务；领取/听歌/抽奖处理完继续找，广告入口返回主循环。"""
        for category in CATEGORY_ORDER:
            if category in self.finished_categories:
                continue
            if self.clock() < getattr(self,'claim_cooldowns',{}).get(category,0):
                continue
            self.category = category
            available = self.category_entries()
            if not available:
                continue
            entry = available[0]
            if category == '听歌得金币':
                bonus = self.listen_task(entry)
                self.finished_categories.add(category)
                self.claim_cooldowns[category] = self.clock() + 300
                if isinstance(bonus, ET.Element):
                    return bonus
                return self.scan_screen_once()
            if category == '抽奖赢金币':
                bonus = self.lottery_task(entry)
                self.finished_categories.add(category)
                self.claim_cooldowns[category] = self.clock() + 1800
                if isinstance(bonus, ET.Element):
                    return bonus
                return self.scan_screen_once()
            if category in ('定时领金币','宝箱领金币'):
                bonus = self.claim_reward(entry, category)
                self.finished_categories.add(category)
                self.claim_cooldowns[category] = self.clock() + 300
                if isinstance(bonus, ET.Element):
                    return bonus
                return self.scan_screen_once()
            logging.info('继续 %s：%s', category, entry.get('text'))
            return entry
        return None

    def claim_any_reward(self):
        """优先领取每日/听歌/待领取，宝箱放最后；有追加奖励时直接返回按钮。

        返回 None 表示没有可领取的；返回 True 表示已领取；返回节点表示
        领取后出现了追加浏览奖励，调用方应立即去点击它。
        """
        if reward_amount(self.texts) is not None:
            return None
        seen = getattr(self,'claim_seen',None)
        if seen is None:
            seen = self.claim_seen = {}
        chest_anchors = [n for n in self.nodes if '制作人' in n.get('text','')]
        def near_chest(node):
            cy = (bounds(node)[1]+bounds(node)[3])/2
            return any(abs(cy-(bounds(a)[1]+bounds(a)[3])/2) < 120
                       for a in chest_anchors)
        candidates = sorted(self.claim_candidates(),
                            key=lambda n: (near_chest(n), bounds(n)[1]))
        for node in candidates:
            # 用与位置无关的上下文做去重键，滚动后同一按钮不会被重复领取。
            cy = (bounds(node)[1] + bounds(node)[3]) / 2
            context = ''
            for other in self.nodes:
                text = other.get('text', '')
                if not text or other is node:
                    continue
                oy = (bounds(other)[1] + bounds(other)[3]) / 2
                if 0 < abs(oy - cy) < 110:
                    context = text
                    break
            key = (node.get('text'), context[:20])
            if self.clock() < seen.get(key, 0):
                continue
            seen[key] = self.clock() + 300
            bonus = self.claim_reward(node, '金币领取')
            if bonus is NO_TAP:
                continue
            return bonus if bonus is not None else True
        return None

    def claim_reward(self, node, category):
        """领取定时/宝箱金币；领取后可能弹奖励框或开宝箱浮层。

        领取按钮在动画帧上颜色会短暂变化，文本和候选筛选已足够明确，
        这里直接按当前坐标点击，不再做会误停的颜色动画校验。
        """
        self.check_time()
        foreground = getattr(self.phone, 'foreground', None)
        if foreground is not None:
            foreground(PACKAGE)
        call = getattr(self.phone, 'call', None)
        if call is None:
            # 离线测试替身没有 adb 通道，跳过实际点击。
            return NO_TAP
        x, y = tap_point(node)
        logging.info('领取 %s：%s', category, node.get('text'))
        call('shell','input','tap',str(x),str(y))
        self.wait(2)
        self.read()
        self._progress = True
        # 领取后立刻轮询追加奖励，避免等下一轮刷新。
        for _ in range(4):
            bonus = self.bonus_entry()
            if bonus is not None:
                logging.info('领取后出现追加奖励：%s', bonus.get('text'))
                return bonus
            if reward_amount(self.texts) is not None or '观看完成' in self.texts:
                break
            self.wait(2)
            self.read()
        amount = reward_amount(self.texts)
        if amount is not None:
            logging.info('本次领取显示 %s 金币', amount)
        if self.chest_overlay():
            self.close_chest_overlay()
        return None

    def refresh_coin_center(self):
        """在“赚金币”页内轻扫触发刷新；绝不点“兑好礼”。"""
        size = Image.open(BytesIO(self.phone.last_image)).size
        width, height = size
        self.phone.call('shell','input','swipe',str(width//2),
                        str(int(height*.35)),str(width//2),str(int(height*.55)),'300')
        self.wait(1)
        self.read()
        self.phone.call('shell','input','swipe',str(width//2),
                        str(int(height*.55)),str(width//2),str(int(height*.35)),'300')
        self.wait(1)
        self.read()

    def scroll_page(self, direction):
        self.check_time()
        self.phone.foreground(PACKAGE)
        # 从首页点“福利”进入后，金币中心可能先显示骨架占位再加载内容；
        # 此时既没有“金币中心”标题也没有栏目文字，先等待内容出现。
        for attempt in range(6):
            if (self.chest_overlay() or reward_amount(self.texts) is not None
                    or '观看完成' in self.texts):
                raise AutomationError('金币中心仍有浮层，停止滚动。')
            if '金币中心' in self.texts or self.coin_center_page():
                break
            if '幸运大转盘' in '\n'.join(self.texts) and getattr(
                    self.phone, 'call', None):
                logging.info('关闭抽奖活动页后继续')
                self.phone.call('shell','input','tap','40','75')
                self.wait(2)
                self.read()
                continue
            if attempt == 5:
                if getattr(self.phone, 'call', None) and self.recover_to_coin_center():
                    self.read()
                    if '金币中心' in self.texts or self.coin_center_page():
                        break
                raise AutomationError('不在无弹窗的金币中心，停止滚动。')
            logging.info('金币中心仍在加载，等待后重试')
            self.wait(2)
            self.read()
        size = Image.open(BytesIO(self.phone.last_image)).size
        width,height = size
        start,end = (0.82,0.42) if direction == 'down' else (0.42,0.82)
        self.phone.call('shell','input','swipe',str(width//2),str(int(height*start)),
                        str(width//2),str(int(height*end)),'550')
        self.wait(1)
        self.read()

    def finish_reward(self):
        amount = reward_amount(self.texts)
        if amount is None:
            return None
        if '金币中心' not in self.texts and not self.on_qq_reward_page():
            return None
        after = self.balance()
        before = self.before_balance
        if before is not None and after is not None and after-before != amount:
            self.reward_candidate = None
            return None
        candidate = (before, after, amount)
        if getattr(self, 'reward_candidate', None) != candidate:
            self.reward_candidate = candidate
            return None
        record = {'time':time.strftime('%Y-%m-%d %H:%M:%S'), 'displayed_reward':amount, 'balance_before':before, 'balance_after':after, 'balance_change':after-before if before is not None and after is not None else None, 'verification':'balance_and_popup' if before is not None and after is not None else 'new_popup_only'}
        self.records.append(record)
        (self.output/f'reward-{len(self.records):02}.png').write_bytes(self.phone.last_image)
        (self.output/'results.json').write_text(json.dumps(self.records,ensure_ascii=False,indent=2),encoding='utf-8')
        logging.info('第 %s 轮完成：页面显示奖励 %s 金币',len(self.records),amount)
        # 同一弹窗停留多帧时不能重复记轮次；下一次必须重新出现完整两帧。
        self.reward_candidate = None
        return amount

    def run(self):
        self.read()
        if self.login_page():
            raise AutomationError('QQ 音乐当前未登录，请先登录账号后再启动。')
        width, height = self.screen_size()
        logging.info('设备画面：%s×%s', width, height)
        # 开跑时可能正停在“点击继续浏览”挽留框：它背后还有可点的浏览 CTA，
        # 必须先完成剩余浏览并走返回流程，不能把背景 CTA 当成起跑入口。
        if self.continue_ad_browse() and not self.at_task_page():
            self.return_to_task()
            self.read()
        resume_ad = self.ad_browse_entry() if ('金币中心' not in self.texts
                                               and not self.coin_center_page()) else None
        if ('金币中心' not in self.texts and not self.coin_center_page()
                and resume_ad is None
                and not self.on_qq_reward_page() and not self.chest_overlay()):
            # 上次运行可能停在广告挽留弹窗或关闭不掉的广告页。
            # “放弃福利”弹窗上没有 X，必须先点它；再按已验证的跳过/X 关广告。
            self.dismiss_giveup_dialog()
            # “点击继续浏览”弹窗先完成剩余浏览；之后由返回流程退出广告页。
            if self.continue_ad_browse() and not self.at_task_page():
                self.return_to_task()
                self.read()
            skip_used = False
            ad_clicked = False
            close_taps = 0
            for _ in range(4):
                if not (self.is_music_ad_page(self.active_activity())
                        or self.ad_loading_page()):
                    break
                logging.info('检测到停在 QQ 音乐广告页面，尝试关闭')
                # 挽留弹窗优先继续看满时长。
                if self.continue_ad_browse():
                    continue
                if not ad_clicked and self.click_ad_card():
                    ad_clicked = True
                    continue
                # 未完看的奖励广告要先点 CTA 看满时长，提前跳过会丢奖励并卡在落地页。
                # 用宽松正则 AD_REWARD_HINT 判断顶部领奖横幅，避免 OCR 漏“已”字误重进。
                browse = self.ad_browse_entry()
                if (browse is not None
                        and not AD_REWARD_HINT.search('\n'.join(self.texts))):
                    node, seconds = browse
                    logging.info('广告未完成，先完成 %s 秒浏览', seconds)
                    self.tap(node)
                    self.wait(seconds + 2)
                    self.read()
                    self.dismiss_giveup_dialog()
                    continue
                point = ((ad_exit_point(self.nodes, height)
                          or self.completed_ad_exit_point())
                         if not skip_used else None)
                if point is not None:
                    logging.info('广告页顶部“跳过/退出”：%s',point)
                    self.phone.call('shell','input','tap',str(point[0]),str(point[1]))
                    skip_used = True
                    close_taps = 0
                    self.wait(2)
                    self.read()
                    self.dismiss_giveup_dialog()
                    continue
                if blank_ad_page(self.phone.last_image):
                    # GDT 广告偶发只渲染上半屏，天空色上还会出现假 X；
                    # 继续点只会原地循环，按返回最稳妥。
                    logging.info('广告页未渲染（下半屏空白），按一次返回')
                    self.phone.call('shell','input','keyevent','4')
                    self.wait(2)
                    self.read()
                    continue
                center = find_ad_close(self.phone.last_image)
                if center is not None and close_taps < 2:
                    close_taps += 1
                    logging.info('广告页关闭叉号：%s',center)
                    self.close(center, finder=lambda image, _center: find_ad_close(image))
                    self.wait(2)
                    self.read()
                    self.dismiss_giveup_dialog()
                    continue
                if close_taps >= 2:
                    # 海尔/GDT 这类 H5 广告的 X 是假候选，点两次无效后按返回；
                    # 返回只会退出广告页，不会触发下载。
                    close_taps = 0
                    logging.info('广告 X 连续 2 次无效，按一次返回')
                else:
                    logging.info('广告页无跳过/叉号，按一次返回')
                self.phone.call('shell','input','keyevent','4')
                self.wait(2)
                self.read()
            if ('金币中心' not in self.texts and not self.coin_center_page()
                    and not self.on_qq_reward_page() and not self.chest_overlay()):
                if not self.recover_to_coin_center():
                    raise AutomationError('请从金币中心或已识别的点击浏览广告页开始。')
        completed = 0
        misses = 0
        silent_rounds = 0
        progress_display = self.balance_display()
        self._fresh_screen = True
        while self.rounds is None or completed < self.rounds:
            completed += 1
            if resume_ad is not None:
                entry = resume_ad[0]
                logging.info('从当前点击浏览广告页继续')
            else:
                entry = self.prepare_entry()
            if entry is None:
                return
            self.reward_candidate = None
            self.before_balance = self.balance()
            before_display = self.balance_display()
            if self.before_balance is None:
                logging.info('余额不在当前画面，仍可进入任务；本轮通过新奖励弹窗确认结果。')
            label = entry.get('text','')
            self.tap(entry)
            if self.dry_run:
                logging.info('试运行结束，未点击。')
                return
            skip_first_read = False
            if resume_ad is not None:
                self.return_from_detail(detail_seconds(resume_ad[1]))
                resume_ad = None
                skip_first_read = True
            elif entry.get('bonus-seconds') is not None or (
                    label.startswith('浏览') and label != '浏览广告'):
                # 时长从按钮“浏览N秒再领…”解析；OCR 把 15 读成“巧”时取 15。
                # 卡片入口“浏览广告”本身不含时长，走广告页加载分支。
                seconds = entry.get('bonus-seconds')
                if seconds is None:
                    match = re.search(r'\d+',label)
                    if not match:
                        raise AutomationError('无法确认浏览时长，停止。')
                    seconds = match.group()
                seconds = int(seconds)
                if not 1 <= seconds <= 120:
                    raise AutomationError('浏览时长超出支持范围。')
                self.return_from_detail(detail_seconds(seconds))
                skip_first_read = True
            else:
                self.read()
            def reset_confirm_end():
                new_end = self.clock()+10
                return min(self.deadline, new_end) if self.deadline is not None else new_end
            end = reset_confirm_end()
            detail_opened = False
            closed_ad = False
            ad_grace_until = None
            home_hop = False
            while self.clock() < end:
                if skip_first_read and (reward_amount(self.texts) is not None
                                        or '观看完成' in self.texts):
                    skip_first_read = False
                else:
                    skip_first_read = False
                    self.read()
                if self.finish_reward() is not None:
                    # 下一轮直接复用刚读出的奖励弹窗，立刻点追加浏览或关叉号。
                    self._fresh_screen = True
                    misses = 0
                    self._category_misses = {}
                    break
                # 部分广告只加余额、不弹奖励框；余额显示（12.28w）增加时
                # 视为本轮已到账，立即进入下一轮，不再空等。
                if (before_display is not None and reward_amount(self.texts) is None
                        and '观看完成' not in self.texts
                        and ('金币中心' in self.texts or self.coin_center_page())):
                    now_display = self.balance_display()
                    if self.balance_increased(before_display, now_display):
                        logging.info('余额显示 %s→%s，本轮已到账（无弹窗）',
                                     before_display, now_display)
                        silent_rounds += 1
                        progress_display = max(progress_display or 0, now_display)
                        misses = 0
                        self._category_misses = {}
                        break
                joined = '\n'.join(self.texts)
                if '放弃福利' in self.texts:
                    self.tap(self.exact('放弃福利'))
                    continue
                # 广告结束后有时会退回首页，继续等只会一直卡在推荐页；
                # 立即恢复金币中心，再继续等奖励或进入下一轮。
                if (not home_hop and '金币中心' not in self.texts
                        and not self.coin_center_page()
                        and not self.chest_overlay()
                        and not self.on_qq_reward_page()
                        and self.is_qq_home()):
                    home_hop = True
                    logging.info('奖励等待中已退回首页，立即恢复金币中心')
                    self.return_to_task()
                    end = reset_confirm_end()
                    continue
                top = self.top_text()
                # 停在 QQ 音乐自己的广告页时同样要处理：包名不变，
                # 只看文案会被“继续做任务得额外奖励”这句挡掉。
                popup_hint = (AD_REWARD_HINT.search(top)
                              and not QQ_REWARD_POPUP.search(joined))
                # 只有文案判定落空时才去查 Activity，避免每轮多一次 dumpsys。
                music_ad = False
                if not popup_hint and '金币中心' not in self.texts \
                        and not self.coin_center_page():
                    music_ad = (self.is_music_ad_page(self.active_activity())
                                or self.ad_loading_page())
                # 先处理“点击跳转浏览N秒”的广告要求，再考虑关闭广告页；
                # 模拟器上的 TMECore 广告页需要先点底部 CTA 才算完成任务。
                browse = self.ad_browse_entry() if not detail_opened else None
                if browse is not None:
                    node, seconds = browse
                    self.tap(node)
                    detail_opened = True
                    self.return_from_detail(detail_seconds(seconds))
                    # 浏览与返回过程耗时远超 10 秒，返回金币中心后重开确认窗口，
                    # 避免循环直接超时漏掉随后 1~2 秒弹出的领奖弹窗。
                    end = reset_confirm_end()
                    continue
                if ('金币中心' not in self.texts and not self.coin_center_page()
                        and not closed_ad and (popup_hint or music_ad)):
                    # 广告刚打开时可能连提示文案都还没渲染，底部“点击浏览N秒”
                    # 更晚出现；立即返回会把广告提前关掉、丢掉奖励，最多等 12 秒。
                    # 已领奖页直接关闭；挽留弹窗交给返回流程，不在这里等。
                    completed = (AD_REWARD_HINT.search(joined) is not None
                                 or reward_amount(self.texts) is not None)
                    if (not completed and not any(button in self.texts
                                                  for button in CONTINUE_BROWSE_BUTTONS)):
                        if ad_grace_until is None:
                            ad_grace_until = self.clock() + 12
                            logging.info('广告页尚未出现浏览按钮，等待加载')
                        if self.clock() < ad_grace_until:
                            self.wait(2)
                            continue
                    self.return_to_task()
                    closed_ad = True
                    end = reset_confirm_end()
                    continue
                # 奖励弹窗还开着时，背景任务列表上的“明日再来”不代表本轮结束；
                # 先等 finish_reward 确认金额，否则会跳过入账并反复点追加奖励。
                reason = None
                if (not has_reward_popup(self.texts)
                        and '观看完成' not in self.texts):
                    reason = self.exhaustion_reason(in_task=True)
                if reason:
                    self.wait(1)
                    self.read()
                    if self.exhaustion_reason(in_task=True):
                        if ('金币中心' not in self.texts
                                and not self.coin_center_page()):
                            raise AutomationError('当前类别已提示耗尽，但尚未返回金币中心；停止等待处理。')
                        self.complete_category(reason)
                        break
                if '暂无广告' in joined:
                    raise AutomationError('暂时无广告不等于类别已完成，停止且不切换任务。')
                # 心跳日志：这段等待最长可达 150 秒，不输出日志会让界面看起来像卡死。
                remaining = end - self.clock()
                logging.info('等待奖励确认：已等待 %s 秒，剩余 %s 秒；当前页面：%s',
                             round(10 - remaining, 1), round(remaining, 1),
                             '金币中心' if '金币中心' in self.texts else joined[:30] or '空白')
                self.wait(1.5)
            else:
                # 广告偶尔不计奖励或静默到账；期间有领取/宝箱奖励到账
                # 说明链路仍在产出，重置未确认计数。
                if getattr(self, '_progress', False):
                    self._progress = False
                    misses = 0
                    self._category_misses = {}
                    logging.info('近期有领取/宝箱奖励到账，重置未确认计数')
                misses += 1
                logging.warning('本轮未确认奖励（连续 %s 次），跳过并继续', misses)
                # 同一类别连续 3 轮没奖励（常见于红包雨入口只返回白屏），
                # 暂停该类别 10 分钟，把时间让给其他任务和空闲刷新。
                category = getattr(self, 'category', None)
                counts = getattr(self, '_category_misses', None)
                if counts is None:
                    counts = self._category_misses = {}
                if category:
                    counts[category] = counts.get(category, 0) + 1
                    if counts[category] >= 3:
                        counts[category] = 0
                        self.claim_cooldowns[category] = self.clock() + 600
                        logging.warning('“%s”连续 3 轮无奖励，暂停该类别 10 分钟',
                                        category)
                now_display = self.balance_display()
                if now_display is not None:
                    if self.balance_increased(progress_display, now_display):
                        logging.info('余额显示增加到 %s，重置未确认计数', now_display)
                        misses = 0
                        self._category_misses = {}
                        progress_display = now_display
                    elif progress_display is None:
                        progress_display = now_display
                if misses >= 15:
                    raise AutomationError('连续 15 轮未确认奖励，已停止。')
                if ('金币中心' not in self.texts and not self.coin_center_page()
                        and not self.on_qq_reward_page()):
                    self.return_to_task()
                continue
        logging.info('完成 %s 轮（另有 %s 轮无弹窗、按余额显示确认）；奖励明细保存在 %s',
                     len(self.records), silent_rounds, self.output)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--rounds',type=int,default=0,
                   help='最多奖励次数；0 表示不限制')
    p.add_argument('--minutes',type=int,default=0,
                   help='最长运行分钟；0 表示不限制（最大 180）')
    p.add_argument('--serial')
    p.add_argument('--adb',default=str(BASE/'tools/platform-tools/adb.exe'))
    p.add_argument('--dry-run',action='store_true')
    args=p.parse_args()
    if not 0 <= args.rounds <= 20 or not 0 <= args.minutes <= 180:
        p.error('rounds 为 0–20，minutes 为 0–180（0 表示不限制）。')
    output=BASE/'artifacts'/time.strftime('run-%Y%m%d-%H%M%S')
    output.mkdir(parents=True,exist_ok=True)
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s',handlers=[
        logging.StreamHandler(),logging.FileHandler(output/'run.log',encoding='utf-8')])
    phone=Phone(args.adb,args.serial,'ocr')
    # 后台线程预热 RapidOCR DirectML，与 adb connect + 首帧截屏并行，缩短启动耗时。
    import threading
    from qqmusic_adb import _rapid_ocr
    threading.Thread(target=_rapid_ocr, daemon=True).start()
    try:
        phone.connect()
        runner=Runner(phone,args.rounds,args.minutes,output,args.dry_run)
        relaunches=0
        while True:
            try:
                runner.run()
                return 0
            except AutomationError as exc:
                # 应用崩溃或连续多轮未计奖励时，等待/重开应用后续跑。
                message = str(exc)
                if ('达到总运行时限' in message or relaunches >= 20
                        or 'not found' in message or 'device offline' in message):
                    raise
                relaunches += 1
                logging.warning('运行中断（%s），第 %s 次恢复后继续', message, relaunches)
                if '不在前台' in message:
                    phone.call('shell','am','start','-n',
                               PACKAGE+'/com.tencent.qqmusic.activity.AppStarterActivity')
                    time.sleep(4)
                else:
                    time.sleep(3)
    except KeyboardInterrupt:
        logging.info('已停止。')
        return 130
    except (AutomationError,OSError,ValueError) as exc:
        logging.error('%s',exc)
        try:
            (output/'stopped.png').write_bytes(phone.screenshot())
        except Exception:
            pass
        return 1

if __name__=='__main__':
    sys.exit(main())
