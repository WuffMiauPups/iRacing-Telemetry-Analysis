"""Plot only the selected laps. No raw channels kept in the index."""
import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QComboBox,QLabel
from gui.chart_style import caption
from telemetry.engineering import aligned,lap_data,subsamples

DEG = 180/np.pi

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
        ("BrakeABSactive","ABS aktiv",1),("BrakeABScutPct","ABS cut",1)],
    "Pedale · Roheingabe in %": [("ThrottleRaw","Gas roh",100),("Throttle","Gas",100),
        ("BrakeRaw","Bremse roh",100),("Brake","Bremse",100),("ClutchRaw","Kupplung roh",100),
        ("HandbrakeRaw","Handbremse",100),("Gear","Gang",1)],
    "Bremsen · Leitungsdruck in bar": [(p+"brakeLinePress",p,1) for p in ("LF","RF","LR","RR")],
    "Lenkung · Kraft": [("SteeringWheelTorque_ST","Nm 360 Hz",1),("SteeringWheelTorque","Nm",1),
        ("SteeringWheelPctTorqueSign","FFB %",100),("SteeringWheelLimiter","Limiter %",100)],
    "Fahrwerk · Mittlere Dämpfer in mm": [(p+"shockDefl",p,1000) for p in
        ("CF","CR","ROLLF","ROLLR","LFSH","RFSH","LRSH","RRSH")]+[("CFSRrideHeight","Splitter",1000)],
    **{f"Reifen · {name} Lauffläche in °C": [(p+"temp"+s,label,1) for s,label in
        (("L","links"),("M","Mitte"),("R","rechts"))] for p,name in
        (("LF","VL"),("RF","VR"),("LR","HL"),("RR","HR"))},
    "Reifen · Rumble-Frequenz in Hz": [(f"Tire{p}_RumblePitch",p,1) for p in ("LF","RF","LR","RR")],
    "Bewegung · Geschwindigkeit je Achse in m/s": [("VelocityX","längs",1),("VelocityY","quer",1),
        ("VelocityZ","hoch",1)],
    "Bewegung · Drehraten in °/s": [("YawRate","Gieren",DEG),("PitchRate","Nicken",DEG),("RollRate","Rollen",DEG)],
    "Motor": [("RPM","1/min",1),("ManifoldPress","Ladedruck",1),("FuelUsePerHour","kg/h",1),
        ("FuelPress","Benzin bar",1),("OilTemp","Öl °C",1),("OilPress","Öl bar",1),("WaterTemp","Wasser °C",1),
        ("Voltage","V",1)],
    "Hybrid und DRS": [("EnergyERSBatteryPct","Batterie %",100),("PowerMGU_K","MGU-K kW",.001),
        ("PowerMGU_H","MGU-H kW",.001),("TorqueMGU_K","MGU-K Nm",1),("EnergyMGU_KLapDeployPct","Einsatz %",100),
        ("DRS_Status","DRS",1),("P2P_Status","P2P",1)],
    "Abstände": [("CarDistAhead","vorn m",1),("CarDistBehind","hinten m",1),
        ("GapAhead_s","vorn s",1),("GapBehind_s","hinten s",1)],
    "Delta der Simulation in s": [("LapDeltaToBestLap","Bestzeit",1),("LapDeltaToOptimalLap","Optimal",1),
        ("LapDeltaToSessionBestLap","Session",1)],
    "Wetter": [("WindVel","Wind km/h",3.6),("WindDir","Richtung °",DEG),("AirTemp","Luft °C",1),
        ("TrackTempCrew","Strecke °C",1),("AirDensity","Dichte",1),("RelativeHumidity","Feuchte %",100),
        ("Precipitation","Regen %",100),("TrackWetness","Nässe",1)],
    "Position": [("Alt","Höhe m",1),("Lat","Breite",1),("Lon","Länge",1)],
}
WHOLE_GROUP = "Ganze Gruppe"


class EngineeringPlot(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.group = QComboBox()
        self.group.addItems(GROUPS)
        self.single = QComboBox()
        self.single.setToolTip("Einen beliebigen Kanal der gewählten Runde anzeigen")
        self.single.addItem(WHOLE_GROUP)
        line = QHBoxLayout()
        line.addWidget(self.group,2)
        line.addWidget(self.single,1)
        layout.addLayout(line)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.figure = Figure(figsize=(5,4),facecolor="#10161e")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.toolbar = NavigationToolbar2QT(self.canvas,self)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.canvas,1)
        self.inputs = []
        self.group.currentTextChanged.connect(self.render)
        self.single.currentTextChanged.connect(self.render)

    def update_laps(self, inputs):
        self.inputs = inputs
        self.render()

    def _offer_channels(self, curves):
        """List what the selected laps contain, keeping the current choice."""
        names = sorted({k for _,_,data,_ in curves for k,v in data.items()
                        if v.ndim==1 or k.endswith("_ST")},key=str.casefold)
        if names==[self.single.itemText(i) for i in range(1,self.single.count())]:
            return
        current = self.single.currentText()
        self.single.blockSignals(True)
        self.single.clear()
        self.single.addItems([WHOLE_GROUP,*names])
        self.single.setCurrentIndex(max(0,self.single.findText(current)))
        self.single.blockSignals(False)

    def render(self):
        self.figure.clear()
        self.toolbar.update()
        try:
            loaded = [(tag,col,lap_data(item,l),l) for tag,col,item,l in self.inputs]
            curves = [(tag,col,data,aligned(data,l)) for tag,col,data,l in loaded]
        except Exception as e:
            self.info.setText(str(e))
            self.canvas.draw_idle()
            return
        self.info.setText("   ·   ".join(tag for tag,*_ in curves) +
                          ("   |   Δ über null = B verliert Zeit" if len(curves)==2 else ""))
        if not curves:
            self.info.setText("Wähle eine gefilterte Runde.")
            self.canvas.draw_idle()
            return
        self._offer_channels(curves)
        key = self.single.currentText()
        self.single.setToolTip(key if key!=WHOLE_GROUP else "Einzelkanal auswählen")
        group = GROUPS[self.group.currentText()]
        if key!=WHOLE_GROUP:
            group = [("Speed","km/h",3.6),(key,key,1)]
        group = [g for g in group if any(g[0] in data for _,_,data,_ in curves)]
        if not group:
            self.info.setText("Dieses Auto liefert keinen Kanal dieser Gruppe.")
            self.canvas.draw_idle()
            return
        axes = self.figure.subplots(len(group)+int(len(curves)==2),1,sharex=True,squeeze=False)[:,0]
        self.figure.subplots_adjust(left=.14,right=.98,top=.98,bottom=.1,hspace=.17)
        for ax in axes:
            ax.set_facecolor("#151d27")
            ax.tick_params(colors="#b9cddd",labelsize=8)
            ax.grid(color="#303c4b",linewidth=.65)
            for s in ax.spines.values():
                s.set_visible(False)
        for ax,(key,label,factor) in zip(axes,group):
            caption(ax,label if len(label)<14 else label[:12]+"…")

            for tag,color,data,(x,t,series) in curves:
                if key.endswith("_ST") and key in data:
                    x,vals = subsamples(data,key)
                else:
                    vals = series(key)
                if vals is not None:
                    ax.plot(x,vals*factor,color=color,lw=1.15,label=tag)
        if len(curves)==2:
            axes[-1].axhline(0,color="white",lw=.6)
            axes[-1].plot(curves[0][3][0],curves[1][3][1]-curves[0][3][1],
                          color="#ffdb83",lw=1.35)
            caption(axes[-1],"Δ","s")
        axes[-1].set_xlim(0,100)
        axes[-1].set_xlabel("Rundenposition in %",color="white",fontsize=9)
        self.canvas.draw_idle()
