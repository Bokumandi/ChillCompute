"""Read-only Windows dashboard for ChillCompute."""
import csv
import ctypes
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk

import coordinate as cc
import watch

HERE = Path(__file__).resolve().parent
LOGS = Path(os.environ['CHILLCOMPUTE_LOGS']) if os.environ.get('CHILLCOMPUTE_LOGS') else None
BG, PANEL, GRID, TXT, MUTED = '#0b1321','#141f31','#28384d','#f1f6ff','#a2b5cc'
CYAN, MINT, PURPLE, AMBER = '#58d6ff','#54e5be','#baa1ff','#ffbf70'
COLORS = (CYAN, PURPLE, MINT)


def history(folder, now):
    points = {}
    try:
        path = cc.latest(folder)
        if not path:
            return points
        with path.open('rb') as f:
            header = f.readline().decode('utf-8-sig')
            sep = ';' if header.count(';') > header.count(',') else ','
            names = next(csv.reader([header], delimiter=sep))
            groups = watch.schema(names)
            offset = f.tell()
            end = f.seek(0,2)
            f.seek(max(offset,end-3_000_000))
            if f.tell() > offset:
                f.readline()
            for line in f.read(3_000_000).splitlines(keepends=True)[-600:]:
                if not line.endswith(b'\n'):
                    continue
                try:
                    row = next(csv.reader([line.decode('utf8')], delimiter=sep, strict=True))
                    if len(row) == len(names):
                        t,c,g,d,w,_,_ = watch.sample(row, groups)
                        if now-900 <= t <= now+2:
                            points[t] = c,g or None,d,w
                except (ValueError, IndexError, csv.Error, OverflowError):
                    continue
    except (OSError, ValueError, csv.Error, StopIteration):
        pass
    return points


def reading(now):
    try:
        data = json.loads((cc.ROOT/'status.json').read_text(encoding='ascii'))
        if -2 <= now-data['written'] <= 9:
            if -2 <= now-data.get('sample',0) <= 9:
                return data, cc.decision()
            return {}, 'HOLD manual pause' if (cc.ROOT/'pause').exists() else data['state'] if data['state'].startswith('HOLD') else 'HOLD stale'
    except (ValueError,OSError,KeyError,TypeError):
        pass
    return {}, 'HOLD stale'


def label(state, data, now):
    if state == 'GO':
        return ('CPU autorisé' if data.get('adapter') == 'D3' else 'Feu vert'), MINT
    reason = state.removeprefix('HOLD ')
    if reason == 'manual pause':
        return 'Pause manuelle', AMBER
    if 'alarm requires review' in reason:
        return 'Alarme à vérifier', '#ff8594'
    left = max(0,int(data.get('until',0)-now+0.99))
    if left:
        return f'Pause   {left//60:02}:{left%60:02}', AMBER
    return {'confirmation':'Confirmation', 'GPU wake confirmation':'Réveil GPU',
            'GPU unavailable':'GPU indisponible', 'stale':'Signal perdu',
            'no fresh data':'Attente HWiNFO','waiting for HWiNFO':'Attente HWiNFO',
            'cooling':'Refroidissement','starting':'Démarrage'}.get(reason,'En attente'), AMBER


def clock(t, fmt='%H:%M:%S'):
    return time.strftime(fmt,time.localtime(t))


def degree(v):
    return '—' if v is None else f'{v:.1f}°'.replace('.',',')


class Dashboard:
    def __init__(self, win):
        self.win = win
        self.span = 300
        self.hover = None
        self.shown = [True]*3
        self.scale = max(1,win.winfo_fpixels('1i')/96)
        self.logo = tk.PhotoImage(file=str(HERE/'chill.png')).subsample(max(1,round(3/self.scale)))
        win.iconbitmap(str(HERE/'chill.ico'))
        win.title('ChillCompute')
        win.configure(bg=BG)
        win.resizable(False,False)
        self.c = tk.Canvas(win,width=round(540*self.scale),height=round(426*self.scale),
                           bg=BG,highlightthickness=0)
        self.c.pack()
        self.c.bind('<Motion>',self.move)
        self.c.bind('<Leave>',self.leave)
        self.c.bind('<Button-1>',self.click)
        win.bind('<Map>',self.mapped)
        self.points = history(LOGS,time.time()) if LOGS else {}
        self.tick()

    def mapped(self, event):
        if event.widget is self.win:
            self.win.after_idle(self.repaint)

    def repaint(self):
        if not self.win.winfo_viewable():
            return
        x,y = self.win.winfo_rootx(), self.win.winfo_rooty()
        if (x < 0 or y < 0 or x+self.win.winfo_width() > self.win.winfo_screenwidth()
                or y+self.win.winfo_height() > self.win.winfo_screenheight()):
            self.center()
        self.draw()

    def center(self):
        w = self.win
        x = max(0,(w.winfo_screenwidth()-self.c.winfo_reqwidth())//2)
        y = max(0,(w.winfo_screenheight()-self.c.winfo_reqheight())//2-32)
        w.geometry(f'+{x}+{y}')

    def reveal(self):
        w = self.win
        w.deiconify()
        w.state('normal')
        self.center()
        w.attributes('-topmost',True)
        w.lift()
        self.draw()
        w.update_idletasks()
        hwnd = wt.HWND(int(w.frame(),0))
        ctypes.windll.user32.SetForegroundWindow(hwnd)
        w.focus_force()
        w.after(450,lambda: w.attributes('-topmost',False))

    def move(self,e):
        x,y = e.x/self.scale,e.y/self.scale
        hot = 23<=x<=518 and 77<=y<=165 or 370<=x<=518 and 177<=y<=206
        self.c.config(cursor='hand2' if hot else '')
        self.hover = x if 49<=x<=509 and 218<=y<=345 else None
        if not getattr(self,'pending',False):
            self.pending = True
            self.win.after(45,self.draw)

    def leave(self,e):
        self.hover = None
        self.draw()

    def click(self,e):
        x,y = e.x/self.scale,e.y/self.scale
        if 370<=x<517 and 177<=y<=206:
            self.span = (60,300,900)[int((x-370)//49)]
        if 23<=x<=518 and 77<=y<=165:
            i = int((x-23)//168)
            if not self.shown[i] or sum(self.shown)>1:
                self.shown[i] = not self.shown[i]
        self.draw()

    def tick(self):
        self.now = time.time()
        d,self.state = reading(self.now)
        self.data = d
        if d:
            self.points[d['sample']] = (d['cpu'],d['gpu'] or None,d['disk'],d['throttle'])
        self.points = {k:v for k,v in self.points.items() if -2<=self.now-k<=905}
        self.badge,self.hue = label(self.state,d,self.now)
        self.win.title('ChillCompute  ·  '+self.badge+('  ·  CPU '+degree(d['cpu']) if d else ''))
        self.draw()
        self.win.after(1000,self.tick)

    def draw(self):
        self.pending = False
        if self.win.state() == 'iconic' or not hasattr(self,'data'):
            return
        c,s,d = self.c,self.scale,self.data
        c.delete('all')
        def text(x,y,value,size=12,color=TXT,bold=False,anchor='w'):
            c.create_text(x*s,y*s,text=value,fill=color,anchor=anchor,
                          font=('Segoe UI',-round(size*s),'bold' if bold else 'normal'))
        def box(x,y,w,h,r,color):
            c.create_polygon(*[v*s for v in (x+r,y,x+w-r,y,x+w,y,x+w,y+r,x+w,y+h-r,
                x+w,y+h,x+w-r,y+h,x+r,y+h,x,y+h,x,y+h-r,x,y+r,x,y)],smooth=True,fill=color)
        def line(coords,color,width=1):
            c.create_line(*[v*s for v in coords],fill=color,width=width*s,joinstyle='round')
        def dot(x,y,r,color):
            c.create_oval((x-r)*s,(y-r)*s,(x+r)*s,(y+r)*s,fill=color,outline='')
        c.create_image(37*s,38*s,image=self.logo)
        text(64,36,'ChillCompute',21,TXT,True)
        box(350,22,168,32,16,'#12332f' if self.hue==MINT else '#352b24')
        dot(367,38,4,self.hue)
        text(445,37,self.badge,13,self.hue,True,'center')
        start = self.now-self.span
        rows = sorted((t,v) for t,v in self.points.items() if start<=t<=self.now+2)
        for i,(name,key) in enumerate(zip(('CPU','GPU  ·  MX550','SSD  ·  MAX'),('cpu','gpu','disk'))):
            x = 22+168*i
            col = COLORS[i] if self.shown[i] else MUTED
            box(x,76,160,88,13,PANEL if self.shown[i] else '#101927')
            dot(x+17,95,4,col)
            text(x+28,94,name,12,col,True)
            val = 'Veille' if i==1 and d.get('adapter')=='D3' else degree(d.get(key) or None)
            text(x+13,130,val,26,TXT if self.shown[i] else MUTED,True)
            peak = max((v[i] or 0 for t,v in rows),default=0)
            if peak:
                text(x+145,119,'PIC',10,MUTED,True,'e')
                text(x+145,138,degree(peak),13,col,True,'e')
        text(23,191,'Températures  ·  °C',14,TXT,True)
        for j,n in enumerate((60,300,900)):
            x = 370+j*49
            if n==self.span:
                box(x,178,48,27,8,'#243b54')
            text(x+24,191,str(n//60)+' min',12,CYAN if n==self.span else MUTED,True,'center')
        def at(t):
            return 49+460*min(1,(t-start)/self.span)
        def sy(v):
            return 344-126*min(1,max(0,(v-20)/80))
        for v in range(20,101,20):
            y = sy(v)
            line([49,y,511,y],GRID)
            text(39,y,str(v),11,MUTED,False,'e')
        for j in range(5):
            text(49+j*115,361,clock(start+self.span*j/4),
                 11,MUTED,False,'center')
        for t,v in rows:
            if v[3]:
                line([at(t),211,min(511,at(t)+max(1,920/self.span)),211],AMBER,3)
        for i,col in enumerate(COLORS):
            if not self.shown[i]:
                continue
            path = []
            last = 0
            for t,v in rows:
                if v[i] is None or t-last>9:
                    if len(path)>2:
                        line(path,col,2)
                    path = []
                if v[i] is not None:
                    path.extend((at(t),sy(v[i])))
                last=t
            if len(path)>2:
                line(path,col,2)
            if path and self.now-last<=9:
                dot(*path[-2:],3,col)
        line([22,379,518,379],GRID)
        if self.hover and rows:
            t,v = min(rows,key=lambda a:abs(at(a[0])-self.hover))
            line([at(t),218,at(t),344],MUTED)
            text(23,401,clock(t),12,TXT,True)
            for i,k in enumerate(('CPU','GPU','SSD')):
                text(102+i*99,401,k+'  '+degree(v[i]),12,COLORS[i],True)
                if self.shown[i] and v[i] is not None:
                    dot(at(t),sy(v[i]),4,COLORS[i])
            text(517,401,'Bridage' if v[3] else '',12,AMBER,True,'e')
        elif d:
            dot(27,401,4,AMBER)
            text(39,400,'Bridage CPU',12,MUTED)
            text(120,400,'Actif' if d['throttle'] else 'Non',12,AMBER if d['throttle'] else TXT,True)
            text(517,400,'HWiNFO    '+clock(d['sample']),12,MUTED,False,'e')
        else:
            text(22,400,'Mesures indisponibles   ·   '+self.state[:43],12,AMBER)


def main():
    api = ctypes.windll
    api.user32.SetProcessDPIAware()
    api.shell32.SetCurrentProcessExplicitAppUserModelID('ChillCompute.Thermal.Dashboard')
    kernel = ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateEventW.restype = wt.HANDLE
    ctypes.set_last_error(0)
    handle = kernel.CreateEventW(None,False,False,'Local\\ChillComputeDashboardShow')
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    event = wt.HANDLE(handle)
    minimized = '--minimized' in sys.argv
    if error == 183:
        if not minimized:
            kernel.SetEvent(event)
        return
    root = tk.Tk()
    root.withdraw()
    app = Dashboard(root)
    app.center()
    root.update_idletasks()
    if minimized:
        root.iconify()
    else:
        root.after_idle(app.reveal)

    def listen():
        if kernel.WaitForSingleObject(event,0) == 0:
            app.reveal()
        root.after(250,listen)

    listen()
    root.mainloop()


if __name__ == '__main__':
    main()
