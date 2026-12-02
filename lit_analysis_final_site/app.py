from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from pathlib import Path

from flask import Flask, jsonify, render_template, request, abort

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "instance" / "literary.db"

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False

WORD_RE = re.compile(r"[А-Яа-яЁёA-Za-z]+(?:[-’'][А-Яа-яЁёA-Za-z]+)*")
STOPWORDS = set("и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас-нибудь. нет".split())


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def work_query(extra="", params=()):
    conn = db()
    sql = """
        SELECT w.*, a.name AS author,
               an.meaningful_words, an.frequency_json, an.pos_json
        FROM works w
        JOIN authors a ON a.id=w.author_id
        LEFT JOIN analyses an ON an.work_id=w.id
    """ + extra
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    return rows


def clean_words(text: str):
    return [w.lower().replace("ё", "е") for w in WORD_RE.findall(text)]


def fresh_analysis(text: str):
    words = clean_words(text)
    sentences = [s for s in re.split(r"[.!?]+", text) if s.strip()]
    freq = Counter(words)
    meaningful = [w for w in words if w not in STOPWORDS and len(w) > 2]
    return {
        "word_count": len(words),
        "unique_words": len(freq),
        "ttr": round(len(freq) / len(words), 4) if words else 0,
        "sentence_count": len(sentences),
        "avg_sentence_length": round(len(words) / len(sentences), 2) if sentences else 0,
        "meaningful_words": len(meaningful),
        "top_words": freq.most_common(30),
    }


@app.route("/")
def index():
    conn = db()
    stats = {
        "works": conn.execute("SELECT COUNT(*) FROM works").fetchone()[0],
        "authors": conn.execute("SELECT COUNT(*) FROM authors").fetchone()[0],
        "words": conn.execute("SELECT COALESCE(SUM(word_count),0) FROM works").fetchone()[0],
        "unique": conn.execute("SELECT COALESCE(SUM(unique_words),0) FROM works").fetchone()[0],
    }
    rows = conn.execute("""
        SELECT w.id,w.title,a.name AS author,w.word_count,w.unique_words,w.ttr
        FROM works w JOIN authors a ON a.id=w.author_id
        ORDER BY w.word_count DESC LIMIT 5
    """).fetchall()
    conn.close()
    return render_template("index.html", stats=stats, featured=rows)


@app.route("/catalog")
def catalog():
    q = request.args.get("q", "").strip()
    author = request.args.get("author", "").strip()
    conn = db()
    authors = conn.execute("SELECT id,name FROM authors ORDER BY name").fetchall()
    sql = """
      SELECT w.id,w.title,a.name AS author,w.word_count,w.unique_words,w.ttr,w.sentence_count,w.avg_sentence_length
      FROM works w JOIN authors a ON a.id=w.author_id WHERE 1=1
    """
    params = []
    if q:
        sql += " AND (w.title LIKE ? OR a.name LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    if author.isdigit():
        sql += " AND a.id=?"
        params.append(int(author))
    sql += " ORDER BY a.name, w.title"
    works = conn.execute(sql, params).fetchall()
    conn.close()
    return render_template("catalog.html", works=works, authors=authors, q=q, selected_author=author)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/authors")
def authors_page():
    conn = db()
    authors = conn.execute("""
      SELECT a.id,a.name,COUNT(w.id) AS works,
             COALESCE(SUM(w.word_count),0) AS words
      FROM authors a LEFT JOIN works w ON w.author_id=a.id
      GROUP BY a.id ORDER BY a.name
    """).fetchall()
    conn.close()
    return render_template("authors.html", authors=authors)


@app.route("/work/<int:work_id>")
def work(work_id):
    conn = db()
    row = conn.execute("""
      SELECT w.*,a.name AS author,an.meaningful_words,an.frequency_json,an.pos_json
      FROM works w JOIN authors a ON a.id=w.author_id
      LEFT JOIN analyses an ON an.work_id=w.id WHERE w.id=?
    """, (work_id,)).fetchone()
    if not row:
        abort(404)
    top = conn.execute("SELECT word,frequency,rank FROM word_frequencies WHERE work_id=? ORDER BY rank LIMIT 20", (work_id,)).fetchall()
    conn.close()
    freq = json.loads(row["frequency_json"] or "{}")
    pos = json.loads(row["pos_json"] or "{}")
    return render_template("work.html", work=row, top=top, freq=freq, pos=pos)


@app.route("/compare")
def compare_page():
    conn = db()
    works = conn.execute("SELECT id,title FROM works ORDER BY title").fetchall()
    conn.close()
    a = request.args.get("a", type=int)
    b = request.args.get("b", type=int)
    result = None
    if a and b and a != b:
        result = compare_works(a, b)
    return render_template("compare.html", works=works, a=a, b=b, result=result)


def compare_works(a_id, b_id):
    conn = db()
    a = conn.execute("SELECT id,title FROM works WHERE id=?", (a_id,)).fetchone()
    b = conn.execute("SELECT id,title FROM works WHERE id=?", (b_id,)).fetchone()
    if not a or not b:
        conn.close(); return None
    rows = conn.execute("""
      SELECT word, frequency FROM word_frequencies WHERE work_id=?
    """, (a_id,)).fetchall()
    av = {r["word"]: r["frequency"] for r in rows}
    rows = conn.execute("SELECT word, frequency FROM word_frequencies WHERE work_id=?", (b_id,)).fetchall()
    bv = {r["word"]: r["frequency"] for r in rows}
    conn.close()
    common = set(av) & set(bv)
    dot = sum(av[w] * bv[w] for w in common)
    na = math.sqrt(sum(v*v for v in av.values()))
    nb = math.sqrt(sum(v*v for v in bv.values()))
    cosine = dot / (na * nb) if na and nb else 0
    return {"a": a, "b": b, "score": round(cosine, 4), "percent": round(cosine*100, 1), "common": len(common)}


@app.route("/analyzer")
def analyzer():
    return render_template("analyzer.html")


@app.post("/api/analyze")
def api_analyze():
    text = request.form.get("text", "")
    if not text and request.files.get("file"):
        f = request.files["file"]
        raw = f.read()
        text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return jsonify({"error": "Введите текст или загрузите TXT-файл."}), 400
    return jsonify(fresh_analysis(text))


@app.get("/api/work/<int:work_id>/analysis")
def api_work_analysis(work_id):
    conn = db()
    row = conn.execute("""
      SELECT w.id,w.title,a.name AS author,w.word_count,w.unique_words,w.ttr,w.sentence_count,
             w.avg_sentence_length,an.meaningful_words,an.frequency_json,an.pos_json
      FROM works w JOIN authors a ON a.id=w.author_id
      LEFT JOIN analyses an ON an.work_id=w.id WHERE w.id=?
    """, (work_id,)).fetchone()
    conn.close()
    if not row: return jsonify({"error":"Произведение не найдено"}),404
    data = dict(row)
    data["frequency"] = json.loads(data.pop("frequency_json") or "{}")
    data["pos"] = json.loads(data.pop("pos_json") or "{}")
    return jsonify(data)


@app.get("/api/compare")
def api_compare():
    a = request.args.get("a", type=int); b = request.args.get("b", type=int)
    if not a or not b or a == b:
        return jsonify({"error":"Укажите два разных произведения."}),400
    result = compare_works(a,b)
    return jsonify(result)


@app.errorhandler(404)
def not_found(_):
    return render_template("404.html"), 404


if __name__ == "__main__":
    app.run(debug=True)
