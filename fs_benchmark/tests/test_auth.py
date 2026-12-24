import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import app, create_user


class AuthTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        original = app.config.copy()
        self.addCleanup(app.config.update, original)
        app.config.update(TESTING=True, DATABASE=root / 'history.db', TEST_DATA=root / 'test_data')
        with sqlite3.connect(app.config['DATABASE']) as db:
            db.execute('CREATE TABLE experiments (id INTEGER PRIMARY KEY, created TEXT, data TEXT)')
            db.execute('INSERT INTO experiments VALUES (1, ?, ?)', ('legacy', json.dumps({'rows': []})))
        self.client = app.test_client()

    def csrf(self, client, page='/login'):
        self.assertEqual(client.get(page).status_code, 200)
        with client.session_transaction() as state:
            return state['csrf_token']

    def register(self, client, username):
        token = self.csrf(client, '/register')
        response = client.post('/register', data={
            'username': username, 'password': 'password123', 'csrf_token': token,
        })
        self.assertEqual(response.status_code, 302)

    def login(self, client, username):
        token = self.csrf(client)
        response = client.post('/login', data={
            'username': username, 'password': 'password123', 'csrf_token': token,
        })
        self.assertEqual(response.status_code, 302)
        return self.csrf(client, '/')

    def test_authentication_and_access(self):
        self.assertEqual(self.client.get('/').status_code, 302)
        for path in ['/api/history', '/api/history/1', '/api/export/1']:
            self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.post('/api/run', json={}).status_code, 401)
        self.register(self.client, 'alice')
        token = self.csrf(self.client)
        response = self.client.post('/login', data={
            'username': 'alice', 'password': 'wrong', 'csrf_token': token,
        })
        self.assertIn('Неверный логин или пароль', response.get_data(as_text=True))
        self.assertEqual(self.client.get('/api/history').status_code, 401)
        token = self.login(self.client, 'alice')
        self.assertEqual(self.client.get('/api/history').json, [])
        payload = dict(counts=[2], size=16, repeats=3, operations=['read'], layout='flat', series=2, warmups=1)
        self.assertEqual(self.client.post('/api/run', json=payload).status_code, 403)
        response = self.client.post('/api/run', json=payload, headers={'X-CSRF-Token': token})
        self.assertEqual(response.status_code, 200)
        experiment_id = response.json['id']
        self.assertEqual(self.client.get('/api/history').json[0]['id'], experiment_id)
        self.assertEqual(self.client.get(f'/api/history/{experiment_id}').status_code, 200)
        self.assertEqual(self.client.get(f'/api/export/{experiment_id}').status_code, 200)
        self.assertEqual(self.client.get('/api/history/1').status_code, 404)
        other = app.test_client()
        self.register(other, 'bob')
        self.login(other, 'bob')
        self.assertEqual(other.get('/api/history').json, [])
        self.assertEqual(other.get(f'/api/history/{experiment_id}').status_code, 404)
        self.assertEqual(other.get(f'/api/export/{experiment_id}').status_code, 404)
        create_user('admin', 'password123', 'admin')
        admin = app.test_client()
        self.login(admin, 'admin')
        self.assertEqual({row['id'] for row in admin.get('/api/history').json}, {1, experiment_id})
        self.assertEqual(admin.get('/api/export/1').status_code, 200)
        self.assertEqual(admin.get(f'/api/export/{experiment_id}').status_code, 200)
        self.assertEqual(self.client.post('/logout').status_code, 403)
        self.assertEqual(self.client.post('/logout', data={'csrf_token': token}).status_code, 302)
        self.assertEqual(self.client.get('/api/history').status_code, 401)
        with sqlite3.connect(app.config['DATABASE']) as db:
            stored_password, role = db.execute('SELECT password_hash, role FROM users WHERE username=?', ('alice',)).fetchone()
            self.assertNotEqual(stored_password, 'password123')
            self.assertEqual(role, 'user')


if __name__ == '__main__':
    unittest.main()
