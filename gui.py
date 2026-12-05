"""QQ 音乐金币任务桌面控制台。"""
import logging
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
from browse_coins import Runner, BASE
from qqmusic_adb import Phone
from control import RunControl, Stopped

C={'bg':'#F1F3FC','paper':'#FFFFFF','ink':'#253457','muted':'#70809B','orange':'#FFAD22','teal':'#16867E'}
BODY='Microsoft YaHei UI'

class QueueLog(logging.Handler):
    def __init__(self, events):
        super().__init__(); self.events=events
    def emit(self, record):
        self.events.put(('log',record.getMessage()))

class App(tk.Tk):
    def __init__(self):
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
        super().__init__()
        self.title('金币任务台 · QQ 音乐')
        self.geometry('1080x740'); self.minsize(900,640)
        self.configure(bg=C['bg'])
        self.events=queue.Queue(); self.worker=None; self.control=None; self.closing=False
        self.output=None; self.state='idle'; self.started=0
        self.protocol('WM_DELETE_WINDOW',self.close_window)
        self.build()
        self.after(100,self.poll)

    def label(self,parent,text,size=11,color='ink',**kwargs):
        return tk.Label(parent,text=text,font=(BODY,size),fg=C[color],bg=parent['bg'],**kwargs)

    def build(self):
        style=ttk.Style(self); style.theme_use('clam')
        style.configure('TSpinbox',font=(BODY,12),padding=7,fieldbackground=C['paper'])
        shell=tk.Frame(self,bg=C['bg']); shell.pack(fill='both',expand=True,padx=30,pady=25)
        head=tk.Frame(shell,bg=C['bg']);head.pack(fill='x',pady=(0,23))
        tk.Label(head,text='COIN / DESK',font=('Bahnschrift',23,'bold'),fg=C['ink'],bg=C['bg']).pack(side='left')
        self.label(head,'QQ 音乐 · 金币任务台',12).pack(side='left',padx=20)
        self.badge=self.label(head,'●  待开始',11,'muted');self.badge.pack(side='right')
        body=tk.Frame(shell,bg=C['bg']);body.pack(fill='both',expand=True)
        sidebar=tk.Frame(body,bg=C['ink'],width=224);sidebar.pack(side='left',fill='y',padx=(0,22));sidebar.pack_propagate(False)
        tk.Label(sidebar,text='执行顺序',font=(BODY,15,'bold'),fg='white',bg=C['ink']).pack(anchor='w',padx=22,pady=(25,22))
        for title,sub in [('看视频领金币','优先执行，做完再换类'),('追加浏览奖励','出现“浏览15秒再领”就继续'),('其他领取任务','当前类别耗尽后再查找')]:
            tk.Label(sidebar,text='●  '+title,font=(BODY,12,'bold'),fg=C['orange'],bg=C['ink']).pack(anchor='w',padx=20,pady=(10,5))
            tk.Label(sidebar,text=sub,font=(BODY,9),fg='#D5DCEE',bg=C['ink'],wraplength=180,justify='left').pack(anchor='w',padx=22,pady=(0,15))
        tk.Label(sidebar,text='只做浏览与领奖\n跳过下载、安装和付费',font=(BODY,10),fg='#D5DCEE',bg=C['ink'],justify='left').pack(side='bottom',anchor='w',padx=22,pady=25)
        right=tk.Frame(body,bg=C['bg']);right.pack(side='left',fill='both',expand=True)
        card=tk.Frame(right,bg=C['paper'],padx=24,pady=20);card.pack(fill='x')
        top=tk.Frame(card,bg=C['paper']);top.pack(fill='x')
        self.label(top,'当前步骤',10,'muted').pack(side='left')
        self.count=self.label(top,'已确认 0 次奖励',10,'teal');self.count.pack(side='right')
        self.step=self.label(card,'连接设备，准备开始',21,anchor='w',justify='left',wraplength=620);self.step.pack(fill='x',pady=(14,10))
        self.hint=self.label(card,'请解锁设备（真机或模拟器）并打开金币中心，运行时保持亮屏。',10,'muted',anchor='w',justify='left',wraplength=620);self.hint.pack(fill='x')
        settings=tk.Frame(right,bg=C['bg']);settings.pack(fill='x',pady=20)
        check_style={'bg':C['bg'],'fg':C['ink'],'activebackground':C['bg'],
                     'activeforeground':C['ink'],'selectcolor':C['paper'],
                     'font':(BODY,10),'bd':0,'highlightthickness':0,'cursor':'hand2'}
        self.limit_rounds=tk.BooleanVar(value=False)
        self.round_check=tk.Checkbutton(settings,text='限制奖励次数',
                                        variable=self.limit_rounds,
                                        command=self.toggle_limits,**check_style)
        self.round_check.pack(side='left')
        self.rounds=tk.StringVar(value='10')
        self.round_box=ttk.Spinbox(settings,from_=1,to=20,width=4,textvariable=self.rounds,
                                   state='disabled');self.round_box.pack(side='left',padx=(10,24))
        self.limit_minutes=tk.BooleanVar(value=False)
        self.minute_check=tk.Checkbutton(settings,text='限制运行时间（分钟）',
                                         variable=self.limit_minutes,
                                         command=self.toggle_limits,**check_style)
        self.minute_check.pack(side='left')
        self.minutes=tk.StringVar(value='30')
        self.minute_box=ttk.Spinbox(settings,from_=1,to=120,width=4,textvariable=self.minutes,
                                    state='disabled');self.minute_box.pack(side='left',padx=10)
        self.label(settings,'未勾选时不限制',9,'muted').pack(side='left',padx=(16,0))
        actions=tk.Frame(right,bg=C['bg']);actions.pack(fill='x',pady=(0,20))
        def button(text,command,bg,fg):
            b=tk.Button(actions,text=text,command=command,font=(BODY,12,'bold'),bg=bg,fg=fg,activebackground=bg,relief='flat',bd=0,padx=24,pady=12,cursor='hand2',takefocus=True,highlightthickness=2,highlightcolor=C['teal'])
            b.pack(side='left',padx=(0,12));return b
        self.start_button=button('开始',self.start,C['orange'],C['ink'])
        self.pause_button=button('暂停',self.pause,C['paper'],C['ink'])
        self.stop_button=button('结束',self.stop,C['paper'],C['ink'])
        self.pause_button.configure(state='disabled');self.stop_button.configure(state='disabled')
        loghead=tk.Frame(right,bg=C['bg']);loghead.pack(fill='x',pady=(0,8))
        self.label(loghead,'执行记录',11).pack(side='left')
        tk.Button(loghead,text='打开记录文件夹 ↗',command=self.open_output,bg=C['bg'],fg=C['teal'],relief='flat',font=(BODY,10),cursor='hand2').pack(side='right')
        frame=tk.Frame(right,bg=C['paper']);frame.pack(fill='both',expand=True)
        self.log=tk.Text(frame,font=('Consolas',10),bg=C['paper'],fg=C['ink'],relief='flat',padx=14,pady=12,wrap='word',state='disabled')
        scroll=ttk.Scrollbar(frame,command=self.log.yview);scroll.pack(side='right',fill='y');self.log.configure(yscrollcommand=scroll.set);self.log.pack(fill='both',expand=True)
        self.label(right,'暂停会保留进度；结束会停止后续操作。已发出的单次设备命令需先完成。',9,'muted',anchor='w').pack(fill='x',pady=(12,0))
        right.bind('<Configure>',lambda event:(self.step.configure(wraplength=max(250,event.width-48)),self.hint.configure(wraplength=max(250,event.width-48))))
        self.append('准备就绪。开始前请确认真机已允许 USB 调试，或模拟器已开启 ADB。')

    def append(self,text):
        self.log.configure(state='normal');self.log.insert('end',time.strftime('%H:%M:%S')+'  '+text+'\n');self.log.see('end');self.log.configure(state='disabled')

    def set_state(self,state):
        self.state=state
        names={'idle':'待开始','running':'运行中','pausing':'正在暂停','paused':'已暂停','stopping':'正在结束','done':'已完成','stopped':'已结束','error':'需要处理'}
        self.badge.configure(text='●  '+names[state],fg=C['teal'] if state=='running' else C['muted'])
        active=state in ('running','pausing','paused','stopping')
        self.start_button.configure(state='disabled' if active else 'normal')
        self.toggle_limits()
        self.pause_button.configure(text='继续' if state=='paused' else '暂停',state='normal' if state in ('running','paused') else 'disabled')
        self.stop_button.configure(state='normal' if state in ('running','pausing','paused') else 'disabled')

    def toggle_limits(self):
        active=self.state in ('running','pausing','paused','stopping')
        for check in (self.round_check,self.minute_check):
            check.configure(state='disabled' if active else 'normal')
        self.round_box.configure(state='normal' if self.limit_rounds.get() and not active else 'disabled')
        self.minute_box.configure(state='normal' if self.limit_minutes.get() and not active else 'disabled')

    def start(self):
        if self.worker and self.worker.is_alive():return
        try:
            rounds=int(self.rounds.get()) if self.limit_rounds.get() else None
            minutes=int(self.minutes.get()) if self.limit_minutes.get() else None
        except ValueError:
            messagebox.showerror('检查运行设置','请填写有效的数字。');return
        if rounds is not None and not 1<=rounds<=20:
            messagebox.showerror('检查运行设置','奖励次数应为 1–20。');return
        if minutes is not None and not 1<=minutes<=120:
            messagebox.showerror('检查运行设置','运行时间应为 1–120 分钟。');return
        self.control=RunControl(lambda state:self.events.put(('state',state)))
        self.output=BASE/'artifacts'/time.strftime('gui-%Y%m%d-%H%M%S');self.output.mkdir(parents=True,exist_ok=True)
        self.set_state('running');self.count.configure(text='已确认 0 次奖励');self.step.configure(text='检查设备连接')
        self.hint.configure(text='运行中请保持设备亮屏，避免手动切换页面。')
        self.worker=threading.Thread(target=self.execute,args=(rounds,minutes),daemon=True);self.worker.start()

    def execute(self,rounds,minutes):
        handler=QueueLog(self.events);file=logging.FileHandler(self.output/'run.log',encoding='utf-8');file.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        root=logging.getLogger();root.setLevel(logging.INFO);root.addHandler(handler);root.addHandler(file)
        try:
            import importlib
            import browse_coins
            current_runner = importlib.reload(browse_coins).Runner
            logging.info('已加载最新执行脚本：分段返回，第 5 次失败后补发，避免误关领奖弹窗')
            logging.info('运行限制：%s，%s',
                         '奖励不限' if rounds is None else f'最多 {rounds} 次奖励',
                         '时间不限' if minutes is None else f'最长 {minutes} 分钟')
            phone=Phone(str(BASE/'tools/platform-tools/adb.exe'),None,'ocr');phone.control=self.control
            phone.connect();logging.info('设备已连接：%s，读取金币中心',phone.serial)
            runner=current_runner(phone,rounds,minutes,self.output,control=self.control)
            runner.run();self.events.put(('finish',('done','本次运行已完成')))
        except Stopped:
            self.events.put(('finish',('stopped','已结束，设备保持在当前页面')))
        except Exception as exc:
            logging.error('%s',exc);self.events.put(('finish',('error',str(exc))))
        finally:
            root.removeHandler(handler);root.removeHandler(file);file.close()

    def pause(self):
        if self.state=='running':
            self.control.pause();self.set_state('pausing');self.hint.configure(text='等待当前命令结束后暂停，不再发送新的手机操作。')
        elif self.state=='paused':
            self.control.resume();self.set_state('running');self.hint.configure(text='已继续执行。')

    def stop(self):
        if self.control:
            self.control.stop();self.set_state('stopping');self.hint.configure(text='正在结束；当前命令返回后停止，不会自动返回或继续点击。')

    def open_output(self):
        path=self.output or BASE/'artifacts';path.mkdir(exist_ok=True);os.startfile(str(path))

    def close_window(self):
        if self.worker and self.worker.is_alive():
            self.closing=True;self.stop()
        else:self.destroy()

    def poll(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='log':
                    self.append(value);self.step.configure(text=value)
                    if '轮完成：' in value:
                        import re
                        match=re.search(r'第 (\d+) 轮',value)
                        if match:self.count.configure(text='已确认 '+match.group(1)+' 次奖励')
                elif kind=='state' and self.state!='stopping':self.set_state(value)
                elif kind=='finish':
                    self.set_state(value[0]);self.step.configure(text=value[1]);self.append(value[1]);self.hint.configure(text='可查看执行记录，确认设备页面后再次开始。')
        except queue.Empty:pass
        if self.closing and (not self.worker or not self.worker.is_alive()):self.destroy();return
        self.after(100,self.poll)

if __name__=='__main__':
    App().mainloop()
