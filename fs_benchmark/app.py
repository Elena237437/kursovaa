import csv
import io
import json
import os
import platform
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from functools import wraps
from pathlib import Path

import click
from flask import Flask, Response, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from benchmark import OPERATIONS, run

app = Flask(__name__)
ROOT = Path(__file__).resolve().parent
app.config.update(
    DATABASE=ROOT / 'history.db',
    TEST_DATA=ROOT / 'test_data',
    SECRET_KEY=os.environ.get('FS_BENCHMARK_SECRET_KEY') or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
)
lock = threading.Lock()


@contextmanager
def connect():
    db = sqlite3.connect(app.config['DATABASE'])
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys = ON')
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('user', 'admin'))
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS experiments (
                id INTEGER PRIMARY KEY, created TEXT, data TEXT,
                user_id INTEGER REFERENCES users(id)
            )''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(experiments)')}
            if 'user_id' not in columns:
                db.execute('ALTER TABLE experiments ADD COLUMN user_id INTEGER REFERENCES users(id)')
            db.execute('CREATE INDEX IF NOT EXISTS experiments_user_id ON experiments(user_id)')
        with db:
            yield db
    finally:
        db.close()


def create_user(username, password, role='user'):
    if not re.fullmatch(r'[A-Za-zА-Яа-яЁё0-9_]{3,32}', username):
        raise ValueError('Логин: от 3 до 32 букв, цифр или знаков подчёркивания')
    if not 8 <= len(password) <= 128:
        raise ValueError('Пароль должен содержать от 8 до 128 символов')
    password_hash = generate_password_hash(password)
    try:
        with connect() as db:
            db.execute('INSERT INTO users(username,password_hash,role) VALUES (?,?,?)',
                       (username, password_hash, role))
    except sqlite3.IntegrityError:
        raise ValueError('Этот логин уже занят') from None


@app.cli.command('create-admin')
@click.option('--username', prompt='Логин')
@click.password_option()
def create_admin(username, password):
    """Создать учётную запись администратора."""
    try:
        create_user(username, password, 'admin')
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo('Администратор создан')


@app.before_request
def load_user():
    g.user = None
    if session.get('user_id') is not None:
        with connect() as db:
            g.user = db.execute('SELECT id, username, role FROM users WHERE id=?',
                                (session['user_id'],)).fetchone()
        if g.user is None:
            session.clear()


def csrf_token():
    if 'csrf_token' not in session:
        session['csrf_token'] = secrets.token_urlsafe(32)
    return session['csrf_token']


app.jinja_env.globals['csrf_token'] = csrf_token


@app.before_request
def protect_post_requests():
    if request.method != 'POST':
        return
    supplied = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token', '')
    expected = session.get('csrf_token')
    if not expected or not secrets.compare_digest(expected.encode(), supplied.encode()):
        if request.path.startswith('/api/'):
            if g.user is None:
                return jsonify(error='Войдите в систему'), 401
            return jsonify(error='Недействительный токен запроса. Обновите страницу.'), 403
        return 'Недействительный токен запроса. Обновите страницу.', 403


def login_required(view):
    @wraps(view)
    def protected(*args, **kwargs):
        if g.user is None:
            if request.path.startswith('/api/'):
                return jsonify(error='Войдите в систему'), 401
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return protected


@app.after_request
def prevent_private_cache(response):
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/register', methods=['GET', 'POST'])
def register():
    if g.user is not None:
        return redirect(url_for('index'))
    error = None
    if request.method == 'POST':
        try:
            create_user(request.form.get('username', '').strip(), request.form.get('password', ''))
            return redirect(url_for('login', registered=1))
        except ValueError as exc:
            error = str(exc)
    return render_template('auth.html', registering=True, error=error)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if g.user is not None:
        return redirect(url_for('index'))
    error = None
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        with connect() as db:
            user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if user and len(password) <= 128 and check_password_hash(user['password_hash'], password):
            session.clear()
            session['user_id'] = user['id']
            return redirect(url_for('index'))
        error = 'Неверный логин или пароль'
    return render_template('auth.html', registering=False, error=error)


@app.post('/logout')
@login_required
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.get('/')
@login_required
def index():
    return render_template('index.html', operations=OPERATIONS)


@app.get('/about')
def about():
    return render_template('about.html')


@app.post('/api/run')
@login_required
def execute():
    if not lock.acquire(False):
        return jsonify(error='Эксперимент уже выполняется'), 409
    try:
        d = request.get_json()
        counts = [int(x) for x in d['counts']]
        size = int(d['size'])
        repeats = int(d['repeats'])
        ops = list(dict.fromkeys(d['operations']))
        layout = d['layout']
        series = int(d.get('series', 5))
        warmups = int(d.get('warmups', 10))
        seed = int(d.get('seed', 42))
        rows = run(counts, size, repeats, ops, layout, app.config['TEST_DATA'], series, warmups, seed)
        data = dict(method=2, series=series, warmups=warmups, seed=seed, rows=rows,
                    counts=counts, size=size, repeats=repeats, layout=layout,
                    system=platform.platform(), created=datetime.now().isoformat(timespec='seconds'))
        with connect() as db:
            data['id'] = db.execute('INSERT INTO experiments(created,data,user_id) VALUES (?,?,?)',
                                    (data['created'], json.dumps(data, ensure_ascii=False), g.user['id'])).lastrowid
        return jsonify(data)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        return jsonify(error=str(exc)), 400
    finally:
        lock.release()


@app.get('/api/history')
@login_required
def history():
    with connect() as db:
        if g.user['role'] == 'admin':
            rows = db.execute('SELECT id,created FROM experiments ORDER BY id DESC')
        else:
            rows = db.execute('SELECT id,created FROM experiments WHERE user_id=? ORDER BY id DESC',
                              (g.user['id'],))
        return jsonify([dict(row) for row in rows])


def find_experiment(i):
    with connect() as db:
        if g.user['role'] == 'admin':
            return db.execute('SELECT data FROM experiments WHERE id=?', (i,)).fetchone()
        return db.execute('SELECT data FROM experiments WHERE id=? AND user_id=?',
                          (i, g.user['id'])).fetchone()


@app.get('/api/history/<int:i>')
@login_required
def detail(i):
    row = find_experiment(i)
    if not row:
        return jsonify(error='Не найдено'), 404
    return jsonify(dict(json.loads(row['data']), id=i))


@app.get('/api/export/<int:i>')
@login_required
def export(i):
    row = find_experiment(i)
    if not row:
        return jsonify(error='Не найдено'), 404
    out = io.StringIO()
    fields = ['count', 'operation', 'label', 'mean', 'median', 'minimum', 'maximum', 'std',
              'ratio', 'series_mean', 'ci_low', 'ci_high', 'series_medians', 'samples']
    writer = csv.DictWriter(out, fieldnames=fields, delimiter=';')
    writer.writeheader()
    writer.writerows(json.loads(row['data'])['rows'])
    return Response('\ufeff' + out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=experiment_{i}.csv'})


if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=False)
