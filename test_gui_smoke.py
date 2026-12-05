import time
from pathlib import Path
from PIL import ImageGrab
from gui import App
from control import Stopped
app=App()
checks=[]
started=[]
def simulated(rounds,minutes):
    started.append((rounds,minutes))
    try:
        while True:
            app.control.checkpoint()
            time.sleep(.03)
    except Stopped:app.events.put(('finish',('stopped','已结束，手机保持在当前页面')))
app.execute=simulated
def check_defaults():
    checks.append(app.round_box.instate(['disabled']) and app.minute_box.instate(['disabled']))
    app.limit_rounds.set(True);app.toggle_limits()
    checks.append(not app.round_box.instate(['disabled']) and app.minute_box.instate(['disabled']))
    app.limit_rounds.set(False);app.toggle_limits()
app.after(100,check_defaults)
app.after(200,app.start)
app.after(450,app.pause)
def check_pause():
    checks.append(app.state=='paused')
    app.pause()
app.after(850,check_pause)
def check_resume():
    checks.append(app.state=='running')
    app.stop()
app.after(1100,check_resume)
def finish():
    checks.append(app.state=='stopped')
    checks.append(started==[(None,None)])
    app.step.configure(text='浏览详情 · 剩余 12 秒')
    app.hint.configure(text='界面预览 · 暂停、继续和结束已通过模拟验证。')
    app.update()
    rect=(app.winfo_rootx(),app.winfo_rooty(),app.winfo_rootx()+app.winfo_width(),app.winfo_rooty()+app.winfo_height())
    ImageGrab.grab(bbox=rect).save('artifacts/gui-preview.png')
    app.destroy()
app.after(1700,finish)
app.mainloop()
assert checks==[True]*6,checks
print('GUI start/pause/resume/stop checks passed')
