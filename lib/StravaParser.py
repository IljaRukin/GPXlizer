import numpy as np
import pandas as pd
import json
from os.path import exists
from os import mkdir
from bs4 import BeautifulSoup
import requests
import sys
from PyQt5.QtWidgets import QApplication, QWidget, QInputDialog, QDialog, QFormLayout, QLabel, QLineEdit, QDialogButtonBox
import polyline
import gpxpy
from datetime import datetime
from pathlib import Path

# resolve data files relative to the project root, not the current working directory
BASE_DIR = Path(__file__).resolve().parent.parent
CREDENTIALS_DIR = BASE_DIR / 'credentials'
DATA_DIR = BASE_DIR / 'data'
SEGMENTS_DIR = BASE_DIR / 'segments'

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



class StravaApi():
    def __init__(self):
        #setup access tokens (never prompt or download on startup)
        if not exists(CREDENTIALS_DIR):
            mkdir(CREDENTIALS_DIR)
        if exists(CREDENTIALS_DIR / 'Tokens.json'):
            self.loadTokens()
        else:
            self.Tokens = {}

    def loadTokens(self):
        with open(CREDENTIALS_DIR / 'Tokens.json', "r") as read_file:
            self.Tokens = json.load(read_file)
        return None

    def saveTokens(self):
        with open(CREDENTIALS_DIR / 'Tokens.json', "w") as write_file:
            json.dump(self.Tokens, write_file)
        return None

    def getTokens(self):
        self.Tokens = {
            'USERNAME':'',
            'PASSWORD':'',
            'CLIENT_ID':'',
            'CLIENT_SECRET':'',
            'ACCESS_TOKEN':'',
            'REFESH_TOKEN':''
        }
        dialog1 = InputDialog('please input your credentials for authentication and login',['USERNAME','PASSWORD','CLIENT_ID','CLIENT_SECRET'])
        if dialog1.exec():
            self.Tokens['USERNAME'],self.Tokens['PASSWORD'],self.Tokens['CLIENT_ID'],self.Tokens['CLIENT_SECRET'] = dialog1.getInputs()

        dialog2 = InputDialog('<a href="https://www.strava.com/oauth/authorize?client_id='+self.Tokens['CLIENT_ID']+'&redirect_uri=http://localhost&response_type=code&scope=activity:read_all">please click this text (link) to authenticate and enter the redirected url below</a>',['redirect url'])
        if dialog2.exec():
            r = dialog2.getInputs()[0]
        #r = 'http://localhost/?state=&code=45608b697e58b1855efde871f2fb35596ccde44d&scope=read,activity:read_all'
        start = r.find('code=')
        end = r.find('&',start)
        AUTHORIZATION_CODE = r[start+5:end]
        data2authorize = {
            'client_id':self.Tokens['CLIENT_ID'],
            'client_secret':self.Tokens['CLIENT_SECRET'],
            'code':AUTHORIZATION_CODE,
            'grant_type':'authorization_code'
        }
        r = requests.post('https://www.strava.com/oauth/token', data=data2authorize).json()
        self.Tokens['ACCESS_TOKEN'] = r['access_token']
        self.Tokens['REFESH_TOKEN'] = r['refresh_token']
        self.saveTokens()
        return None

    def refeshToken(self):
        data4refresh = {
            'client_id':self.Tokens['CLIENT_ID'],
            'client_secret':self.Tokens['CLIENT_SECRET'],
            'refresh_token':self.Tokens['REFESH_TOKEN'],
            'grant_type': 'refresh_token',
            'f': 'json'
        }
        r = requests.post('https://www.strava.com/oauth/token', data=data4refresh).json()
        self.Tokens['ACCESS_TOKEN'] = r['access_token']
        self.Tokens['REFESH_TOKEN'] = r['refresh_token']
        self.saveTokens()
        return None

    def refreshData(self):
        if not self.Tokens.get('ACCESS_TOKEN') or not self.Tokens.get('REFESH_TOKEN'):
            return None
        self.refeshToken()
        page = 0
        dataset = [0]
        metrics = {'time':'object','id':'int64','name':'object','distance':'float32','moving_time':'float32','elapsed_time':'float32','total_elevation_gain':'float32','elev_high':'float32','elev_low':'float32','type':'object','workout_type':'float32','average_heartrate':'float32','average_cadence':'float32','average_speed':'float32','gear_id':'object'}
        previewData = pd.DataFrame(np.empty((0,len(metrics))), columns=metrics)
        while(len(dataset)!=0):
            page += 1
            header = {'Authorization': 'Bearer ' + self.Tokens['ACCESS_TOKEN']}
            param = {'per_page': 200, 'page': page}
            dataset = requests.get('https://www.strava.com/api/v3/athlete/activities', headers=header, params=param).json()
            dataset = pd.DataFrame(dataset)
            if len(dataset)>0:
                usefulData = np.zeros((len(dataset),len(metrics)))
                #usefulData[:] = np.nan
                usefulData = pd.DataFrame(usefulData, columns=metrics)
                availableKeys = dataset.keys()
                for m in metrics.keys():
                    if m in availableKeys:
                        usefulData[m] = dataset[m]
                usefulData['time'] = pd.to_datetime(dataset['start_date_local'], format='%Y-%m-%dT%H:%M:%SZ')
                previewData = pd.concat([previewData,usefulData], axis=0)
        #cast data into right data types
        for m,d in zip(metrics.keys(),metrics.values()):
            previewData[m] = previewData[m].astype(d)
        #sort by time
        previewData = previewData.sort_values(by='time', ascending=False)
        previewData.to_csv(DATA_DIR / 'ActivityList.csv', encoding='utf-8')
        self.downloadAllGPX(previewData)
        return None

    def login2session(self):
        #login page
        self.session = requests.Session()
        self.session.headers.update({"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})

        #login
        login_html = self.session.get('https://www.strava.com/login').text
        soup = BeautifulSoup(login_html, 'lxml')
        header = soup.head
        csrf_param = header.find('meta', attrs={"name": "csrf-param"}).attrs['content']
        csrf_token = header.find('meta', attrs={"name": "csrf-token"}).attrs['content']
        csrf = {csrf_param: csrf_token}
        post_info = {
            "email": self.Tokens['USERNAME'],
            "password": self.Tokens['PASSWORD'],
            "remember_me": "on",
            **csrf
        }
        r = self.session.post('https://www.strava.com/session', allow_redirects=False, data=post_info)
        return None

    def downloadGPX(self,activityID):
        #r = self.session.get('https://www.strava.com/activities/'+activityID+'/export_original', stream=True, allow_redirects=False).text
        r = self.session.get('https://www.strava.com/activities/'+str(activityID)+'/export_gpx', stream=True, allow_redirects=False).text
        #clear file if gpx does not exist (r is html file in this case)
        if r[:12]=='<html><body>':
            r = ' '
        #save
        with open(DATA_DIR / (str(activityID) + '.gpx'), "w") as f:
            f.write( r )
        return None

    def downloadAllGPX(self,previewData):
        self.login2session()
        for id in previewData['id']:
            if not exists(DATA_DIR / (str(id) + '.gpx')):
                self.downloadGPX(id)
        return None

    def refreshSegments(self):
        self.refeshToken()
        page = 0
        dataset = [0]
        metrics = {'id':'int64','name':'object','activity_type':'object','distance':'float32'}
        previewData = pd.DataFrame(np.empty((0,len(metrics))), columns=metrics)
        previewData.index.name = 'nr'
        while(len(dataset)!=0):
            page += 1
            header = {'Authorization': 'Bearer ' + self.Tokens['ACCESS_TOKEN']}
            param = {'per_page': 200, 'page': page}
            dataset = requests.get('https://www.strava.com/api/v3/segments/starred', headers=header, params=param).json()
            dataset = pd.DataFrame(dataset)
            if len(dataset)>0:
                usefulData = np.zeros((len(dataset),len(metrics)))
                #usefulData[:] = np.nan
                usefulData = pd.DataFrame(usefulData, columns=metrics)
                availableKeys = dataset.keys()
                for m in metrics.keys():
                    if m in availableKeys:
                        usefulData[m] = dataset[m]
                #usefulData.index = dataset['id']
                previewData = pd.concat([previewData,usefulData], axis=0)
        #cast data into right data types
        for m,d in zip(metrics.keys(),metrics.values()):
            previewData[m] = previewData[m].astype(d)
        previewData = previewData.sort_index(ascending=False)
        previewData.to_csv(SEGMENTS_DIR / 'SegmentList.csv', encoding='utf-8')
        self.downloadAllSegment(previewData)
        return None

    def downloadSegment(self,segmentID):
        header = {'Authorization': 'Bearer ' + self.Tokens['ACCESS_TOKEN']}
        data = requests.get('https://www.strava.com/api/v3/segments/'+str(segmentID), headers=header).json()
        
        # cr data
        distance = data['distance']
        kom = data['xoms']['kom']
        gpspath = polyline.decode(data['map']['polyline'])

        # create gpxpy instance
        gpx = gpxpy.gpx.GPX()
        gpx.creator = "Segmenta"

        # create track
        gpx_track = gpxpy.gpx.GPXTrack()
        gpx.tracks.append(gpx_track)
        gpx_track.name = data['name']
        gpx_track.type = data['activity_type']

        # create segment
        gpx_segment = gpxpy.gpx.GPXTrackSegment()
        gpx_track.segments.append(gpx_segment)

        seconds = 900000000+int(segmentID) #946681200
        for point in gpspath:
            lat, lon = point
            t =  datetime.fromtimestamp(seconds)#.isoformat() #+'Z'
            seconds += 20
            gpx_segment.points.append(gpxpy.gpx.GPXTrackPoint(lat, lon, time=t))

        with open(SEGMENTS_DIR / (str(segmentID) + '.gpx'), "w") as f:
            f.write( gpx.to_xml() )

        return None

    def downloadAllSegment(self,previewData):
        #self.login2session()
        for id in previewData['id']:
            if not exists(SEGMENTS_DIR / (str(id) + '.gpx')):
                self.downloadSegment(id)
        return None

    def listSegments(self):
        header = {'Authorization': 'Bearer ' + self.Tokens['ACCESS_TOKEN']}
        param = {'per_page': 200, 'page': 1}
        dataset = requests.get('https://www.strava.com/api/v3/segments/starred', headers=header, params=param).json()
        return dataset

    def loadSegment(self,segmentID):
        header = {'Authorization': 'Bearer ' + self.Tokens['ACCESS_TOKEN']}
        dataset = requests.get('https://www.strava.com/api/v3/segments/'+str(segmentID), headers=header).json()
        return dataset
