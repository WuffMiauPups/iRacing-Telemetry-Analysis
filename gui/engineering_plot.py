"""Plot only the selected laps. No raw channels kept in the index."""
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from PySide6.QtWidgets import QWidget,QVBoxLayout,QComboBox,QLabel
from telemetry.engineering import aligned,lap_data

GROUPS = {
    "Fahrer · Bremse und Gas in %": [
        ("Speed","km/h",3.6),("Brake","Bremse",100),("Throttle","Gas",100),
        ("SteeringWheelAngle","Lenkung °",180/np.pi),("YawRate","Gieren °/s",180/np.pi)],
    "Fahrwerk · Bodenfreiheit in mm": [(p+"rideHeight",p,1000) for p in ("LF","RF","LR","RR")],
    "Dämpfer · Geschwindigkeit in m/s": [(p+"shockVel",p,1) for p in ("LF","RF","LR","RR")],
    "Dämpfer · Federweg in mm": [(p+"shockDefl",p,1000) for p in ("LF","RF","LR","RR")],
    "Räder · Geschwindigkeit in km/h": [(p+"speed",p,3.6) for p in ("LF","RF","LR","RR")],
    "Reifen · Mitte der Lauffläche in °C": [(p+"tempM",p,1) for p in ("LF","RF","LR","RR")],
    "Reifen · Karkasse Mitte in °C": [(p+"tempCM",p,1) for p in ("LF","RF","LR","RR")],
    "Reifen · Restprofil Mitte in %": [(p+"wearM",p,100) for p in ("LF","RF","LR","RR")],
    "Reifen · Druck in kPa": [(p+"pressure",p,1) for p in ("LF","RF","LR","RR")],
    "Balance · Beschleunigung in g": [("LatAccel","Quer",1/9.81),("LongAccel","Längs",1/9.81),
        ("VertAccel","Vertikal",1/9.81),("Pitch","Nick °",180/np.pi),("Roll","Roll °",180/np.pi)],
    "Elektronik · Einstellungen und ABS-Aktivität": [
        ("dcBrakeBias","BB %",1),("dcTractionControl","TC",1),("dcABS","ABS",1),
        ("BrakeABSactive","ABS aktiv",1),("BrakeABScutPct","ABS cut",1)]
}


class EngineeringPlot(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.group = QComboBox()
        self.group.addItems(GROUPS)
        layout.addWidget(self.group)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.figure = Figure(figsize=(5,4),facecolor="#101e2b")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.toolbar = NavigationToolbar2QT(self.canvas,self)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas,1)
        self.inputs = []
        self.group.currentTextChanged.connect(self.render)

    def update_laps(self, inputs):
        self.inputs = inputs
        self.render()

    def render(self):
        self.figure.clear()
        self.toolbar.update()
        try:
            curves = [(tag,col,aligned(lap_data(item,l),l)) for tag,col,item,l in self.inputs]
        except Exception as e:
            self.info.setText(str(e))
            self.canvas.draw_idle()
            return
        self.info.setText("   ·   ".join(tag for tag,_,_ in curves) +
                          ("   |   Δ über null = B verliert Zeit" if len(curves)==2 else ""))
        if not curves:
            self.info.setText("Wähle eine gefilterte Runde.")
            self.canvas.draw_idle()
            return
        group = GROUPS[self.group.currentText()]
        axes = self.figure.subplots(len(group)+int(len(curves)==2),1,sharex=True)
        self.figure.subplots_adjust(left=.14,right=.98,top=.98,bottom=.1,hspace=.17)
        for ax in axes:
            ax.set_facecolor("#14293a")
            ax.tick_params(colors="#b9cddd",labelsize=8)
            ax.grid(color="#294153",linewidth=.65)
            for s in ax.spines.values():
                s.set_visible(False)
        for ax,(key,label,factor) in zip(axes,group):
            ax.set_ylabel(label,color="white",fontsize=8)
            for tag,color,(x,t,series) in curves:
                vals = series(key)
                if vals is not None:
                    ax.plot(x,vals*factor,color=color,lw=1.15,label=tag)
            if not ax.lines:
                ax.text(.5,.4,"Kein Kanal",color="#acc3d4",transform=ax.transAxes)
        if len(curves)==2:
            axes[-1].axhline(0,color="white",lw=.6)
            axes[-1].plot(curves[0][2][0],curves[1][2][1]-curves[0][2][1],
                          color="#ffdb83",lw=1.35)
            axes[-1].set_ylabel("Δ s",color="white",fontsize=8)
        axes[-1].set_xlim(0,100)
        axes[-1].set_xlabel("Rundenposition in %",color="white",fontsize=9)
        self.canvas.draw_idle()
