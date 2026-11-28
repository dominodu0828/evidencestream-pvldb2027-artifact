"""Freeze two predefined 32x32 windows from one public HLS tile. No resampling."""
import csv, datetime, hashlib, json, pathlib, sys, time, urllib.request
ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.deps'))
import rasterio
from rasterio.windows import Window
RUN=ROOT/'data'/('hls_l30_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
RUN.mkdir(parents=True)
requests=[]
def save(name,obj): (RUN/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def get(url,name,limit=40_000_000):
    start=time.perf_counter()
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'EvidenceStream-research/1.0'}),timeout=60) as r:
        b=r.read(limit+1)
        if len(b)>limit: raise RuntimeError('download budget exceeded')
        (RUN/name).write_bytes(b)
        # Do not persist ephemeral signed query parameters.
        requests.append(dict(url=url.split('?')[0],file=name,status=r.status,bytes=len(b),sha256=hashlib.sha256(b).hexdigest(),etag=r.headers.get('ETag'),seconds=time.perf_counter()-start))
        save('requests.json',requests)
        return b
try:
    collection=json.loads(get('https://planetarycomputer.microsoft.com/api/stac/v1/collections/hls2-l30','collection.json'))
    item_id='HLS.L30.T15TWE.2024179T165305.v2.0'
    item=json.loads(get('https://planetarycomputer.microsoft.com/api/stac/v1/collections/hls2-l30/items/'+item_id,'item.json'))
    get('https://hls.gsfc.nasa.gov/data-products/','hls_products.html')
    get('https://hls.gsfc.nasa.gov/algorithms/','hls_algorithms.html')
    try:
        get('https://www.usgs.gov/centers/eros/science/usgs-eros-archive-data-use-and-citation','license_usgs.html')
    except Exception as ex:
        save('license_html_failure.json',dict(error=str(ex)))
        get('https://d9-wret.s3.us-west-2.amazonaws.com/assets/palladium/production/s3fs-public/atoms/files/Data_Citation_022020.pdf','license_usgs.pdf')
    # SAS grants public read access; keep in memory only.
    with urllib.request.urlopen('https://planetarycomputer.microsoft.com/api/sas/v1/token/hls2euwest/hls2',timeout=30) as r:
        token=json.load(r)['token']
    for band in ['B04','Fmask']: get(item['assets'][band]['href']+'?'+token,band+'.source.tif')
    rows=[]; windows=[]
    # Chosen before inspecting pixel values. Two spatial patches, not independent datasets.
    with rasterio.open(RUN/'B04.source.tif') as red,rasterio.open(RUN/'Fmask.source.tif') as qa:
        assert red.crs==qa.crs and red.transform==qa.transform and red.shape==qa.shape
        for region,(row,col) in enumerate([(512,512),(1536,1024)]):
            w=Window(col,row,32,32); a=red.read(1,window=w); f=qa.read(1,window=w)
            for band,arr,src in [('B04',a,red),('Fmask',f,qa)]:
                profile=src.profile.copy(); profile.update(width=32,height=32,transform=src.window_transform(w),tiled=False)
                profile.pop('blockxsize',None); profile.pop('blockysize',None)
                with rasterio.open(RUN/f'patch{region}_{band}.tif','w',**profile) as dst: dst.write(arr,1)
            for y in range(32):
                for x in range(32):
                    value=int(a[y,x]); flag=int(f[y,x]); present=value!=red.nodata
                    accepted=flag!=255 and (flag & 30)==0 and (flag & 192)!=192
                    rows.append(dict(patch=region,row=row+y,col=col+x,cell=region*1024+y*32+x,bucket=0,
                                     red_dn=value,fmask=flag,present=int(present),accepted=int(accepted)))
            windows.append(dict(patch=region,row=row,col=col,height=32,width=32,crs=str(red.crs),transform=list(red.window_transform(w)),
                                red_nodata=red.nodata,qa_nodata=qa.nodata))
    with (RUN/'pixels.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    manifest=dict(status='ACQUIRED',schema='SEMANTICS_V1',item_id=item_id,product='HLSL30.002',doi='10.5067/HLS/HLSL30.002',
                  acquired_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),observation_time=item['properties']['datetime'],
                  source_collection_license=collection.get('license'),license_interpretation='STAC uses proprietary as a link placeholder; linked LP DAAC policy and USGS EROS policy permit reuse unless expressly restricted. No CC license asserted.',
                  license_url='https://www.usgs.gov/centers/eros/science/usgs-eros-archive-data-use-and-citation',
                  acknowledgement='Data distributed by NASA LP DAAC at USGS EROS; accessed via Microsoft Planetary Computer.',
                  qa_policy='accepted = Fmask != 255 AND bits 1,2,3,4 all zero AND aerosol bits 6,7 not both one; water allowed; bit 0 unused. present iff B04 != nodata.',
                  value_semantics='Exact B04 stored integer DN sum; scale 0.0001, no physical interpretation of spatial sum claimed.',
                  revisions='No real revisions acquired. Event ordering/retractions/claim flips/moves in experiments are synthetic.',
                  windows=windows,rows=len(rows),summary={str(i):dict(pixels=sum(r['patch']==i for r in rows),present=sum(r['present'] for r in rows if r['patch']==i),accepted=sum(r['accepted'] for r in rows if r['patch']==i),covered=sum(r['present']*r['accepted'] for r in rows if r['patch']==i)) for i in [0,1]},
                  versions=dict(python=sys.version,rasterio=rasterio.__version__,gdal=rasterio.__gdal_version__),
                  files={p.name:dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in RUN.iterdir() if p.is_file()},
                  command=[sys.executable,*sys.argv],exit_code=0)
    save('data_manifest.json',manifest)
    (ROOT/'data_manifest.json').write_text(json.dumps(dict(manifest_path=str(RUN/'data_manifest.json'),**manifest),ensure_ascii=False,indent=2),encoding='utf-8')
    print(RUN); print(json.dumps(manifest['summary']))
except Exception as e:
    save('failure.json',dict(error=str(e).split('?')[0],command=[sys.executable,*sys.argv],exit_code=1)); raise
