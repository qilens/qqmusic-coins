"""QQ 音乐页面任务自动化；仅依赖 Python 标准库和 Android platform-tools。"""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET


class AutomationError(Exception):
    pass


PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


class Phone:
    def __init__(self, adb: str, serial: str | None, backend: str = "auto"):
        self.adb = adb
        self.serial = serial
        self.backend = backend

    def call(self, *args: str, timeout: int = 30) -> bytes:
        control = getattr(self, "control", None)
        if control:
            control.checkpoint()
        command = [self.adb]
        if self.serial:
            command += ['-s', self.serial]
        try:
            result = subprocess.run(command + list(args), capture_output=True, timeout=timeout, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AutomationError(f'ADB 执行失败：{exc}') from exc
        if result.returncode:
            raise AutomationError(result.stderr.decode('utf-8', errors='replace').strip())
        return result.stdout

    def screenshot(self, attempts: int = 3) -> bytes:
        """抓取并校验 PNG 截图。

        模拟器偶发 screencap 返回空文件（SurfaceFlinger/广告页异常后），
        此时 OCR 只会报底层“无法找到该文件”。这里重试几次，仍失败就
        用明确的提示停止，不把空文件交给 PowerShell。
        """
        for attempt in range(1, attempts + 1):
            try:
                data = self.call('exec-out', 'screencap', '-p')
            except AutomationError:
                data = b''
            if data.startswith(PNG_SIGNATURE) and len(data) > 1024:
                return data
            if attempt < attempts:
                logging.warning('截图失败或为空，重试（%s/%s）', attempt, attempts)
                time.sleep(1)
        raise AutomationError(
            '截图失败：screencap 连续返回空文件；请重启模拟器（或重新连接设备）后重试。')

    def connect(self):
        lines = self.call('devices').decode().splitlines()[1:]
        devices = dict(line.split()[:2] for line in lines if len(line.split()) >= 2)
        if self.serial:
            if devices.get(self.serial) != 'device':
                raise AutomationError('指定设备未就绪，请检查 USB 调试授权。')
        else:
            ready = [key for key, value in devices.items() if value == 'device']
            if len(ready) == 1:
                self.serial = ready[0]
                return
            # 手机和模拟器同时在线时优先模拟器，避免自动连接直接报“设备不唯一”。
            emulators = [serial for serial in ready
                         if serial.startswith('emulator-')
                         or re.fullmatch(r'(?:127\.0\.0\.1|localhost):\d+', serial)]
            if len(emulators) == 1:
                self.serial = emulators[0]
                logging.info('检测到多台设备，自动选择模拟器：%s', self.serial)
                return
            raise AutomationError(f'需要唯一已授权设备，当前有 {len(ready)} 台；可用 --serial 指定。')

    def _ocr_rows(self, path):
        try:
            result = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                '-File', str(Path(__file__).with_name('ocr.ps1')), '-ImagePath', str(path)],
                capture_output=True, timeout=30, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AutomationError(f'Windows 文字识别执行失败：{exc}') from exc
        if result.returncode:
            # PowerShell 的 stderr 带整段堆栈，只保留最后一行原因。
            lines = [line.strip() for line in
                     result.stderr.decode('utf-8', errors='replace').splitlines()
                     if line.strip()]
            detail = lines[-1] if lines else f'PowerShell 退出码 {result.returncode}'
            raise AutomationError('Windows 文字识别失败：' + detail[:200])
        output = result.stdout.decode('utf-8-sig').strip()
        try:
            return json.loads(output) if output else []
        except json.JSONDecodeError as exc:
            raise AutomationError('Windows 文字识别结果无法解析。') from exc

    def ocr_rows(self, image_bytes):
        """对任意图片运行 Windows OCR，返回行文字与坐标。"""
        import tempfile
        with tempfile.TemporaryDirectory(prefix='qqmusic_ocr_') as directory:
            path = Path(directory) / 'image.png'
            path.write_bytes(image_bytes)
            return self._ocr_rows(path)

    def ocr_hierarchy(self):
        self.last_image = self.screenshot()
        rows = self.ocr_rows(self.last_image)
        root = ET.Element('hierarchy', backend='ocr')
        for row in rows:
            x1, y1, x2, y2 = row['bounds']
            ET.SubElement(root, 'node', text=re.sub(r'\s+', '', row['text']), enabled='true',
                          bounds=f'[{x1},{y1}][{x2},{y2}]')
        return ET.tostring(root, encoding='utf-8'), root

    def hierarchy(self):
        if self.backend == 'ocr':
            return self.ocr_hierarchy()
        try:
            return self.ui_hierarchy()
        except AutomationError:
            if self.backend != 'auto':
                raise
            logging.warning('控件读取失败，改用截图文字识别；资源 ID 定位不可用。')
            self.backend = 'ocr'
            return self.ocr_hierarchy()

    def ui_hierarchy(self):
        self.call('shell', 'rm', '-f', '/sdcard/qqmusic_adb_window.xml')
        self.call('shell', 'uiautomator', 'dump', '/sdcard/qqmusic_adb_window.xml')
        raw = self.call('exec-out', 'cat', '/sdcard/qqmusic_adb_window.xml')
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            raise AutomationError('无法解析页面；请解锁手机并保持屏幕亮起。') from exc
        return raw, root

    def foreground(self, package):
        output = self.call('shell', 'dumpsys', 'window').decode(errors='replace')
        focused = '\n'.join(line for line in output.splitlines() if 'mCurrentFocus=' in line)
        if re.search(r'\b' + re.escape(package) + r'/', focused):
            return
        # LDPlayer 的悬浮窗 com.android.flysilkworm 会抢走输入焦点，
        # 但 QQ 音乐仍是前台 Activity；关掉悬浮窗后继续，不算应用切走。
        if 'com.android.flysilkworm' in focused:
            focused_app = '\n'.join(line for line in output.splitlines()
                                    if 'mFocusedApp=' in line)
            if re.search(r'\b' + re.escape(package) + r'/', focused_app):
                logging.info('关闭 LDPlayer 悬浮窗 com.android.flysilkworm')
                self.call('shell', 'am', 'force-stop', 'com.android.flysilkworm')
                time.sleep(1)
                return
        raise AutomationError('QQ 音乐不在前台，已停止点击；请返回任务页面。')

    def snapshot(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'screen.png').write_bytes(self.screenshot())
        raw, root = self.hierarchy()
        if self.backend == 'ocr':
            (directory / 'screen.png').write_bytes(self.last_image)
        (directory / 'screen.xml').write_bytes(raw)
        rows = [{k: node.get(k, '') for k in
                 ('text', 'content-desc', 'resource-id', 'bounds', 'clickable', 'enabled')}
                for node in root.iter('node') if node.get('text') or node.get('content-desc')]
        (directory / 'nodes.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
        logging.info('页面信息已保存到 %s', directory.resolve())


def find_nodes(root, selector):
    return [node for node in root.iter('node')
            if node.get('enabled') != 'false'
            and all(node.get(key, '') == value for key, value in selector.items())]


def validate(config):
    if not isinstance(config, dict):
        raise AutomationError('配置必须是 JSON 对象。')
    package = config.get('package', 'com.tencent.qqmusic')
    if not isinstance(package, str) or not re.fullmatch(r'[A-Za-z0-9_.]+', package):
        raise AutomationError('package 格式不正确。')
    duration = config.get('max_minutes', 10)
    if not isinstance(duration, (int, float)) or not 0 < duration <= 120:
        raise AutomationError('max_minutes 必须大于 0 且不超过 120。')
    tasks = config.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        raise AutomationError('tasks 必须是非空列表。')
    for task in tasks:
        if not isinstance(task, dict):
            raise AutomationError('每个任务必须是对象。')
        repeats = task.get('repeat', 1)
        if type(repeats) is not int or not 1 <= repeats <= 20:
            raise AutomationError('repeat 必须为 1 至 20 的整数。')
        steps = task.get('steps')
        if not isinstance(steps, list) or not steps:
            raise AutomationError('任务 steps 不能为空。')
        for step in steps:
            if not isinstance(step, dict):
                raise AutomationError('步骤必须为对象。')
            action = step.get('action')
            if action not in ('tap', 'wait', 'assert'):
                raise AutomationError(f'不支持的 action：{action}')
            if action == 'wait':
                seconds = step.get('seconds', 1)
                if not isinstance(seconds, (int, float)) or not 0 <= seconds <= 600:
                    raise AutomationError('seconds 必须在 0 至 600 之间。')
            else:
                selector = step.get('selector')
                if not isinstance(selector, dict) or not selector:
                    raise AutomationError('tap/assert 需要非空 selector。')
                if any(k not in ('text', 'content-desc', 'resource-id') or not isinstance(v, str) or not v
                       for k, v in selector.items()):
                    raise AutomationError('selector 仅支持非空 text、content-desc、resource-id。')
                timeout = step.get('timeout', 8)
                if not isinstance(timeout, (int, float)) or not 0 < timeout <= 60:
                    raise AutomationError('timeout 必须大于 0 且不超过 60。')


def run_tasks(phone, config, dry_run):
    package = config.get('package', 'com.tencent.qqmusic')
    deadline = time.monotonic() + config.get('max_minutes', 10) * 60
    for task in config['tasks']:
        if not task.get('enabled', True):
            continue
        for iteration in range(task.get('repeat', 1)):
            logging.info('任务 %s，第 %s 次', task.get('name', '未命名'), iteration + 1)
            for step in task['steps']:
                if time.monotonic() >= deadline:
                    raise AutomationError('达到总运行时限，已停止。')
                action = step['action']
                if action == 'wait':
                    if not dry_run:
                        seconds = step.get('seconds', 1)
                        if time.monotonic() + seconds >= deadline:
                            raise AutomationError('等待将超过运行时限，已停止。')
                        time.sleep(seconds)
                    continue
                end = min(deadline, time.monotonic() + step.get('timeout', 8))
                nodes = []
                while time.monotonic() < end:
                    phone.foreground(package)
                    _, root = phone.hierarchy()
                    nodes = find_nodes(root, step['selector'])
                    if nodes:
                        break
                    time.sleep(0.5)
                if time.monotonic() >= deadline:
                    raise AutomationError('达到总运行时限，已停止。')
                if not nodes:
                    raise AutomationError(f'未找到控件：{step["selector"]}')
                if action == 'assert':
                    logging.info('页面检查通过：%s', step['selector'])
                    continue
                if len(nodes) != 1:
                    raise AutomationError(f'匹配到 {len(nodes)} 个按钮，请增加 resource-id 条件。')
                bounds = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', nodes[0].get('bounds', ''))
                if not bounds:
                    raise AutomationError('控件坐标无效。')
                x1, y1, x2, y2 = map(int, bounds.groups())
                if x2 <= x1 or y2 <= y1:
                    raise AutomationError('控件不可见。')
                logging.info('%s：%s', '试运行定位（不点击）' if dry_run else '点击', step['selector'])
                if dry_run:
                    logging.info('试运行在首次点击前结束，后续页面需实际跳转后检查。')
                    return
                phone.foreground(package)
                phone.call('shell', 'input', 'tap', str((x1 + x2) // 2), str((y1 + y2) // 2))
                time.sleep(1)
    logging.info('已执行配置步骤；金币是否到账请以应用显示为准。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['inspect', 'run', 'check'])
    bundled_adb = Path(__file__).resolve().parent / 'tools' / 'platform-tools' / 'adb.exe'
    parser.add_argument('--adb', default=os.environ.get('ADB') or (str(bundled_adb) if bundled_adb.is_file() else 'adb'))
    parser.add_argument('--serial')
    parser.add_argument('--backend', choices=['auto', 'ui', 'ocr'], default='auto')
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('tasks.json'))
    parser.add_argument('--output', type=Path, default=Path('artifacts'))
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(message)s')
    phone = None
    try:
        if args.command != 'inspect':
            config = json.loads(args.config.read_text(encoding='utf-8-sig'))
            validate(config)
            if args.command == 'check':
                logging.info('配置格式检查通过；按钮文字仍需在手机页面核对。')
                return 0
        adb = shutil.which(args.adb)
        if not adb:
            raise AutomationError('找不到 adb，请安装 Android platform-tools，并用 --adb 指定 adb.exe。')
        phone = Phone(adb, args.serial, args.backend)
        phone.connect()
        if args.command == 'inspect':
            phone.snapshot(args.output)
        else:
            run_tasks(phone, config, args.dry_run)
        return 0
    except KeyboardInterrupt:
        logging.info('用户已停止。')
        return 130
    except (AutomationError, OSError, ValueError) as exc:
        logging.error('%s', exc)
        if phone and args.command == 'run':
            try:
                phone.snapshot(args.output / time.strftime('error-%Y%m%d-%H%M%S'))
            except Exception as capture_error:
                logging.warning('失败现场保存未成功：%s', capture_error)
        return 1


if __name__ == '__main__':
    sys.exit(main())
