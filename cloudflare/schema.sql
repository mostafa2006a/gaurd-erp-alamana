-- مخطط قاعدة D1 — مطابق لـ SCHEMA في server.py، مع جدول guard لمنع الكتابة فوق تعديل مستخدم آخر.
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL UNIQUE, role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, salt TEXT NOT NULL, hash TEXT NOT NULL, iter INTEGER NOT NULL, created_at TEXT, last_login TEXT, scope TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, uid TEXT NOT NULL, last REAL NOT NULL);
CREATE TABLE IF NOT EXISTS login_fails(ip TEXT NOT NULL, username TEXT NOT NULL, n INTEGER NOT NULL, until REAL NOT NULL, PRIMARY KEY(ip, username));
CREATE TABLE IF NOT EXISTS collections(name TEXT PRIMARY KEY, kind TEXT NOT NULL, pos INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS records(coll TEXT NOT NULL, k TEXT NOT NULL, pos INTEGER NOT NULL, data TEXT NOT NULL, h TEXT NOT NULL, PRIMARY KEY(coll, k));
CREATE INDEX IF NOT EXISTS records_order ON records(coll, pos);
CREATE TABLE IF NOT EXISTS guard(ok INTEGER NOT NULL CHECK(ok = 1));
INSERT OR IGNORE INTO meta(key, value) VALUES('rev', '0');
INSERT OR IGNORE INTO meta(key, value) VALUES('schema', '1');
