"""Sensor adapters. The owner of the sensor DB controls its durable change feed."""
import csv
import json
from urllib.parse import urlencode,urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        return None


class HttpCursorSource:
    """GET {url}?cursor=...&limit=N -> {items: [], next_cursor: str}."""
    def __init__(self,url,token):
        parsed=urlsplit(url)
        local=parsed.hostname in {'localhost','127.0.0.1','::1'}
        if ((parsed.scheme!='https' and not (local and parsed.scheme=='http')) or not parsed.hostname or
                parsed.username or parsed.password or parsed.query or parsed.fragment or not token):
            raise ValueError('Configure authenticated HTTPS feed with no query, fragment or URL credentials')
        self.url,self.token=url,token
        self.opener=build_opener(NoRedirect())

    def fetch(self,cursor,limit=100):
        query=urlencode({'cursor':cursor,'limit':limit})
        with self.opener.open(Request(f'{self.url}?{query}',headers={'Authorization':'Bearer '+self.token}),timeout=10) as res:
            body=res.read(1_000_001)
        if len(body)>1_000_000:
            raise ValueError('feed page too large')
        data=json.loads(body)
        if not isinstance(data.get('items'),list) or len(data['items'])>limit or not isinstance(data.get('next_cursor'),str):
            raise ValueError('invalid feed page')
        if data['items'] and data['next_cursor']==cursor:
            raise ValueError('non-advancing feed cursor')
        return data


def csv_readings(path):
    with open(path,encoding='utf-8-sig',newline='') as file:
        for line in csv.DictReader(file):
            values={p:float(line[p]) if line[p] else None for p in ('ph','temperature','turbidity','tds')}
            yield {'pool_id':line['pool_id'],'sensor_record_id':str(line['id']),
                   'reading':{'created_at':line['created_at'],**values}}
