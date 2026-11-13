import numpy as np
import pandas as pd
import folium
from branca.colormap import LinearColormap
import gpxpy
from gpxcsv import gpxtolist
import json
import sys
import io
import requests
from os.path import exists
from os import mkdir, remove
from bs4 import BeautifulSoup
from matplotlib.figure import Figure
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from PyQt5.QtCore import Qt, QRect, QRectF, QDate, QPoint
from PyQt5.QtGui import QPainter, QColor, QFont, QPalette
from PyQt5.QtWidgets import (QGridLayout,QFormLayout,QLabel,QDialogButtonBox,QLineEdit,QInputDialog,QDialog,QApplication, QMainWindow, QCalendarWidget, QPushButton, QWidget, QAction, qApp, QTabWidget, QVBoxLayout, QHBoxLayout, QMessageBox, QSizePolicy, QScrollArea)
from PyQt5.QtWebEngineWidgets import QWebEngineView

import calendar
import html
import re
import zipfile
from pathlib import Path

# resolve data files relative to this script, not the current working directory
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / 'data'

useStravaApi = False
if useStravaApi:
    from lib.StravaParser import StravaApi
spacefill = lambda x,n: ('&nbsp;'*(n-len(x)))+x

def analyzeGPX(id):
    df = pd.DataFrame(gpxtolist(str(DATA_DIR / (str(id) + '.gpx'))))
    statname = ['time','lat','lon','ele','speed','hr','cad']
    stattype = ['object','float','float','float','float','int','int']
    track = np.zeros((len(df),len(statname)))
    track = pd.DataFrame(track, columns=statname)
    availableKeys = df.keys()
    for m in range(len(statname)):
        if statname[m] in availableKeys:
            track[[statname[m]]] = df[[statname[m]]]
        if stattype[m] == 'int':
            # GPX files without HR/cadence on every point produce NaN values
            track[statname[m]] = pd.to_numeric(
                track[statname[m]], errors='coerce').fillna(0).astype(int)
        else:
            track[[statname[m]]] = track[[statname[m]]].astype(stattype[m])
    #track['time'] = pd.to_datetime(track['time'], format='%Y-%m-%d %H:%M:%S')
    # ISO8601 also accepts fractional seconds (e.g. '2026-07-24T19:30:02.000Z')
    track['time'] = pd.to_datetime(track['time'], format='ISO8601', utc=True).dt.tz_localize(None)
    track = track.sort_values(by='time')

    r = 6371000 #earth radius
    theta = np.deg2rad(np.array(track['lon']))
    phi = np.deg2rad(np.array(track['lat']))
    px = r*np.cos(theta)*np.sin(phi)
    py = r*np.sin(theta)*np.sin(phi)
    pz = r*np.cos(phi)
    dd = np.sqrt((px[1:]-px[:-1])**2+(py[1:]-py[:-1])**2+(pz[1:]-pz[:-1])**2)
    dd = np.concatenate(([0],dd))
    tt = np.array(track['time'].diff()/np.timedelta64(1, 's'))
    tt[0] = 1
    tt[tt<1] = 0
    # no measurement when two points share a timestamp: treat it as a GPS glitch
    speed = np.divide(dd, tt, out=np.full_like(dd, np.inf), where=tt > 0) #m/s
    speed = 1/(speed+1e-10)/60*1000
    speed = np.maximum(1,np.minimum(6,speed))
    track['speed'] = speed
    return track

def analyzeGPX_old(id):
    df = pd.DataFrame(gpxtolist(str(DATA_DIR / (str(id) + '.gpx'))))
    statname = ['time','lat','lon','ele','speed','hr','cad']
    stattype = ['object','float','float','float','float','int','int']
    track = np.zeros((len(df),len(statname)))
    track = pd.DataFrame(track, columns=statname)
    #load gpx
    with open(DATA_DIR / (str(id) + '.gpx')) as f:
        gpx = gpxpy.parse(f)
    #get coordinates,speed
    segment = gpx.tracks[0].segments[0]
    lat = []
    lon = []
    speed = []
    hr = []
    cad = []
    for p in range(len(segment.points)):
        point = segment.points[p]
        lat.append(point.latitude)
        lon.append(point.longitude)
        try:
            if point.extensions[0].tag[-2:]=='hr':
                hr.append(point.extensions[0].text)
            elif point.extensions[0].tag[-3:]=='cad':
                cad.append(point.extensions[0].text)
        except:
            pass
        try:
            if point.extensions[1].tag[-3:]=='cad':
                cad.append(point.extensions[1].text)
            elif point.extensions[1].tag[-2:]=='hr':
                hr.append(point.extensions[1].text)
        except:
            pass
        try:
            speed.append(60/3.6/segment.get_speed(p))
        except:
            speed.append(10)
    track['lat'] = lat
    track['lon'] = lon
    track['speed'] = speed
    if len(hr)==len(track):
        track['hr'] = hr
    if len(cad)==len(track):
        track['cad'] = cad
    return track

def generateMap(id):
    track = analyzeGPX(id);
    #colormap
    cmin,cmax = max(min(track['speed'][1:]),1),min(max(track['speed']),6)
    colormap = LinearColormap(colors=['red','yellow','green','blue'],vmin=cmin,vmax=cmax)

    #paint on map
    my_map = folium.Map(location=(track['lat'][0],track['lon'][0]), zoom_start=13)
    folium.Marker(location=(track['lat'][0],track['lon'][0]), tooltip='start', icon=folium.Icon(color='green',prefix='fa',icon='play')).add_to(my_map)
    folium.Marker(location=(track['lat'][len(track)-1],track['lon'][len(track)-1]), tooltip='end', icon=folium.Icon(color='red',prefix='fa',icon='stop')).add_to(my_map)
    ###folium.PolyLine(locations=coord,weight=5,opacity=0.8).add_to(my_map)
    folium.ColorLine(positions=track.loc[:,'lat':'lon'], colormap=colormap, weight=5, colors=track['speed']).add_to(my_map)
    #folium.ColorLine(positions=track.loc[:,'lat':'lon'], colormap=colormap, weight=5, colors=track['ele']).add_to(my_map)
    #folium.ColorLine(positions=track.loc[:,'lat':'lon'], colormap=colormap, weight=5, colors=track['hr']).add_to(my_map)
    #folium.ColorLine(positions=track.loc[:,'lat':'lon'], colormap=colormap, weight=5, colors=track['cad']).add_to(my_map)
    my_map.add_child(colormap)
    return my_map

#----- effort zones -----
HR_ZONES = [135, 155, 175, 190, 200]
ZONE_COLORS = {1:'#3b82f6', 2:'#22c55e', 3:'#eab308', 4:'#f97316', 5:'#ef4444'}
# pace thresholds (sec/km) slow -> fast; zone 1 = >= 300, zone 9 = < 190
PACE_ZONES = [300, 270, 240, 230, 225, 220, 210, 200, 190]
SPORT_COLORS = {
    'Run': '#3b82f6',
    'Ride': '#22c55e',
    'Walk': '#eab308',
    'Swim': '#f97316',
    'WeightTraining': '#ef4444',
    'InlineSkate': '#a855f7',
    'Workout': '#7c8698',
}
PACE_COLORS = ['#38bdf8', '#22d3ee', '#2dd4bf', '#4ade80', '#a3e635',
               '#facc15', '#fb923c', '#f87171', '#a855f7']
ZONES_FILE = DATA_DIR / 'activity_zones.json'
ZONES_CONFIG = DATA_DIR / 'zones_config.json'
_zones = {}        # 'YYYY-MM' -> {aid(str): entry}
_zone_lookup = {}  # aid(int) -> entry

def saveZonesConfig():
    """Persist the user's HR and pace zone definitions."""
    try:
        with open(ZONES_CONFIG, 'w') as f:
            json.dump({'hr': HR_ZONES, 'pace': PACE_ZONES}, f)
    except Exception:
        pass

def loadZonesConfig():
    """Restore user-defined HR and pace zones from disk."""
    global HR_ZONES, PACE_ZONES
    if not exists(ZONES_CONFIG):
        return
    try:
        with open(ZONES_CONFIG) as f:
            cfg = json.load(f)
        if len(cfg.get('hr', [])) == len(HR_ZONES):
            HR_ZONES[:] = cfg['hr']
        if len(cfg.get('pace', [])) == len(PACE_ZONES):
            PACE_ZONES[:] = cfg['pace']
    except Exception:
        pass

def monthKey(dt):
    return dt.strftime('%Y-%m')

def loadZoneCache():
    """Load the per-month activity zone cache from disk."""
    global _zones, _zone_lookup
    _zones = {}
    if exists(ZONES_FILE):
        try:
            with open(ZONES_FILE) as f:
                raw = json.load(f)
            for m, entries in raw.items():
                _zones[str(m)] = {str(e['id']): e for e in entries}
        except Exception:
            _zones = {}
    _zone_lookup = {int(aid): e for m, d in _zones.items() for aid, e in d.items()}

def saveZoneCache():
    """Persist the per-month activity zone cache to disk."""
    raw = {m: list(d.values()) for m, d in _zones.items()}
    with open(ZONES_FILE, 'w') as f:
        json.dump(raw, f)

def computeZoneEntry(aid):
    """Parse one activity from disk and derive its zone/HR/pace stats."""
    hrz, pz = computeActivityStats(aid)
    zone = int(np.argmax(hrz)) + 1 if max(hrz) > 0 else 0
    return {'id': int(aid), 'zone': zone, 'hrz': hrz, 'pz': pz}

def getZoneEntry(activityID, month):
    """Return cached entry for an activity, parsing it from disk if missing."""
    try:
        aid = int(activityID)
    except (TypeError, ValueError):
        return None
    if aid not in _zone_lookup:
        try:
            e = computeZoneEntry(aid)
            _zones.setdefault(str(month), {})[str(aid)] = e
            _zone_lookup[aid] = e
            saveZoneCache()
        except Exception:
            return None
    return _zone_lookup.get(aid)

def invalidateZoneCache():
    """Drop the cached zone entries (stale after zone definitions change)."""
    global _zones, _zone_lookup
    _zones = {}
    _zone_lookup = {}
    if exists(ZONES_FILE):
        try:
            remove(ZONES_FILE)
        except Exception:
            pass

def ensureMonthCached(previewData, year, month):
    """Parse (from disk) only the activities of a given month not yet cached."""
    mask = (previewData['time'].dt.year == year) & (previewData['time'].dt.month == month)
    mkey = '%04d-%02d' % (year, month)
    d = _zones.setdefault(mkey, {})
    changed = False
    for aid in previewData[mask]['id'].astype(int):
        if str(aid) not in d:
            try:
                e = computeZoneEntry(aid)
                d[str(aid)] = e
                _zone_lookup[int(aid)] = e
                changed = True
            except Exception:
                continue
    if changed:
        saveZoneCache()

loadZoneCache()
loadZonesConfig()

def hrZone(hr):
    # missing/invalid heart rate (0 or NaN) is not part of any zone
    if not np.isfinite(hr) or hr <= 0:
        return 0
    z = int(np.minimum(np.searchsorted([0] + HR_ZONES, hr, side='right'), len(HR_ZONES)))
    return z if 1 <= z <= 5 else 0

def formatMinutes(seconds):
    minutes = int(round(seconds / 60))
    return f'{minutes//60}h{minutes%60:02d}m' if minutes >= 60 else f'{minutes}m'

def formatClock(seconds):
    """Format seconds as hh:mm:ss."""
    total = int(round(seconds))
    return '%02d:%02d:%02d' % (total//3600, (total % 3600)//60, total % 60)

def zoneTableHTML(title, prefix, times, ranges):
    """Dark-themed zone table: zone/time on the left, range right-aligned in grey."""
    rows = [
        '<div style="margin-top:10px;font-weight:700;color:%s;">%s</div>' % (DARK_TEXT, title),
        '<table width="100%" cellspacing="0" cellpadding="1">',
    ]
    for i, (seconds, zoneRange) in enumerate(zip(times, ranges), start=1):
        rows.append(
            '<tr><td style="color:%s;">&nbsp;&nbsp;&nbsp;&nbsp;%s%d&nbsp;&nbsp;%s</td>'
            '<td align="right" style="color:%s;">%s</td></tr>'
            % (DARK_TEXT, prefix, i, formatClock(seconds), DARK_MUTED, html.escape(zoneRange)))
    rows.append('</table>')
    return ''.join(rows)

def dominantZone(activityID, month):
    """Return the zone (1-5) in which most of the effort was spent, 0 if no HR data."""
    e = getZoneEntry(activityID, month)
    return e['zone'] if e else 0

def zoneDistances(activities):
    """Total distance (km) per zone for a set of activities."""
    dist = [0.0]*5
    for _, act in activities.iterrows():
        z = dominantZone(int(act['id']), monthKey(act['time']))
        if 1 <= z <= 5:
            dist[z-1] += float(act['distance'])/1000.0
    return dist

def sportDistances(activities):
    """Total distance (km) per sport for a set of activities."""
    dist = {}
    for _, act in activities.iterrows():
        sport = str(act['type'])
        dist[sport] = dist.get(sport, 0.0) + float(act['distance'])/1000.0
    return dist

def zoneTimes(activities):
    """Total time (seconds) per zone for a set of activities."""
    times = [0.0]*5
    for _, act in activities.iterrows():
        e = getZoneEntry(int(act['id']), monthKey(act['time']))
        if e:
            for i in range(5):
                times[i] += e['hrz'][i]
    return times

def activityZoneTimes(activityID, month):
    """Time (seconds) per zone for a single activity, or None."""
    e = getZoneEntry(activityID, month)
    return list(e['hrz']) if e else None

def paceZone(pace_sec_per_km):
    """Map pace (sec/km) to a 1-9 zone; 0 if invalid."""
    if not np.isfinite(pace_sec_per_km) or pace_sec_per_km <= 0:
        return 0
    for i, threshold in enumerate(PACE_ZONES):
        if pace_sec_per_km >= threshold:
            return i + 1
    return len(PACE_ZONES)

def computeActivityStats(activityID):
    """Per-activity HR zone times (Z1-Z5, sec) and pace zone times (P1-P9, sec).
    Parses the activity from disk on demand."""
    track = analyzeGPX(activityID)
    dt = track['time'].diff().dt.total_seconds().fillna(0).values
    hrz = [0.0]*5
    if 'hr' in track.columns:
        hr = pd.to_numeric(track['hr'], errors='coerce').values
        for i, h in enumerate(hr):
            z = hrZone(h)
            if z:
                hrz[z-1] += dt[i]
    pz = [0.0]*len(PACE_ZONES)
    speed = track['speed'].values  # min/km
    for i, s in enumerate(speed):
        z = paceZone(s*60)
        if z:
            pz[z-1] += dt[i]
    return hrz, pz

def formatPace(sec_per_km):
    m = int(sec_per_km//60)
    s = int(sec_per_km%60)
    return '{}:{:02d}'.format(m, s)

def parsePace(text):
    """Parse 'm:ss', 'mm:ss' or bare seconds into sec/km."""
    t = text.strip()
    if ':' in t:
        m, s = t.split(':')
        return int(m)*60 + int(s)
    return int(float(t))

def hrZoneRange(z):
    """Range label (bpm) for HR zone z, derived from HR_ZONES."""
    n = len(HR_ZONES)
    if z < 1 or z > n:
        return ''
    if z == 1:
        return '<%d' % HR_ZONES[0]
    if z == n:
        return '>=%d' % HR_ZONES[n-2]
    return '%d-%d' % (HR_ZONES[z-2], HR_ZONES[z-1]-1)

def paceZoneRange(p):
    """Range label (min/km) for pace zone p, derived from PACE_ZONES."""
    n = len(PACE_ZONES)
    if p < 1 or p > n:
        return ''
    if p == 1:
        return '>=%s' % formatPace(PACE_ZONES[0])
    if p == n:
        return '<%s' % formatPace(PACE_ZONES[n-2])
    return '%s-%s' % (formatPace(PACE_ZONES[p-1]), formatPace(PACE_ZONES[p-2]-1))

def zoneLabel(dist):
    total = sum(dist)
    names = ['Z1','Z2','Z3','Z4','Z5']
    colors = ['#0d0dde', '#12de2d', '#ede905', '#ed7905', '#ed2005']
    rows = []
    for i in range(5):
        pct = round(dist[i]/total*100) if total > 0 else 0
        rows.append('<b style="color:%s;font-size:10px;">%s%s%s%%</b>' % (colors[i], names[i], spacefill(str(round(dist[i],1)),7), spacefill(str(pct),7)))
    rows.append('<b style="color:#000000;font-size:10px;">D&nbsp;%s%s%%</b>' % (spacefill(str(round(total,1)),7), spacefill(str(100),7)))
    return '<br>'.join(rows)

def plotZones(canvas, values, colors, title, labels):
    """Draw a dark-themed bar chart of zone time (seconds)."""
    fig = canvas.figure
    fig.clear()
    fig.patch.set_facecolor(PLOT_BG)
    ax = fig.add_subplot(111)
    ax.set_facecolor(PLOT_BG)
    ax.bar(range(len(values)), values, color=colors, width=0.72, edgecolor='none', zorder=3)
    ax.set_xticks(range(len(values)))
    ax.set_xticklabels(labels, color=DARK_MUTED, fontsize=9)
    ax.set_ylabel('time (s)', color=DARK_MUTED, fontsize=9)
    ax.set_title(title, color=DARK_TEXT, fontsize=12, fontweight='bold', pad=10)
    ax.grid(axis='y', color=PLOT_GRID, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    ax.tick_params(colors=DARK_MUTED, labelsize=9)
    for spine in ax.spines.values():
        spine.set_color(PLOT_GRID)
    fig.tight_layout(pad=1.4)
    canvas.draw()

#----- GUI -----

# dark palette shared by Qt widgets and matplotlib figures
DARK_BG = '#12141a'
DARK_SURFACE = '#1a1e28'
DARK_SURFACE_ALT = '#232838'
DARK_BORDER = '#2b3140'
DARK_TEXT = '#e6e9f0'
DARK_MUTED = '#98a2b3'
DARK_ACCENT = '#6c8cff'
PLOT_BG = '#141821'
PLOT_GRID = '#2b3140'

DARK_STYLESHEET = """
QWidget {
    background-color: #12141a;
    color: #e6e9f0;
    font-family: "Segoe UI";
    font-size: 10pt;
}
QMainWindow { background: #12141a; }
QToolBar {
    background: #171a22;
    border: none;
    border-bottom: 1px solid #2b3140;
    padding: 6px 10px;
    spacing: 4px;
}
QToolButton {
    background: transparent;
    color: #aeb7c8;
    border: none;
    border-radius: 6px;
    padding: 7px 12px;
    font-weight: 600;
}
QToolButton:hover { background: #232838; color: #ffffff; }
QToolButton:pressed { background: #2f3a52; color: #ffffff; }
QTabWidget::pane {
    border: 1px solid #2b3140;
    border-radius: 10px;
    background: #12141a;
    top: -1px;
}
QTabBar::tab {
    background: #181c26;
    color: #98a2b3;
    border: 1px solid #2b3140;
    border-bottom: none;
    padding: 8px 20px;
    margin-right: 2px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}
QTabBar::tab:hover { background: #202636; color: #e6e9f0; }
QTabBar::tab:selected {
    background: #232f48;
    color: #ffffff;
    border-color: #3a4b70;
}
QPushButton {
    background: #232838;
    color: #e6e9f0;
    border: 1px solid #333b4f;
    border-radius: 6px;
    padding: 5px 10px;
}
QPushButton:hover { background: #2b3245; border-color: #46536f; }
QPushButton:pressed { background: #33405a; }
QPushButton:disabled { color: #5b6475; background: #1a1e28; }
QPushButton#navButton {
    font-size: 18px;
    font-weight: 700;
    padding: 0;
    background: #1f2430;
}
QPushButton#navButton:hover { background: #2b3245; }
QLineEdit {
    background: #1a1e28;
    color: #e6e9f0;
    border: 1px solid #333b4f;
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: #3b5bdb;
}
QLineEdit:focus { border-color: #6c8cff; }
QScrollArea { border: none; background: #12141a; }
QScrollArea > QWidget > QWidget { background: #12141a; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar::handle:vertical { background: #333b4f; min-height: 30px; border-radius: 5px; }
QScrollBar::handle:vertical:hover { background: #46536f; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar:horizontal { background: transparent; height: 12px; }
QScrollBar::handle:horizontal { background: #333b4f; min-width: 30px; border-radius: 5px; }
QLabel { background: transparent; }
QLabel#monthLabel {
    font-size: 17px;
    font-weight: 700;
    color: #f2f5ff;
    letter-spacing: 1px;
}
QLabel#infoCard {
    background: #1a1e28;
    border: 1px solid #2b3140;
    border-radius: 10px;
    padding: 14px;
}
QWidget#dayCell {
    background: #171b24;
    border: 1px solid #252b39;
    border-radius: 8px;
}
QWidget#dayCellToday {
    background: #1a2133;
    border: 1px solid #6c8cff;
}
QToolTip { background: #232838; color: #e6e9f0; border: 1px solid #3a4358; padding: 4px; }
QMessageBox, QDialog { background: #171a22; }
QDialogButtonBox QPushButton { min-width: 80px; }
"""

def applyDarkTheme(app):
    """Apply the Fusion-based dark palette and stylesheet."""
    app.setStyle('Fusion')
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(DARK_BG))
    palette.setColor(QPalette.WindowText, QColor(DARK_TEXT))
    palette.setColor(QPalette.Base, QColor(DARK_SURFACE))
    palette.setColor(QPalette.AlternateBase, QColor(DARK_SURFACE_ALT))
    palette.setColor(QPalette.ToolTipBase, QColor(DARK_SURFACE_ALT))
    palette.setColor(QPalette.ToolTipText, QColor(DARK_TEXT))
    palette.setColor(QPalette.Text, QColor(DARK_TEXT))
    palette.setColor(QPalette.Button, QColor(DARK_SURFACE_ALT))
    palette.setColor(QPalette.ButtonText, QColor(DARK_TEXT))
    palette.setColor(QPalette.BrightText, QColor('#ffffff'))
    palette.setColor(QPalette.Highlight, QColor(DARK_ACCENT))
    palette.setColor(QPalette.HighlightedText, QColor('#ffffff'))
    palette.setColor(QPalette.Link, QColor('#8aa6ff'))
    palette.setColor(QPalette.LinkVisited, QColor('#b18cff'))
    palette.setColor(QPalette.Disabled, QPalette.Text, QColor('#5b6475'))
    palette.setColor(QPalette.Disabled, QPalette.ButtonText, QColor('#5b6475'))
    app.setPalette(palette)
    app.setStyleSheet(DARK_STYLESHEET)

def contrastText(hexColor):
    """Return black or white text for a background colour."""
    value = hexColor.lstrip('#')
    if len(value) != 6:
        return '#ffffff'
    r, g, b = (int(value[i:i+2], 16) for i in (0, 2, 4))
    luminance = (0.299*r + 0.587*g + 0.114*b) / 255.0
    return '#0b0d12' if luminance > 0.6 else '#ffffff'

def popUp(text):
    """Show a message box with (HTML) text; links open in the default browser."""
    dlg = QDialog()
    dlg.setWindowTitle('Info')
    layout = QVBoxLayout(dlg)
    label = QLabel(text)
    label.setOpenExternalLinks(True)
    label.setTextFormat(Qt.RichText)
    label.setWordWrap(True)
    layout.addWidget(label)
    ok = QPushButton('OK')
    ok.clicked.connect(dlg.accept)
    layout.addWidget(ok)
    dlg.exec_()

class ZonesDialog(QDialog):
    """Simple form dialog to edit a list of numeric zone boundaries."""

    def __init__(self, title, labels, values, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.boxes = []
        form = QFormLayout(self)
        for label, val in zip(labels, values):
            box = QLineEdit(str(val))
            self.boxes.append(box)
            form.addRow(label, box)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def getValues(self):
        return [box.text() for box in self.boxes]

### main window
class MyApp(QMainWindow):
    def __init__(self):
        super().__init__()
        applyDarkTheme(QApplication.instance())

#        cmap = LinearColormap(colors=['red','yellow','green','blue'],vmin=0,vmax=1)
        # set global effort ranges
        # easy , steady , M , HM , threshold , 10k , 5k , 3k
        pace = [5*60+00, 4*60+30, 4*60+00, 3*60+50, 3*60+45, 3*60+40, 3*60+30, 3*60+20, 3*60+10]
#        pace_colors = cmap(np.linspace(0,1,len(pace)))
        # zone 1-5
        hr = [135, 155, 175, 190, 200]
#        hr_colors = cmap(np.linspace(0,1,len(hr)))

        if useStravaApi:
            self.strava = StravaApi()
        
        #create main window
        self.setWindowTitle('Training Analysis')
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.resize(min(1500, int(area.width()*0.92)), min(980, int(area.height()*0.92)))
            self.move(area.center() - self.rect().center())
        self.Toolbar()
        self.tabs = MyTabWidget(self)
        self.setCentralWidget(self.tabs)
        self.show()

    def Toolbar(self):
        self.toolbar = self.addToolBar('myToolbar')

        refresh_data = QAction('refresh data', self)
        refresh_data.triggered.connect(self.refreshData)
        self.toolbar.addAction(refresh_data)

        refresh_zones = QAction('set hr zones', self)
        refresh_zones.triggered.connect(self.setHrZones)
        self.toolbar.addAction(refresh_zones)

        refresh_zones = QAction('set pace zones', self)
        refresh_zones.triggered.connect(self.setPaceZones)
        self.toolbar.addAction(refresh_zones)

        download_data = QAction('download data', self)
        download_data.triggered.connect(self.downloadData)
        self.toolbar.addAction(download_data)

        refresh_data = QAction('download segments', self)
        if useStravaApi:
            refresh_data.triggered.connect(self.strava.refreshSegments)
        else:
            refresh_data.triggered.connect(lambda: popUp("get data from <a href=\"https://www.strava.com/athlete/download_my_account\">Strava</a>"))
        self.toolbar.addAction(refresh_data)
        ### TODO: add progress bar

        exitAct = QAction('exit', self)
        exitAct.triggered.connect(qApp.quit)
        self.toolbar.addAction(exitAct)

    def downloadData(self):
        """Fetch all activities (and their GPX files) from Strava, then refresh the views."""
        if not useStravaApi:
            popUp("get data from <a href=\"https://www.strava.com/athlete/download_my_account\">Strava</a>")
            return
        try:
            self.strava.refreshData()
        except Exception as e:
            QMessageBox.warning(self, 'Download failed', str(e))
        # even a partial download may have updated the local activity list
        self.tabs.refreshData()

    def refreshData(self):
        """Reload the locally stored activity list and refresh all views."""
        self.tabs.refreshData()

    def setHrZones(self):
        labels = ['Z%d max (bpm)' % i for i in range(1, 6)]
        dlg = ZonesDialog('HR zones', labels, HR_ZONES, self)
        if dlg.exec_() == QDialog.Accepted:
            try:
                vals = [int(t) for t in dlg.getValues()]
            except ValueError:
                QMessageBox.warning(self, 'Invalid input', 'Enter integer bpm values.')
                return
            if len(vals) != len(HR_ZONES) or any(v <= 0 for v in vals):
                QMessageBox.warning(self, 'Invalid input', 'Enter positive integer bpm values.')
                return
            HR_ZONES[:] = vals
            saveZonesConfig()
            self.refreshAfterZoneChange()

    def setPaceZones(self):
        labels = ['P%d (min/km)' % i for i in range(1, 10)]
        shown = [formatPace(p) for p in PACE_ZONES]
        dlg = ZonesDialog('Pace zones', labels, shown, self)
        if dlg.exec_() == QDialog.Accepted:
            try:
                vals = [parsePace(t) for t in dlg.getValues()]
            except ValueError:
                QMessageBox.warning(self, 'Invalid input', 'Enter pace like 5:00 or 300 (sec/km).')
                return
            if len(vals) != len(PACE_ZONES) or any(v <= 0 for v in vals):
                QMessageBox.warning(self, 'Invalid input', 'Enter valid positive paces.')
                return
            PACE_ZONES[:] = vals
            saveZonesConfig()
            self.refreshAfterZoneChange()

    def refreshAfterZoneChange(self):
        """Rebuild caches and all UI views after the zones changed."""
        invalidateZoneCache()
        self.tabs.calendar.writeDays()
        self.tabs.summaryCalendar.writeDays()
        self.tabs.updateDataPanel(self.tabs.activityID)

def emptyPreviewData():
    dtypes = {'time':'datetime64[ns]','id':'int64','name':object,'type':object,'gear_id':object,
              'distance':'float64','moving_time':'float64','elapsed_time':'float64',
              'total_elevation_gain':'float64','elev_high':'float64','elev_low':'float64',
              'workout_type':'float64','average_heartrate':'float64','average_cadence':'float64','average_speed':'float64'}
    return pd.DataFrame({c: pd.Series(dtype=d) for c, d in dtypes.items()})

DATA_COLUMNS = ["distance","moving_time","elapsed_time","total_elevation_gain","elev_high",
                "elev_low","workout_type","average_heartrate","average_cadence","average_speed"]

def normalizePreviewData(previewData):
    """Coerce the activity list into the types used by the calendar and panels."""
    # the timestamps may end up in an unnamed index column if StravaParser writes them there
    if 'Unnamed: 0' in previewData.columns:
        if 'time' not in previewData.columns:
            previewData['time'] = previewData['Unnamed: 0']
        previewData = previewData.drop(columns=['Unnamed: 0'])
    # ISO8601 accepts both naive ('2021-01-25 10:31:17') and tz-aware
    # ('2021-01-25 10:31:17+00:00') timestamps written by StravaParser
    previewData['time'] = pd.to_datetime(previewData['time'], format='ISO8601', utc=True).dt.tz_localize(None)
    previewData['id'] = previewData['id'].astype(int)
    previewData['name'] = previewData['name'].convert_dtypes()
    previewData['type'] = previewData['type'].convert_dtypes()
    previewData['gear_id'] = previewData['gear_id'].convert_dtypes()
    for col in DATA_COLUMNS:
        previewData[col] = previewData[col].astype(float)
    return previewData

def previewDataIDs(previewData):
    """Activity IDs as strings so they can be compared with GPX file stems."""
    if previewData.empty or 'id' not in previewData.columns:
        return set()
    try:
        return set(previewData['id'].astype('int64').astype(str))
    except Exception:
        return set()

def localActivityStems():
    """File names (without extension) of all locally stored activities."""
    stems = {p.stem for p in DATA_DIR.glob('*.gpx')}
    stems |= {p.stem for p in DATA_DIR.glob('*.fit')}
    return stems

def exportFileStem(filename):
    """'activities/12345.fit.gz' -> '12345'."""
    name = str(filename).replace('\\', '/').rsplit('/', 1)[-1]
    if name.lower().endswith('.gz'):
        name = name[:-3]
    return Path(name).stem

def numericValue(row, column):
    try:
        value = row[column]
        if pd.isna(value):
            return np.nan
        return float(value)
    except Exception:
        return np.nan

def importExportActivities(previewData):
    """Add activities listed in a Strava export archive's activities.csv.

    A Strava export stores rich metadata (name, date, distance, ...) for every
    activity.  Using it avoids parsing thousands of GPX tracks just to fill the
    calendar.  Only files that are actually present locally are imported.
    """
    missing = localActivityStems() - previewDataIDs(previewData)
    if not missing:
        return previewData, False

    rows = []
    for archive in sorted(DATA_DIR.glob('*.zip')):
        try:
            with zipfile.ZipFile(archive) as zf:
                if 'activities.csv' not in zf.namelist():
                    continue
                export = pd.read_csv(io.BytesIO(zf.read('activities.csv')))
        except Exception:
            continue
        if 'Filename' not in export.columns:
            continue

        export = export.copy()
        export['_stem'] = export['Filename'].map(exportFileStem)
        if 'Activity Date' in export.columns:
            export['_time'] = pd.to_datetime(
                export['Activity Date'], format='%b %d, %Y, %I:%M:%S %p', errors='coerce')
        else:
            export['_time'] = pd.NaT

        for _, row in export[export['_stem'].isin(missing)].iterrows():
            stem = row['_stem']
            when = row['_time']
            if pd.isna(when):
                continue
            try:
                activityID = int(stem)
            except (TypeError, ValueError):
                continue

            distance = numericValue(row, 'Distance.1')
            if pd.isna(distance):
                distance = numericValue(row, 'Distance') * 1000.0
            elapsed = numericValue(row, 'Elapsed Time.1')
            if pd.isna(elapsed):
                elapsed = numericValue(row, 'Elapsed Time')
            moving = numericValue(row, 'Moving Time')
            if pd.isna(moving):
                moving = elapsed
            gear = row.get('Activity Gear', np.nan)
            name = row.get('Activity Name', stem)
            sport = row.get('Activity Type', '')

            rows.append({
                'time': when,
                'id': activityID,
                'name': stem if pd.isna(name) else str(name),
                'distance': distance,
                'moving_time': moving,
                'elapsed_time': elapsed,
                'total_elevation_gain': numericValue(row, 'Elevation Gain'),
                'elev_high': numericValue(row, 'Elevation High'),
                'elev_low': numericValue(row, 'Elevation Low'),
                'type': '' if pd.isna(sport) else str(sport),
                'workout_type': np.nan,
                'average_heartrate': numericValue(row, 'Average Heart Rate'),
                'average_cadence': numericValue(row, 'Average Cadence'),
                'average_speed': numericValue(row, 'Average Speed'),
                'gear_id': np.nan if pd.isna(gear) else str(gear),
            })
            missing.discard(stem)
        if not missing:
            break

    if not rows:
        return previewData, False
    newRows = pd.DataFrame(rows)
    if previewData.empty:
        merged = newRows
    else:
        merged = pd.concat([previewData, newRows], ignore_index=True)
    return merged, True

# --- fast GPX metadata scan (fallback for GPX files not covered by an export) ---
GPX_TAG_PREFIX = rb'(?:[A-Za-z_][\w.-]*:)?'
GPX_SEGMENT_RE = re.compile(
    rb'<' + GPX_TAG_PREFIX + rb'trkseg\b[^>]*>(.*?)</' + GPX_TAG_PREFIX + rb'trkseg>', re.S)
GPX_TRKPT_RE = re.compile(
    rb'<' + GPX_TAG_PREFIX + rb'trkpt\b([^>]*)>(.*?)</' + GPX_TAG_PREFIX + rb'trkpt>', re.S)
GPX_LAT_RE = re.compile(rb'\blat\s*=\s*["\']([^"\']+)["\']')
GPX_LON_RE = re.compile(rb'\blon\s*=\s*["\']([^"\']+)["\']')
GPX_ELE_RE = re.compile(rb'<' + GPX_TAG_PREFIX + rb'ele\b[^>]*>\s*([^<]+?)\s*<', re.S)
GPX_TIME_RE = re.compile(rb'<' + GPX_TAG_PREFIX + rb'time\b[^>]*>\s*([^<]+?)\s*<', re.S)
GPX_HR_RE = re.compile(rb'<' + GPX_TAG_PREFIX + rb'hr\b[^>]*>\s*([^<]+?)\s*<', re.S)
GPX_CAD_RE = re.compile(rb'<' + GPX_TAG_PREFIX + rb'cad\b[^>]*>\s*([^<]+?)\s*<', re.S)

def gpxTagText(data, tag):
    pattern = re.compile(rb'<' + GPX_TAG_PREFIX + tag + rb'\b[^>]*>\s*(.*?)\s*</' +
                         GPX_TAG_PREFIX + tag + rb'>', re.S)
    match = pattern.search(data)
    return html.unescape(match.group(1).decode('utf-8', 'replace')) if match else ''

def parseGPXTime(text):
    try:
        if isinstance(text, bytes):
            text = text.decode('utf-8', 'replace')
        return pd.to_datetime(text, format='ISO8601', utc=True).tz_localize(None)
    except Exception:
        return None

def scanGPXActivity(path):
    """Derive one activity-list row from a GPX file (no third-party parser)."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if len(data) < 32:
        return None

    segments = GPX_SEGMENT_RE.findall(data) or [data]
    latValues, lonValues, eleValues, hrValues, cadValues = [], [], [], [], []
    firstTime = lastTime = None
    distance = 0.0

    for segment in segments:
        segmentLats, segmentLons = [], []
        for match in GPX_TRKPT_RE.finditer(segment):
            attrs, body = match.group(1), match.group(2)
            latMatch, lonMatch = GPX_LAT_RE.search(attrs), GPX_LON_RE.search(attrs)
            if not latMatch or not lonMatch:
                continue
            try:
                lat = float(latMatch.group(1))
                lon = float(lonMatch.group(1))
            except ValueError:
                continue
            segmentLats.append(lat)
            segmentLons.append(lon)
            latValues.append(lat)
            lonValues.append(lon)

            eleMatch = GPX_ELE_RE.search(body)
            if eleMatch:
                try:
                    eleValues.append(float(eleMatch.group(1)))
                except ValueError:
                    pass
            timeMatch = GPX_TIME_RE.search(body)
            if timeMatch:
                timeText = timeMatch.group(1)
                if firstTime is None:
                    firstTime = timeText
                lastTime = timeText
            hrMatch = GPX_HR_RE.search(body)
            if hrMatch:
                try:
                    hrValues.append(float(hrMatch.group(1)))
                except ValueError:
                    pass
            cadMatch = GPX_CAD_RE.search(body)
            if cadMatch:
                try:
                    cadValues.append(float(cadMatch.group(1)))
                except ValueError:
                    pass

        if len(segmentLats) > 1:
            lat = np.radians(np.asarray(segmentLats))
            lon = np.radians(np.asarray(segmentLons))
            dlat, dlon = np.diff(lat), np.diff(lon)
            a = np.sin(dlat/2)**2 + np.cos(lat[:-1])*np.cos(lat[1:])*np.sin(dlon/2)**2
            distance += float(np.sum(2*6371000.0*np.arcsin(np.sqrt(a))))

    if not latValues:
        return None
    start = parseGPXTime(firstTime) if firstTime is not None else None
    end = parseGPXTime(lastTime) if lastTime is not None else None
    if start is None:
        return None
    elapsed = max(0.0, (end - start).total_seconds()) if end is not None else 0.0

    elevationGain = 0.0
    elevHigh = elevLow = np.nan
    if eleValues:
        ele = np.asarray(eleValues)
        elevationGain = float(np.sum(np.maximum(np.diff(ele), 0.0)))
        elevHigh, elevLow = float(np.max(ele)), float(np.min(ele))

    headStart = len(data) - len(data.lstrip())
    trkMatch = re.search(rb'<' + GPX_TAG_PREFIX + rb'trk\b', data)
    if trkMatch:
        headStart = trkMatch.start()
    head = data[headStart:headStart + 8192]
    name = gpxTagText(head, rb'name')
    sport = gpxTagText(head, rb'type')

    return {
        'time': start,
        'id': int(path.stem),
        'name': name or path.stem,
        'distance': distance,
        'moving_time': elapsed,
        'elapsed_time': elapsed,
        'total_elevation_gain': elevationGain,
        'elev_high': elevHigh,
        'elev_low': elevLow,
        'type': sport,
        'workout_type': np.nan,
        'average_heartrate': float(np.mean(hrValues)) if hrValues else np.nan,
        'average_cadence': float(np.mean(cadValues)) if cadValues else np.nan,
        'average_speed': distance/elapsed if elapsed > 0 else np.nan,
        'gear_id': np.nan,
    }

def scanLocalGPXActivities(previewData, changedAfter=None):
    """Add GPX files that are not in the list yet.

    ``changedAfter`` (a file mtime) limits the scan to newly added/modified GPX
    files, keeping an explicit "refresh data" fast on large libraries.
    """
    known = previewDataIDs(previewData)
    rows = []
    for path in sorted(DATA_DIR.glob('*.gpx')):
        if path.stem in known:
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size < 32:
            continue
        if changedAfter is not None and stat.st_mtime <= changedAfter:
            continue
        try:
            row = scanGPXActivity(path)
        except Exception:
            row = None
        if row is not None:
            rows.append(row)
    return rows

def savePreviewData(previewData):
    try:
        previewData.to_csv(DATA_DIR / 'ActivityList.csv', encoding='utf-8')
    except Exception:
        pass

def loadPreviewData(updateList=False):
    """Read the activity list from ActivityList.csv.

    The CSV is the only source used while starting the app.  Expensive work
    (importing a Strava export and scanning GPX files) happens only when
    ``updateList`` is set, i.e. when the user presses "refresh data".
    """
    csvPath = DATA_DIR / 'ActivityList.csv'
    try:
        csvMtime = csvPath.stat().st_mtime
    except OSError:
        csvMtime = None

    try:
        previewData = pd.read_csv(csvPath)
    except Exception:
        previewData = emptyPreviewData()

    changed = False
    if updateList:
        previewData, changed = importExportActivities(previewData)

        # With no catalog at all we have to scan everything; otherwise only
        # look at GPX files newer than the saved list.
        changedAfter = csvMtime if (csvMtime is not None and not previewData.empty) else None
        rows = scanLocalGPXActivities(previewData, changedAfter)
        if rows:
            newRows = pd.DataFrame(rows)
            previewData = newRows if previewData.empty else pd.concat([previewData, newRows], ignore_index=True)
            changed = True

    try:
        previewData = normalizePreviewData(previewData)
    except Exception:
        previewData = emptyPreviewData()

    if not previewData.empty:
        before = len(previewData)
        previewData = previewData.drop_duplicates(subset=['id'], keep='last')
        if len(previewData) != before:
            changed = True

    if updateList and changed and not previewData.empty:
        savePreviewData(previewData)
    return previewData

# widget with tabs
class MyTabWidget(QTabWidget):

    def __init__(self, parent):
        super().__init__()

        #load the activity list from ActivityList.csv (fast startup)
        self.previewData = loadPreviewData()
        self.activityID = 'dummy'
        #self.pace_zones = pd.read_csv('./data/PaceZones.csv')
        #self.hearthrate_zones = pd.read_csv('./data/HearthrateZones.csv')
        if not self.previewData.empty:
            self.activityID = self.previewData['id'][0]
        
        #self.sortedData = 

        #setup tabs
        self.setTabsClosable(False)
        self.setMovable(False)

        #--- tab1 / Effort (calendar colored by zone) ---
        self.tab1 = QWidget()
        self.addTab(self.tab1,"Effort")
        self.tab1.setLayout(QVBoxLayout(self))

#        self.calendar = Calendar()
#        self.calendar.setGridVisible(True)
#        self.calendar.setSelectedDate(QDate.currentDate())

        self.calendar = myCalendar(self.previewData, self)
        
        #layout = QVBoxLayout()
        #self.setLayout(layout)
        self.tab1.layout().addWidget(self.calendar)

        #--- tab2 / Distance (calendar colored by sport + total distance plot) ---
        self.tab2 = QWidget()
        self.addTab(self.tab2,"Distance")
        self.tab2.setLayout(QVBoxLayout(self))

        self.summaryCalendar = myCalendar(self.previewData, self, colorBy='sport')
        self.tab2.layout().addWidget(self.summaryCalendar)

        self.summaryChart = detailed_summary(self.previewData)
        self.tab2.layout().addWidget(self.summaryChart)

        #--- tab3 / Map ---
        self.tab3 = QWidget()
        self.addTab(self.tab3,"Map")
        self.tab3.setLayout(QVBoxLayout(self))

        #layout = QVBoxLayout()
        #self.setLayout(layout)

        self.webView = QWebEngineView()
        self.tab3.layout().addWidget(self.webView)
        self.updateMap(self.activityID)

        #--- tab4 / Data (selected activity detail + zone plots) ---
        self.tab4 = QWidget()
        self.addTab(self.tab4, "Data")
        self.tab4.setLayout(QVBoxLayout(self))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self.tab4.layout().addWidget(scroll)

        container = QWidget()
        self.dataLayout = QVBoxLayout(container)
        scroll.setWidget(container)

        self.infoLabel = QLabel()
        self.infoLabel.setObjectName('infoCard')
        self.infoLabel.setTextFormat(Qt.RichText)
        self.infoLabel.setWordWrap(True)
        self.dataLayout.addWidget(self.infoLabel)

        self.pacePlot = FigureCanvasQTAgg(Figure(dpi=100, facecolor=PLOT_BG))
        self.dataLayout.addWidget(self.pacePlot)

        self.hrPlot = FigureCanvasQTAgg(Figure(dpi=100, facecolor=PLOT_BG))
        self.dataLayout.addWidget(self.hrPlot)

        self.dataLayout.addStretch()
        self.updateDataPanel(self.activityID)

        #self.currentChanged.connect(self.tabSelected)

    def activityRow(self, activityID):
        try:
            aid = int(activityID)
        except (TypeError, ValueError):
            return None
        match = self.previewData[self.previewData['id'] == aid]
        return match.iloc[0] if not match.empty else None

    def updateDataPanel(self, activityID):
        act = self.activityRow(activityID)
        if act is None:
            self.infoLabel.setText('<i>activity not found</i>')
            return
        aid = int(act['id'])
        speed_ms = float(act['average_speed']) if pd.notna(act['average_speed']) else 0.0
        hr = float(act['average_heartrate']) if pd.notna(act['average_heartrate']) else 0.0
        cad = float(act['average_cadence']) if pd.notna(act['average_cadence']) else 0.0
        pace = formatPace(1000.0/speed_ms) if speed_ms > 0 else 'n/a'

        muted = '<span style="color:%s;">%%s</span>' % DARK_MUTED
        lines = [
            '<div style="font-size:17px;font-weight:700;color:#f2f5ff;">%s</div>' % html.escape(str(act['name'])),
            '<div style="color:%s;font-weight:600;margin-bottom:8px;">%s &nbsp; %s</div>' % (
                DARK_ACCENT, html.escape(str(act['type'])), html.escape(str(act['time'])[:16])),
            (muted % 'Distance') + ': <b>%.2f km</b>' % (float(act['distance'])/1000.0),
            (muted % 'Moving time') + ': <b>%s</b>' % formatMinutes(float(act['moving_time'])),
            (muted % 'Elapsed time') + ': <b>%s</b>' % formatMinutes(float(act['elapsed_time'])),
            (muted % 'Avg speed') + ': <b>%.2f km/h</b>' % (speed_ms*3.6) if speed_ms > 0 else (muted % 'Avg speed') + ': n/a',
            (muted % 'Avg pace') + ': <b>%s /km</b>' % pace,
            (muted % 'Avg HR') + ': <b>%d bpm</b>' % hr if hr > 0 else (muted % 'Avg HR') + ': n/a',
            (muted % 'Avg cadence') + ': <b>%d</b>' % cad if cad > 0 else (muted % 'Avg cadence') + ': n/a',
            (muted % 'Elevation gain') + ': <b>%.0f m</b>' % float(act['total_elevation_gain']),
            (muted % 'Elevation high/low') + ': <b>%.0f / %.0f m</b>' % (float(act['elev_high']), float(act['elev_low'])),
        ]
        try:
            hrz, pz = computeActivityStats(aid)
            hrRanges = [hrZoneRange(i) + ' bpm' for i in range(1, 6)]
            paceRanges = [paceZoneRange(i) + '/km' for i in range(1, len(PACE_ZONES) + 1)]
            lines.append(zoneTableHTML('HR zones', 'Z', hrz, hrRanges))
            lines.append(zoneTableHTML('Pace zones', 'P', pz, paceRanges))
        except Exception:
            hrz = pz = None
        self.infoLabel.setText('<br>'.join(lines))

        if pz is not None:
            plotZones(self.pacePlot, pz, PACE_COLORS[:len(PACE_ZONES)],
                      'Pace zones (time)',
                      ['P%d\n%s/km' % (i+1, paceZoneRange(i+1)) for i in range(len(PACE_ZONES))])
        if hrz is not None:
            plotZones(self.hrPlot, hrz, [ZONE_COLORS[i] for i in range(1, 6)],
                      'HR zones (time)',
                      ['Z%d\n%s bpm' % (i, hrZoneRange(i)) for i in range(1, 6)])

    def updateMap(self, activityID):
        try:
            m = generateMap(activityID)
        except Exception:
            self.activityID = 'dummy'
            m = generateMap('dummy')
        data = io.BytesIO()
        m.save(data, close_file=False)
        self.webView.setHtml(data.getvalue().decode())

    def refreshSummaryChart(self):
        old = self.summaryChart
        self.summaryChart = detailed_summary(self.previewData)
        self.tab2.layout().replaceWidget(old, self.summaryChart)
        old.deleteLater()

    def refreshData(self):
        """Update the activity list (new GPX files/export) and refresh all views."""
        selected = self.activityID
        self.previewData = loadPreviewData(updateList=True)
        if self.previewData.empty:
            self.activityID = 'dummy'
        elif self.activityRow(selected) is not None:
            self.activityID = selected
        else:
            self.activityID = self.previewData['id'][0]
        for cal in (self.calendar, self.summaryCalendar):
            cal.setData(self.previewData)
        self.refreshSummaryChart()
        self.updateMap(self.activityID)
        self.updateDataPanel(self.activityID)

    def showActivity(self, activityID):
        self.activityID = activityID
        self.updateMap(activityID)
        self.updateDataPanel(activityID)
        self.setCurrentIndex(2)

    def tabSelected(self):
        print("Selected tab {0}".format(self.currentIndex()+1))

# popup for input
'''
class InputDialog(QDialog):
    def __init__(self,info,boxText):
        super().__init__()

        layout = QFormLayout(self)
        textField = QLabel(info)
        textField.setOpenExternalLinks(True)
        layout.addWidget(textField)

        self.boxes = []
        for text in boxText:
            box = QLineEdit(self)
            layout.addRow(text, box)
            self.boxes.append(box)

        buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self);
        layout.addWidget(buttonBox)

        buttonBox.accepted.connect(self.accept)
        buttonBox.rejected.connect(self.reject)

    def getInputs(self):
        inputs = []
        for box in self.boxes:
            inputs.append(box.text())
        return inputs
'''

# pyqt5 build in calendar
'''
colors = {
    'red':QColor(200, 0, 0)
}

#event = QDate(pd.Timestamp(previewdata['start_date_local'][i]))
events = [QDate(2023, 5, 4),QDate(2023, 5, 5)]

class Calendar(QCalendarWidget):

    def __init__(self):
        super().__init__()

    def paintCell(self, painter, rect, date):
        super().paintCell(painter, rect, date)
        painter.drawRect(rect)
        if date in events:
            painter.save()
            #painter.setBrush(colors['red'])
            #painter.drawEllipse(rect.topLeft() + QPoint(12, 7), 3, 3)
            painter.setPen(colors['red'])
            #painter.setFont(QFont('Decorative', 10))
            painter.drawText(rect, Qt.AlignTop, '6k:4-2-1')
            painter.restore()
'''

# calendar
class myCalendar(QWidget):

    def __init__(self, previewData, tabs, colorBy='zone'):
        super().__init__()
        self.previewData = previewData
        self.tabs = tabs
        self.colorBy = colorBy
        latest = self.previewData['time'].max()
        if pd.isna(latest):
            today = QDate.currentDate()
            self.year, self.month = today.year(), today.month()
        else:
            self.year = latest.year
            self.month = latest.month

        self.main_layout = QVBoxLayout(self)
        self.setLayout(self.main_layout)

        self.header = QHBoxLayout()
        self.prevBtn = QPushButton('‹')
        self.nextBtn = QPushButton('›')
        self.monthLabel = QLabel()
        self.monthLabel.setObjectName('monthLabel')
        self.monthLabel.setAlignment(Qt.AlignCenter)
        self.prevBtn.setObjectName('navButton')
        self.nextBtn.setObjectName('navButton')
        self.prevBtn.setFixedSize(36, 32)
        self.nextBtn.setFixedSize(36, 32)
        self.prevBtn.setCursor(Qt.PointingHandCursor)
        self.nextBtn.setCursor(Qt.PointingHandCursor)
        self.prevBtn.clicked.connect(self.prevMonth)
        self.nextBtn.clicked.connect(self.nextMonth)
        self.header.addWidget(self.prevBtn)
        self.header.addWidget(self.monthLabel, 1)
        self.header.addWidget(self.nextBtn)
        self.main_layout.addLayout(self.header)

        self.grid_layout = QGridLayout()
        self.main_layout.addLayout(self.grid_layout)
        self.writeDays()

    def prevMonth(self):
        self.month -= 1
        if self.month < 1:
            self.month = 12
            self.year -= 1
        self.writeDays()

    def nextMonth(self):
        self.month += 1
        if self.month > 12:
            self.month = 1
            self.year += 1
        self.writeDays()

    def setData(self, previewData):
        """Replace the activity list and jump to its most recent month."""
        self.previewData = previewData
        latest = self.previewData['time'].max()
        if pd.isna(latest):
            today = QDate.currentDate()
            self.year, self.month = today.year(), today.month()
        else:
            self.year = latest.year
            self.month = latest.month
        self.writeDays()

    def writeDays(self):
        if self.colorBy == 'zone':
            ensureMonthCached(self.previewData, self.year, self.month)
        while self.grid_layout.count():
            item = self.grid_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.monthLabel.setText(calendar.month_name[self.month] + ' ' + str(self.year))
        days = list(calendar.Calendar().monthdatescalendar(self.year, self.month))

        for weekdays in range(8):
            for weeks in range(len(days)):
                if weekdays<7:
                    field = self.dayCell(days[weeks][weekdays], self.month)
                else:
                    weekActs = self.weekActivities(days[weeks])
                    if self.colorBy == 'sport':
                        dist = sportDistances(weekActs)
                        sports = list(dist.keys())
                        sizes = [dist[s] for s in sports]
                        colors = [SPORT_COLORS.get(s, '#888888') for s in sports]
                        suffixes = ['{:.1f}km'.format(d) if d < 10 else '{:.0f}km'.format(d) for d in sizes]
                        totalKm = sum(sizes)
                        total = 'Total {:.0f}km'.format(totalKm) if totalKm >= 10 else 'Total {:.1f}km'.format(totalKm)
                        field = short_summary(sizes, colors, sports, suffixes, total)
                    else:
                        zoneTimesList = zoneTimes(weekActs)
                        totalSec = sum(zoneTimesList)
                        field = short_summary(
                            zoneDistances(weekActs),
                            [ZONE_COLORS[i] for i in range(1, 6)],
                            ['Z1', 'Z2', 'Z3', 'Z4', 'Z5'],
                            [formatMinutes(t) for t in zoneTimesList],
                            'Total ' + formatMinutes(totalSec))
                field.setMinimumSize(140, 140)
                self.grid_layout.addWidget(field, weeks, weekdays);#nDay//7, nDay%7)
        for weekdays in range(8):
            self.grid_layout.setColumnStretch(weekdays, 1)
        for weeks in range(len(days)):
            self.grid_layout.setRowStretch(weeks, 1)
        return None

    def weekActivities(self, weekDates):
        dates = set(d for d in weekDates)
        return self.previewData[self.previewData['time'].dt.date.isin(dates)]

    def dayCell(self, date, month):
        container = QWidget()
        container.setObjectName('dayCellToday' if date == QDate.currentDate() else 'dayCell')
        container.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(5, 4, 5, 5)
        layout.setSpacing(3)

        label = QLabel(str(date.day))
        color = DARK_ACCENT if date.month == month else DARK_MUTED
        weight = '700' if date == QDate.currentDate() else '600'
        label.setStyleSheet('color:%s; font-weight:%s; font-size:10pt; background:transparent;' % (color, weight))
        layout.addWidget(label)

        dayActivities = self.previewData[self.previewData['time'].dt.date == date]
        for _, act in dayActivities.iterrows():
            aid = int(act['id'])
            if self.colorBy == 'sport':
                color = SPORT_COLORS.get(str(act['type']), '#7c8698')
                dist = float(act['distance'])/1000.0
                text = str(act['name']) + '  ' + ('{:.1f}km'.format(dist) if dist < 10 else '{:.0f}km'.format(dist))
            else:
                zone = dominantZone(aid, monthKey(act['time']))
                color = ZONE_COLORS.get(zone, '#7c8698')
                zoneTime = activityZoneTimes(aid, monthKey(act['time']))
                if zoneTime is not None and 1 <= zone <= 5:
                    text = str(act['name']) + '  ' + formatMinutes(zoneTime[zone-1])
                else:
                    text = str(act['name'])
            btn = QPushButton(text)
            btn.setStyleSheet(
                'QPushButton { background-color:%s; color:%s; font-weight:600; '
                'border:none; border-radius:5px; padding:4px 7px; text-align:left; } '
                'QPushButton:hover { border:1px solid rgba(255,255,255,0.65); }'
                % (color, contrastText(color)))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked, aid=aid: self.tabs.showActivity(aid))
            layout.addWidget(btn)
        layout.addStretch()
        return container

# data visualization - calendar weekly summary
class short_summary(FigureCanvasQTAgg):
    def __init__(self, sizes, colors, labels, suffixes, total=None):
        fig = Figure(dpi=100, facecolor=PLOT_BG)
        fig.subplots_adjust(left=0.02, right=0.98, bottom=0.30, top=0.98)
        self.axes = fig.add_subplot(111)
        self.axes.set_facecolor(PLOT_BG)
        nonZero = [(s, c, l, suf) for s, c, l, suf in zip(sizes, colors, labels, suffixes) if s > 0]
        if not nonZero:
            nonZero = [(1.0, '#3a4152', '?', '')]
        self._total = total
        legendLabels = [l + ' ' + suf for _, _, l, suf in nonZero]
        self.wedges, _ = self.axes.pie(
            [s for s, _, _, _ in nonZero],
            colors=[c for _, c, _, _ in nonZero],
            labels=None,
            wedgeprops={'edgecolor': PLOT_BG, 'linewidth': 2})
        self.legend = self.axes.legend(labels=legendLabels, loc='lower center',
                                       bbox_to_anchor=(0.5, 0.06), borderaxespad=0.0,
                                       bbox_transform=fig.transFigure,
                                       handlelength=1, handletextpad=0.5, frameon=False)
        for text in self.legend.get_texts():
            text.set_color(DARK_TEXT)
        self.totalText = fig.text(0.5, 0.005, self._total if self._total else '',
                                  ha='center', va='bottom', fontweight='bold',
                                  color=DARK_TEXT)
        super().__init__(fig)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.updateFonts()

    def updateFonts(self):
        # pie fills the top of the canvas, legend text wraps below it; shrink
        # the font so the legend always fits inside the window
        if self.legend is None:
            return
        w, h = self.width(), self.height()
        base = max(10, int(min(w / 16, h / 12)))
        renderer = self.figure.canvas.get_renderer()
        size = base
        while size > 6:
            for t in self.legend.get_texts():
                t.set_fontsize(size)
            ext = self.legend.get_window_extent(renderer)
            if ext.x1 <= w * 0.98 and ext.y0 >= 0:
                break
            size -= 1
        for t in self.legend.get_texts():
            t.set_fontsize(size)
        if self.totalText is not None and self._total:
            self.totalText.set_fontsize(size + 2)
        self.draw_idle()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.updateFonts()

# data visualization - total distance by sport type
class detailed_summary(FigureCanvasQTAgg):
    def __init__(self, previewData):
        fig = Figure(dpi=100, facecolor=PLOT_BG)
        self.axes = fig.add_subplot(111)
        self.axes.set_facecolor(PLOT_BG)
        grouped = previewData.groupby('type')['distance'].sum()/1000.0
        sports = grouped.index.tolist()
        distances = grouped.values
        colors = [SPORT_COLORS.get(str(s), '#7c8698') for s in sports]
        self.axes.bar(range(len(sports)), distances, color=colors, width=0.65,
                      edgecolor='none', zorder=3)
        self.axes.set_xticks(range(len(sports)))
        self.axes.set_xticklabels(sports, rotation=30, ha='right',
                                  color=DARK_MUTED, fontsize=9)
        self.axes.set_ylabel('distance in kilometer', color=DARK_MUTED, fontsize=9)
        self.axes.set_title('Total distance by sport type', color=DARK_TEXT,
                            fontsize=12, fontweight='bold', pad=10)
        self.axes.grid(axis='y', color=PLOT_GRID, linewidth=0.8, zorder=0)
        self.axes.set_axisbelow(True)
        self.axes.tick_params(colors=DARK_MUTED, labelsize=9)
        for spine in self.axes.spines.values():
            spine.set_color(PLOT_GRID)
        fig.tight_layout(pad=1.4)
        super().__init__(fig)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

### app startup
if __name__ == '__main__':
    app = QApplication(sys.argv)
    applyDarkTheme(app)

    myApp = MyApp()

    try:
        sys.exit(app.exec_())
    except SystemExit:
        print('Closing Window...')