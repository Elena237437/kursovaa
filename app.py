import csv, io, json, sqlite3, platform, threading
from pathlib import Path
from datetime import datetime
from flask import Flask, render_template, request, jsonify, Response
from benchmark import run, OPERATIONS
app=Flask(__name__); ROOT=Path(__file__).resolve().parent; DB=ROOT/'history.db'; lock=threading.Lock()
def connect():
    db=sqlite3.connect(DB); db.execute('CREATE TABLE IF NOT EXISTS experiments (id INTEGER PRIMARY KEY, created TEXT, data TEXT)'); return db
@app.get('/')
def index(): return render_template('index.html',operations=OPERATIONS)
@app.post('/api/run')
def execute():
    if not lock.acquire(False): return jsonify(error='Эксперимент уже выполняется'),409
    try:
        d=request.get_json(); counts=[int(x) for x in d['counts']]; size=int(d['size']); repeats=int(d['repeats']); ops=list(dict.fromkeys(d['operations'])); layout=d['layout']
        series=int(d.get('series',5)); warmups=int(d.get('warmups',10)); seed=int(d.get('seed',42))
        rows=run(counts,size,repeats,ops,layout,ROOT/'test_data',series,warmups,seed); data=dict(method=2,series=series,warmups=warmups,seed=seed,rows=rows,counts=counts,size=size,repeats=repeats,layout=layout,system=platform.platform(),created=datetime.now().isoformat(timespec='seconds'))
        with connect() as db: data['id']=db.execute('INSERT INTO experiments(created,data) VALUES (?,?)',(data['created'],json.dumps(data,ensure_ascii=False))).lastrowid
        return jsonify(data)
    except (ValueError,TypeError,KeyError,OSError) as e: return jsonify(error=str(e)),400
    finally: lock.release()
@app.get('/api/history')
def history():
    with connect() as db: return jsonify([dict(id=i,created=c) for i,c in db.execute('SELECT id,created FROM experiments ORDER BY id DESC')])
@app.get('/api/history/<int:i>')
def detail(i):
    with connect() as db: row=db.execute('SELECT data FROM experiments WHERE id=?',(i,)).fetchone()
    if not row: return jsonify(error='Не найдено'),404
    return jsonify(dict(json.loads(row[0]),id=i))
@app.get('/api/export/<int:i>')
def export(i):
    response=detail(i)
    if isinstance(response,tuple): return response
    out=io.StringIO(); fields=['count','operation','label','mean','median','minimum','maximum','std','ratio','series_mean','ci_low','ci_high','series_medians','samples']; w=csv.DictWriter(out,fieldnames=fields,delimiter=';'); w.writeheader(); w.writerows(response.get_json()['rows']); return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename=experiment_{i}.csv'})
if __name__=='__main__': app.run(host='127.0.0.1',port=5000,debug=False)
