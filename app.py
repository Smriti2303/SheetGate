"""Spreadsheet preflight and reconciliation. Local demonstration, no writes to source files."""
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from common import ROOT, parse_table, read_upload, money, save_run, runs, get_run, csv_response, json_response, xlsx_response, MAX_ROWS
app=FastAPI(title='SheetGate',version='1.0.0')
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1','localhost','testserver'])
@app.middleware('http')
async def local_safety(request:Request,call_next):
    origin=request.headers.get('origin')
    if request.method not in {'GET','HEAD','OPTIONS'} and origin and origin != str(request.base_url).rstrip('/'):
        return JSONResponse({'detail':'Cross-origin requests are not permitted.'},status_code=403)
    content_length=request.headers.get('content-length','0')
    try:
        if int(content_length)>45*1024*1024:return JSONResponse({'detail':'Request exceeds 45 MB.'},status_code=413)
    except ValueError:return JSONResponse({'detail':'Invalid request size.'},status_code=400)
    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Cache-Control']='no-store'
    return response
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/')
def home(): return FileResponse(ROOT/'static/index.html')
@app.get('/api/health')
def health(): return {'status':'ok'}
@app.get('/api/demo')
def demo():
    doc=parse_table((ROOT/'examples/vendor_master.csv').read_bytes(),'vendor_master.csv')
    rules=[{'column':'Vendor ID','kind':'required'},{'column':'Vendor ID','kind':'unique'},{'column':'Vendor Name','kind':'required'},{'column':'Credit Limit','kind':'number'},{'column':'Credit Limit','kind':'min','value':'0'},{'column':'Email','kind':'email'},{'column':'Onboarded','kind':'date'}]
    return {'dataset':doc,'rules':rules,'baseline':['Vendor ID','Vendor Name','Credit Limit','Email','Onboarded','Region'],'total_column':'Credit Limit'}
@app.post('/api/upload')
async def upload(file:UploadFile=File(...)): return parse_table(await read_upload(file),file.filename or '')
def validate(data,rules,baseline,total_column,trim=True):
    headers=data.get('headers',[]); rows=data.get('rows',[])
    if not headers or len(headers)>150 or len(headers)!=len(set(headers)) or any(not isinstance(h,str) or not h for h in headers) or len(rows)>MAX_ROWS or len(rules)>100: raise HTTPException(400,'Invalid data or rule limits.')
    clean=[{**{'_row':r.get('_row',i+2)},**{h:str(r.get(h,'') if r.get(h) is not None else '') for h in headers}} for i,r in enumerate(rows)]
    trimmed=sum(v!=v.strip() for r in clean for h in headers for v in [r[h]]) if trim else 0
    if trim:
        for r in clean:
            for h in headers:r[h]=r[h].strip()
    schema={'missing':[h for h in baseline if h not in headers], 'added':[h for h in headers if baseline and h not in baseline]}
    allowed={'required','unique','number','min','max','email','date','one_of'}
    for rule in rules:
        if rule.get('kind') not in allowed or not isinstance(rule.get('column'),str) or rule['column'] not in headers:raise HTTPException(400,'Each rule needs a known column and supported type.')
        if rule['kind'] in {'min','max'} and money(rule.get('value')) is None:raise HTTPException(400,'Min/max require finite numeric limits.')
    duplicates={r['column']:Counter(x[r['column']] for x in clean if x[r['column']]) for r in rules if r['kind']=='unique'}
    rejected=[]; passed=[]; errors=[]; counts=Counter()
    for row in clean:
        row_errors=[]
        for h in headers:
            if row[h].startswith('='): row_errors.append((h,'formula','Formula not evaluated: provide a value.'))
        for rule in rules:
            h,k=rule['column'],rule['kind']; v=row[h]; message=''; n=money(v)
            if k=='required' and not v:message='Required value is missing.'
            elif k=='unique' and v and duplicates[h][v]>1:message='Duplicate value (all occurrences flagged).'
            elif k=='number' and v and n is None:message='Not a finite number.'
            elif k in {'min','max'} and v and n is None:message='Not a finite number.'
            elif k in {'min','max'} and v and n is not None:
                limit=money(rule['value'])
                if k=='min' and n<limit or k=='max' and n>limit:message=f'Value violates {k} {limit}.'
            elif k=='email' and v:
                import re
                if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',v):message='Invalid email format.'
            elif k=='date' and v:
                try:
                    if len(v)==10:date.fromisoformat(v)
                    elif 'T' in v:datetime.fromisoformat(v)
                    else:raise ValueError()
                except ValueError:message='Expected ISO date (YYYY-MM-DD).'
            elif k=='one_of' and v and v not in [x.strip() for x in str(rule.get('value','')).split('|')]:message='Value is outside the allowed list.'
            if message: row_errors.append((h,k,message))
        if row_errors:
            for h,k,m in row_errors:
                errors.append({'row':row['_row'],'column':h,'rule':k,'value':row[h],'message':m}); counts[k]+=1
            rejected.append({**row,'_errors':'; '.join(f'{h}: {m}' for h,k,m in row_errors)})
        else: passed.append(row)
    totals=None
    if total_column:
        if total_column not in headers:raise HTTPException(400,'Unknown reconciliation column.')
        def aggregate(rs):
            vals=[money(r[total_column]) for r in rs]
            return {'sum':str(sum((n for n in vals if n is not None),Decimal(0))),'numeric':sum(n is not None for n in vals),'non_numeric':sum(n is None for n in vals)}
        totals={'column':total_column,'input':aggregate(clean),'accepted':aggregate(passed),'rejected':aggregate(rejected)}
        totals['balanced']=money(totals['input']['sum'])==money(totals['accepted']['sum'])+money(totals['rejected']['sum'])
    return {'name':data.get('name','untitled'),'headers':headers,'total':len(clean),'accepted':len(passed),'rejected':len(rejected),'trimmed_cells':trimmed,'schema':schema,'errors':errors,'counts':dict(counts),'accepted_rows':passed,'rejected_rows':rejected,'totals':totals,'ready':not rejected and not schema['missing'],'rules':rules}
@app.post('/api/validate')
def run(payload:dict):
    r=validate(payload.get('dataset',{}),payload.get('rules',[]),payload.get('baseline',[]),payload.get('total_column',''),payload.get('trim',True))
    info=save_run({'file':r['name'],'accepted':r['accepted'],'rejected':r['rejected'],'ready':r['ready']},r)
    return {**r,**info}
@app.get('/api/history')
def history():return runs()
@app.get('/api/runs/{rid}/json')
def report(rid:str):return json_response(get_run(rid),'sheetgate_report.json')
@app.get('/api/runs/{rid}/csv')
def csv_export(rid:str):
    r=get_run(rid);return csv_response(r['accepted_rows'],r['headers'],'accepted_rows.csv')
@app.get('/api/runs/{rid}/xlsx')
def xlsx_export(rid:str):
    r=get_run(rid);return xlsx_response({'Accepted':(r['headers'],r['accepted_rows']),'Rejected':(['_row']+r['headers']+['_errors'],r['rejected_rows']),'Errors':(['row','column','rule','value','message'],r['errors'])},'sheetgate_review.xlsx')
