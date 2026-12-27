"""Race display. Only frozen estimates and contemporaneous observations."""
from bisect import bisect_left
import json
import time

from PySide6.QtCore import Qt, QPointF, QRectF, QTimer, Slot
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QComboBox,
                               QSlider, QLabel, QApplication)

from engineer.strategy.driver import REPLAY, LIMIT, empty
from gui.style import font, text
from gui.voice import Bar
from telemetry.theme import BG, FIGURES, FONT, INK, LINE, MUTED as DIM, OTHER as BLUE, PANEL, RAISED, WARN, YOU, mix
from telemetry.track_db import load_track

ALERT = mix(WARN,PANEL,.16)
# Where the example race was driven, and where B and C are there. Its frames do not say so.
MONZA = dict(title='Monza   /   GT3',key='Autodromo Nazionale Monza',marks=dict(B=.075,C=.14458))
NOTES = dict(waiting='Warte auf Renntelemetrie',missing='Daten fehlen',stale='Daten veraltet',
             pit='Boxengasse',tyres='Reifenservice ohne Referenz',no_service='Kein Tankservice',
             repair='Pflichtreparatur  ·  Dauer offen, keine Prognose',
             caution='Gelbphase  ·  keine Prognose',
             black='Black Flag  ·  Art der Strafe offen, keine Prognose',
             disqualified='Disqualifiziert  ·  keine Prognose',
             over='Kein Stopp mehr  ·  danach bliebe keine Runde',
             finish='Zielflagge',unsupported='Startet im Rennen  ·  nicht auf Ovalen',
             replay_missing='Replay nicht gefunden',running='Sammle Abschnittszeiten')


def value(n,digits=1,suffix=''):
    return '—' if n is None else f'{n:.{digits}f}'.replace('.',',')+suffix


def clock(seconds):
    if seconds is None:
        return '—'
    m,s = divmod(max(0,int(seconds)),60)
    return f'{m:02}:{s:02}'


def gap(pair):
    return '—' if not pair else '#'+pair[0]+'   '+value(pair[1],2,' s')


class Board(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(720,394)
        self.setCursor(Qt.PointingHandCursor)
        self.frame = empty('waiting')
        self.selected = 0
        self.replay = True
        self.track = []  # the map
        self.key = None  # of this track
        self.again = 0.  # when to look for it once more

    def where(self):
        """The track of this frame, nothing where there is none."""
        return self.frame.get('where') or (MONZA if self.replay else {})

    def take(self,frame):
        """Show this frame, with the map of its track. On a new track there is none before the first lap is driven."""
        self.frame = frame
        key = self.where().get('key')
        if key!=self.key or not self.track and time.monotonic()>=self.again:
            self.key,self.again = key,time.monotonic()+5
            self.track = key and load_track(key) or []
        self.update()

    def transform_size(self):
        scale = min(self.width()/1180,self.height()/632)  # the panels reach from 10 to 1190 and from 8 to 640
        return scale,(self.width()-1200*scale)/2,-8*scale

    def mousePressEvent(self,event):
        scale,x,y = self.transform_size()
        row = int(((event.position().y()-y)/scale-167)//83)
        if 0<=row<len(self.frame['plans']) and (event.position().x()-x)/scale>=368:
            self.selected = row
            self.update()

    def paintEvent(self,event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(),QColor(BG))
        scale,x0,y0 = self.transform_size()
        p.translate(x0,y0)
        p.scale(scale,scale)

        def rect(x,y,w,h,color,r=12):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x,y,w,h),r,r)

        def label(x,y,s,size=16,color=INK,bold=True,align='left',width=330):
            p.setFont(font(size,QFont.DemiBold if bold else QFont.Normal,FIGURES if bold else FONT))
            p.setPen(QColor(color))
            alignment = {'left':Qt.AlignLeft,'right':Qt.AlignRight,'center':Qt.AlignHCenter}[align]
            left = x if align=='left' else x-width if align=='right' else x-width/2
            p.drawText(QRectF(left,y-size,width,size*2),alignment|Qt.AlignVCenter,str(s))

        f,where = self.frame,self.where()
        plans = f['plans']
        selected = min(self.selected,len(plans)-1)  # the list gets shorter towards the end of the race
        plan = plans[selected] if plans else None
        rect(10,8,1180,72,PANEL)
        color = BLUE if self.replay else YOU
        rect(28,26,96,36,mix(color,PANEL,.2),8)
        label(76,43,'Replay' if self.replay else 'Live',16,color,True,'center')
        title = QFontMetricsF(font(23,QFont.DemiBold,FIGURES)).elidedText(where.get('title') or '',Qt.ElideRight,250)
        label(143,43,title,23)
        own = '#'+f['own'] if f.get('own') else '—'
        label(415,43,own,24,DIM)
        for x,title,datum in [(543,'Klasse',f"P{f['pos']}" if f.get('pos') else '—'),
                              (747,'Runde',f.get('lap','—')),(948,'Restzeit',clock(f.get('remaining')))]:
            label(x,44,title,14,DIM)
            label(x+87,42,datum,31)
        rect(10,94,340,315,PANEL)
        label(31,126,'Auf der Strecke',16,DIM)
        for key,y,title in [('front',182,'Vorn'),('back',327,'Hinten')]:
            pair = f.get(key)
            label(32,y,title,14,DIM)
            label(116,y,'#'+pair[0] if pair else '—',24)
            label(326,y,value(pair[1] if pair else None,2,' s'),29,
                  WARN if pair and pair[1] is not None and pair[1]<1 else INK,True,'right')
        for key,y in [('beside_front',206),('beside_back',301)]:
            if f.get(key):
                label(116,y,'#'+f[key][0]+(' an der Boxengasse' if f[key][1]=='pit' else ' neben der Strecke'),14,WARN,width=220)
        rect(27,217,306,70,mix(YOU,PANEL,.13),9)
        rect(27,217,5,70,YOU,2)
        label(47,251,own,30,YOU)
        label(309,251,'Du',18,YOU,True,'right')
        if f.get('missing'):
            label(31,380,str(f['missing'])+' Gegner ohne Position',16,WARN,False)
        rect(364,94,826,315,PANEL)
        label(384,125,'Boxenfenster',17)
        review = f.get('review')
        if f.get('yellow') if plans else review and review.get('yellow'):
            rect(526,106,262,37,ALERT,7)
            label(657,124,'Gelb, nicht eingerechnet',15,WARN,True,'center',250)
        label(1168,125,'Vorn     /     Hinten' if f.get('review') else 'Ohne Stopps der Gegner, 100 m nach der Ausfahrt',14,BLUE,True,'right',520)
        if review and not plans:
            previous = review['plan']
            label(389,181,'R'+str(previous['lap'])+'   /   Prognose',16,DIM)
            label(683,181,gap(previous['front']),21)
            label(945,181,gap(previous['back']),21)
            for j,name in enumerate(('B','C')):
                actual = review['actual'].get(name,{})
                y = 257+j*65
                label(389,y,name+('    100 m' if j==0 else '    500 m'),21,BLUE)
                label(683,y,gap(actual.get('front')),23)
                label(945,y,gap(actual.get('back')),23)
            if review.get('repair'):
                label(390,382,'Reparatur in der Box gemeldet   ·   nicht in der Prognose',16,WARN,False,width=775)
            else:
                label(390,382,'Vorn  /  hinten   ·   Fehlende Durchfahrtszeiten bleiben offen',16,DIM,False, width=775)
        elif not plans:
            label(772,251,NOTES.get(f['status'],'—'),26,DIM,True,'center',780)
        else:
            for x,s in [(386,'Stopp'),(509,'Klasse'),(667,'Vorn'),(841,'Hinten'),(1048,'Rest an der Linie')]:
                label(x,154,s,13,DIM)
        for i,row in enumerate(plans):
            y = 167+i*83
            if i==selected:
                rect(377,y,800,72,RAISED,8)
                rect(377,y+12,4,48,YOU,2)
            elif i:
                rect(387,y-5,775,1,LINE,0)
            a,b = row['rank']
            label(390,y+34,'R'+str(row['lap']),27,YOU if i==selected else INK)
            label(508,y+34,'P'+str(a)+(f'–{b}' if b!=a else ''),23)
            for x,side in [(667,'front'),(841,'back')]:
                pair = row[side]
                label(x,y+21,'#'+pair[0] if pair else '—',16,DIM)
                label(x,y+48,value(pair[1] if pair else None,2,' s'),22)
            left = row['left']
            low = left is not None and f.get('use') and left < f['use']
            label(1161,y+34,value(left,2,' l'),23,WARN if low else INK,True,'right')
        rect(10,423,340,217,PANEL)
        label(31,454,'Kraftstoff',16,DIM)
        label(31,506,value(f.get('fuel'),2,' l'),40)
        fuel,use = f.get('fuel'),f.get('use')
        label(326,508,value(fuel/use if use and fuel is not None else None,1,' R'),24,BLUE,True,'right')
        for s,n,y in [('Verbrauch pro Runde',use,565),('Tankmenge gewählt',f.get('added'),604)]:
            label(31,y,s,17,DIM,False)
            label(325,y,value(n,2,' l'),19,INK,True,'right')
        rect(364,423,826,217,PANEL)
        if self.track:
            def at(x,y):
                return QPointF(387.5+x*173,442+y*173)  # one scale for both, or the circuit is out of shape
            route = QPainterPath()
            for i,(_,x,y) in enumerate(self.track):
                (route.lineTo if i else route.moveTo)(at(x,y))
            route.closeSubpath()
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor('#454b52'),5,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.drawPath(route)
            for name,fraction,c in [*((n,at,BLUE) for n,at in where.get('marks',{}).items()),('',f.get('share'),YOU)]:
                if fraction is None:
                    continue
                _,x,y = min(self.track,key=lambda a:abs(a[0]-fraction))
                v = at(x,y)
                rect(v.x()-6,v.y()-6,12,12,c,6)
                if name:
                    label(v.x()-23,v.y(),name,15,c)
        if review and not plans:
            label(585,466,'Boxengasse' if f['status']=='pit' else 'Rückkehr',18,BLUE)
            label(585,525,'Beobachtungsliste vor dem Stopp',19,DIM,True,width=520)
            for j,name in enumerate(('B','C')):
                label(585+j*277,585,name+'   '+'  '.join('#'+n for n in review['plan']['top_'+name.lower()]),20)
        elif plan:
            label(585,457,'Verkehr   /   R'+str(plan['lap']),17)
            rect(947,439,224,37,ALERT,7)
            label(1059,457,'Unsicher, '+str(plan['unknown'])+' offen',15,WARN,True,'center')
            for tag,key,y in [('B    100 m','top_b',515),('C    500 m','top_c',564)]:
                label(585,y,tag,17,BLUE)
                for j,number in enumerate(plan[key]):
                    label(756+j*89,y,'#'+number,24)
            label(585,610,'Risikoliste · keine Reihenfolge',15,DIM,False)
            tyres = ' mit vier neuen Reifen' if f.get('tyres') else ''
            about = ' ca. ' if where.get('about') else '   '
            label(1165,610,'Boxenverlust'+tyres+about+value(plan['loss'],1,' s'),18,INK,True,'right',380)
        else:
            label(586,494,NOTES.get(f['status'],'—'),23,DIM,True,'left',560)
            label(586,558,'B    100 m      C    500 m',18,BLUE)
        p.end()


class StrategyTab(QWidget):
    def __init__(self,offline=False,logs=None):
        """`logs` is the folder of the recordings, each with what the race engineer said in it."""
        super().__init__()
        self.board = Board()
        self.engineer = Bar(logs=logs)
        self.frame_data = None
        self.live = empty('waiting')
        self.replay = offline
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24,18,24,18)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(text('Strategie','title'))
        head.addSpacing(16)
        head.addWidget(text('Boxenstopps, Abstände und Kraftstoff im Rennen','muted'),1)
        self.source = QComboBox()
        self.source.addItems(['Live','Monza, Beispielrennen'])
        self.source.setMinimumWidth(190)
        self.source.setCurrentIndex(int(offline))
        self.source.setEnabled(not offline)
        head.addWidget(self.source)
        layout.addLayout(head)
        layout.addWidget(self.board,1)
        layout.addWidget(self.engineer)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.play = QPushButton('Start')
        self.play.setMinimumWidth(75)
        self.play.clicked.connect(self.toggle)
        controls.addWidget(self.play)
        self.speed = QComboBox()
        self.speed.addItems(['1×','4×','16×','60×'])
        controls.addWidget(self.speed)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setMinimumWidth(100)
        self.slider.valueChanged.connect(self.seek)
        self.slider.sliderPressed.connect(self.pause)
        self.slider.actionTriggered.connect(lambda _: self.pause())
        controls.addWidget(self.slider,1)
        self.elapsed = QLabel('00:00')
        controls.addWidget(self.elapsed)
        self.jumps = []
        for mark in ('R9','R10','R11','Box','B','C'):
            btn = QPushButton(mark)
            btn.setMinimumWidth(40)
            btn.clicked.connect(lambda _,k=mark:self.jump(k))
            self.jumps.append(btn)
            controls.addWidget(btn)
        self.source.currentIndexChanged.connect(self.mode)
        self.mode(int(offline))
        self.guard = QTimer(self)
        self.guard.timeout.connect(self.refresh)
        self.guard.start(200)

    def mode(self,index):
        self.pause()
        self.board.selected = 0
        self.board.replay = self.replay = bool(index)
        for widget in [self.play,self.speed,self.slider,self.elapsed,*self.jumps]:
            widget.setVisible(self.replay)
        if self.replay:
            if self.isVisible():
                self.load()
        else:
            self.engineer.show_calls(self.engineer.heard)
            self.refresh()

    def showEvent(self,event):
        super().showEvent(event)
        if self.replay:
            self.load()

    def hideEvent(self,event):
        self.pause()
        super().hideEvent(event)

    def load(self):
        if self.frame_data is None:
            try:
                payload = json.loads(REPLAY.read_text(encoding='utf8'))
                self.marks = payload['marks']
                self.frames = payload['frames']
                self.ticks = [f['tick'] for f in self.frames]
                self.calls = [(i,call) for i,f in enumerate(self.frames) for call in f.get('calls',())]
                self.slider.setRange(0,len(self.frames)-1)
                self.frame_data = True
                self.jump('R11')
            except (OSError,ValueError,KeyError,IndexError):
                self.board.take(empty('replay_missing'))
                return
        self.seek(self.slider.value())

    @Slot(dict)
    def on_snapshot(self,snapshot):
        self.live = (snapshot.get('strategy') or empty('unsupported')) if snapshot.get('connected') else empty('waiting')
        if 'race' in self.live:
            self.engineer.hear(self.live['race'],self.live['calls'])
            if not self.replay:
                self.engineer.show_calls(self.engineer.heard)
        self.refresh()

    def refresh(self):
        if self.replay:
            return
        f = self.live
        if 'stamp' in f:
            age = time.time()-f['stamp']
            delay = (f['tick']-f['issued'])/60 if f.get('issued') is not None else 0
            if age<0 or age+delay>LIMIT:
                f = empty('stale')
        self.board.take(f)

    def jump(self,key):
        if self.frame_data:
            self.pause()
            self.board.selected = 0
            self.slider.setValue(bisect_left(self.ticks,self.marks[key]))
            self.seek(self.slider.value())

    def seek(self,index):
        if not self.frame_data or not self.replay:
            return
        self.board.take(self.frames[index])
        self.engineer.show_calls(tuple(call for i,call in self.calls if i<=index))
        self.elapsed.setText(clock((self.ticks[index]-self.ticks[0])/60))

    def pause(self):
        if self.timer.isActive():
            self.engineer.speaker.stop()
        self.timer.stop()
        self.play.setText('Start')

    def toggle(self):
        if self.timer.isActive():
            self.pause()
        elif self.frame_data and self.replay:
            if self.slider.value()==self.slider.maximum():
                self.slider.setValue(0)
            self.cursor_tick = self.ticks[self.slider.value()]
            self.last_time = time.monotonic()
            self.play.setText('Pause')
            self.timer.start(40)

    def advance(self):
        now = time.monotonic()
        self.cursor_tick += (now-self.last_time)*60*(1,4,16,60)[self.speed.currentIndex()]
        self.last_time = now
        index = max(0,bisect_left(self.ticks,self.cursor_tick)-1)
        if self.speed.currentIndex()<2:  # faster than that he could not keep up
            self.engineer.speak(call for i,call in self.calls if self.slider.value()<i<=index)
        self.slider.setValue(index)
        if index>=self.slider.maximum():
            self.pause()


def main():
    import sys
    from gui.style import apply_theme
    app = QApplication(sys.argv)
    if app.platformName()=='offscreen':
        from PySide6.QtGui import QFontDatabase
        for font in ['segoeui','segoeuib','seguisb','bahnschrift']:
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/'+font+'.ttf')
    apply_theme()
    tab = StrategyTab(offline=True)
    tab.setWindowTitle('Monza · Strategie-Replay')
    tab.resize(1320,790)
    tab.show()
    if '--preview' in sys.argv:
        app.processEvents()
        tab.grab().save(str(REPLAY.with_suffix('.png')))
        tab.close()
        return
    sys.exit(app.exec())


if __name__=='__main__':
    main()
