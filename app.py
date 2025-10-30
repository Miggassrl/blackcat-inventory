# -----------------------------
# Black Cat Cards - Inventory Core (MVP) con login & ruoli
# Admin: tutto / User: NO costi, NO note
# DB: SQLite (locale) o Postgres (online via DATABASE_URL)
# -----------------------------
import os, sqlite3, csv, re, datetime, hashlib
from functools import wraps

from flask import (
    Flask, request, redirect, url_for, render_template_string,
    flash, session
)

APP_TITLE = "Black Cat Inventory (MVP)"
DB_SQLITE = "inventory.db"              # usato se DATABASE_URL non è impostato
CSV_PATH  = "pokemon_cards.csv"         # catalogo master

# -------- DB multipiattaforma (SQLite / Postgres) --------
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
USE_PG = DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://")
pg = None
if USE_PG:
    import psycopg2, psycopg2.extras
    pg = psycopg2

def db_conn():
    if USE_PG:
        return pg.connect(DATABASE_URL)
    else:
        return sqlite3.connect(DB_SQLITE)

def dict_rows(cursor, rows):
    if USE_PG:
        # in postgres usare RealDictCursor sarebbe comodo, ma restiamo generici
        cols = [d[0] for d in cursor.description]
        return [dict(zip(cols, r)) for r in rows]
    else:
        cursor.row_factory = sqlite3.Row
        return rows

# -------- Flask --------
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "metti-una-frase-lunga-casuale")

# -------- TEMPLATES BASE --------
PAGE_BASE = """
<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <title>{{ title }}</title>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-100 text-slate-900">
  <div class="max-w-6xl mx-auto p-4">
    <header class="flex items-center justify-between mb-4">
      <h1 class="text-2xl font-bold">{{ title }}</h1>
      <div class="text-sm">
        {% if current_user %}
          <span class="mr-2">👤 {{ current_user['username'] }} ({{ current_user['role'] }})</span>
          <a class="underline" href="{{ url_for('logout') }}">Logout</a>
        {% endif %}
      </div>
    </header>

    {% with messages = get_flashed_messages() %}
      {% if messages %}
        <div class="mb-4">
          {% for m in messages %}
            <div class="p-3 rounded bg-amber-100 border border-amber-300 mb-2">{{ m }}</div>
          {% endfor %}
        </div>
      {% endif %}
    {% endwith %}

    {{ content|safe }}

    <footer class="mt-10 text-sm text-slate-500">
      <hr class="my-6"/>
      <div>DB: {{ db_label }}</div>
    </footer>
  </div>
</body>
</html>
"""

LOGIN_PAGE = """
<!doctype html>
<html><head><meta charset="utf-8"><title>Login</title>
<script src="https://cdn.tailwindcss.com"></script></head>
<body class="bg-slate-100">
<div class="max-w-md mx-auto p-6">
  <h1 class="text-2xl font-bold mb-3">Accedi</h1>
  {% if error %}<div class="p-3 bg-rose-100 border border-rose-300 rounded mb-3">{{ error }}</div>{% endif %}
  <form method="post" class="space-y-3 bg-white p-4 rounded-xl border shadow">
    <input name="username" placeholder="Username" class="border rounded p-2 w-full"/>
    <input name="password" type="password" placeholder="Password" class="border rounded p-2 w-full"/>
    <button class="bg-black text-white rounded p-2 w-full">Entra</button>
  </form>
</div>
</body></html>
"""

# -------- UTILS: auth & ruoli --------
def current_user():
    uid = session.get("uid")
    if not uid: return None
    conn = db_conn(); cur = conn.cursor()
    if USE_PG:
        cur.execute("SELECT id, username, role FROM users WHERE id=%s", (uid,))
    else:
        cur.execute("SELECT id, username, role FROM users WHERE id=?", (uid,))
    row = cur.fetchone()
    conn.close()
    if not row: return None
    if USE_PG:
        return {"id": row[0], "username": row[1], "role": row[2]}
    else:
        r = dict(zip([d[0] for d in cur.description], row))
        return {"id": r["id"], "username": r["username"], "role": r["role"]}

def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get("uid"):
            return view(*args, **kwargs)
        return redirect(url_for("login", next=request.path))
    return wrapped

def roles_required(*roles):
    def deco(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            u = current_user()
            if not u: return redirect(url_for("login", next=request.path))
            if u["role"] not in roles:
                flash("Non autorizzato.")
                return redirect(url_for("home"))
            return view(*args, **kwargs)
        return wrapped
    return deco

def hash_pw(pw: str) -> str:
    # semplice SHA256 per MVP; per produzione usare werkzeug.generate_password_hash
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()

# -------- INIT DB & import catalogo --------
def init_db():
    conn = db_conn(); cur = conn.cursor()

    if USE_PG:
        # Postgres
        cur.execute("""
        CREATE TABLE IF NOT EXISTS cards_master(
          card_id_api TEXT PRIMARY KEY,
          name TEXT, set_name TEXT, series TEXT, release_date TEXT,
          number TEXT, rarity TEXT, types TEXT, img_large TEXT
        )""")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users(
          id SERIAL PRIMARY KEY,
          username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL,
          role TEXT NOT NULL
        )""")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS inventory_items(
          item_id SERIAL PRIMARY KEY,
          card_id_api TEXT NOT NULL REFERENCES cards_master(card_id_api),
          condition TEXT, language TEXT, foil BOOLEAN DEFAULT FALSE,
          qty INT DEFAULT 1,
          location TEXT, cost REAL, target_price REAL,
          notes TEXT, status TEXT DEFAULT 'in_stock',
          created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.commit()
    else:
        # SQLite
        cur.execute("""
        CREATE TABLE IF NOT EXISTS cards_master(
          card_id_api TEXT PRIMARY KEY,
          name TEXT, set_name TEXT, series TEXT, release_date TEXT,
          number TEXT, rarity TEXT, types TEXT, img_large TEXT
        )""")
        # FTS per ricerca veloce
        cur.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts
        USING fts5(name, set_name, number, rarity, types, content='cards_master', content_rowid='rowid')
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          username TEXT UNIQUE NOT NULL,
          password_hash TEXT NOT NULL,
          role TEXT NOT NULL
        )""")
        cur.execute("""
        CREATE TABLE IF NOT EXISTS inventory_items(
          item_id INTEGER PRIMARY KEY AUTOINCREMENT,
          card_id_api TEXT NOT NULL,
          condition TEXT, language TEXT, foil INTEGER DEFAULT 0,
          qty INTEGER DEFAULT 1,
          location TEXT, cost REAL, target_price REAL,
          notes TEXT, status TEXT DEFAULT 'in_stock',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(card_id_api) REFERENCES cards_master(card_id_api)
        )""")
        conn.commit()

    # importa catalogo se vuoto
    if USE_PG:
        cur.execute("SELECT COUNT(*) FROM cards_master")
    else:
        cur.execute("SELECT COUNT(*) FROM cards_master")
    count = cur.fetchone()[0]
    if count == 0:
        if not os.path.exists(CSV_PATH):
            conn.close()
            raise RuntimeError(f"Non trovo '{CSV_PATH}' accanto all'app.")
        with open(CSV_PATH, newline="", encoding="utf-8") as f:
            r = csv.DictReader(f)
            rows = []
            for row in r:
                rows.append((
                    row.get("id"), row.get("name"), row.get("set_name"),
                    row.get("set_series"), row.get("set_releaseDate"),
                    row.get("number"), row.get("rarity"), row.get("types"),
                    row.get("img_large")
                ))
        if USE_PG:
            args = ",".join(["%s"]*9)
            cur.executemany(
                f"INSERT INTO cards_master(card_id_api,name,set_name,series,release_date,number,rarity,types,img_large) VALUES ({args}) ON CONFLICT DO NOTHING",
                rows
            )
        else:
            cur.executemany(
                "INSERT OR IGNORE INTO cards_master(card_id_api,name,set_name,series,release_date,number,rarity,types,img_large) VALUES (?,?,?,?,?,?,?,?,?)",
                rows
            )
            # popola FTS
            cur.execute("""INSERT INTO cards_fts(rowid, name, set_name, number, rarity, types)
                           SELECT rowid, name, set_name, number, rarity, types FROM cards_master""")
        conn.commit()

    # crea admin se non ci sono utenti
    if USE_PG:
        cur.execute("SELECT COUNT(*) FROM users")
    else:
        cur.execute("SELECT COUNT(*) FROM users")
    ucount = cur.fetchone()[0]
    if ucount == 0:
        admin_user = os.getenv("ADMIN_USER", "admin")
        admin_pass = os.getenv("ADMIN_PASS", "admin123")
        cur.execute(
            "INSERT INTO users(username,password_hash,role) VALUES (%s,%s,%s)" if USE_PG else
            "INSERT INTO users(username,password_hash,role) VALUES (?,?,?)",
            (admin_user, hash_pw(admin_pass), "admin")
        )
        conn.commit()

    conn.close()

# -------- Ricerca --------
def normalize_query(q: str) -> str:
    parts = [p.strip() for p in re.split(r"\s+", q or "") if p.strip()]
    if not parts: return ""
    return " AND ".join(parts)

def search_cards(q: str, limit=50, series=None, rarity=None):
    conn = db_conn(); cur = conn.cursor()
    where = []; params = []

    if USE_PG:
        # ILIKE su Postgres
        if q:
            like = "%" + q.replace(" ", "%") + "%"
            where.append("(name ILIKE %s OR set_name ILIKE %s OR number ILIKE %s OR rarity ILIKE %s OR types ILIKE %s)")
            params += [like, like, like, like, like]
        if series:
            where.append("series = %s"); params.append(series)
        if rarity:
            where.append("rarity = %s"); params.append(rarity)
        sql = "SELECT * FROM cards_master"
        if where: sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY release_date ASC, set_name ASC, NULLIF(number,'')::int NULLS LAST, number ASC LIMIT %s"
        params.append(limit)
        cur.execute(sql, params)
        rows = cur.fetchall()
        conn.close()
        # convert to dicts
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in rows]
    else:
        # FTS5 su SQLite
        if q:
            qfts = normalize_query(q)
            where.append("rowid IN (SELECT rowid FROM cards_fts WHERE cards_fts MATCH ?)")
            params.append(qfts)
        if series:
            where.append("series = ?"); params.append(series)
        if rarity:
            where.append("rarity = ?"); params.append(rarity)
        sql = "SELECT * FROM cards_master"
        if where: sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY release_date ASC, set_name ASC, CAST(number AS INT) ASC LIMIT ?"
        params.append(limit)
        cur.execute(sql, params)
        conn.row_factory = sqlite3.Row
        rows = cur.fetchall()
        conn.close()
        return rows

# -------- ROUTES: auth --------
@app.route("/login", methods=["GET","POST"])
def login():
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = (request.form.get("password") or "")
        conn = db_conn(); cur = conn.cursor()
        if USE_PG:
            cur.execute("SELECT id, username, password_hash, role FROM users WHERE username=%s", (username,))
        else:
            cur.execute("SELECT id, username, password_hash, role FROM users WHERE username=?", (username,))
        row = cur.fetchone(); conn.close()
        if row:
            if USE_PG:
                uid, uname, phash, role = row
            else:
                cols = [d[0] for d in cur.description]
                d = dict(zip(cols, row))
                uid, uname, phash, role = d["id"], d["username"], d["password_hash"], d["role"]
            if hash_pw(password) == phash:
                session["uid"] = uid
                return redirect(request.args.get("next") or url_for("home"))
        return render_template_string(LOGIN_PAGE, error="Credenziali errate")
    return render_template_string(LOGIN_PAGE, error=None)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# -------- ROUTES: app --------
@app.route("/", methods=["GET","POST"])
@login_required
def home():
    u = current_user()
    if request.method == "POST":
        return redirect(url_for("home",
                                q=request.form.get("q","").strip(),
                                series=request.form.get("series",""),
                                rarity=request.form.get("rarity","")))
    q      = request.args.get("q", "").strip()
    series = request.args.get("series", "").strip()
    rarity = request.args.get("rarity", "").strip()

    results = search_cards(q, limit=50, series=series or None, rarity=rarity or None)

    # valori filtri
    conn = db_conn(); cur = conn.cursor()
    if USE_PG:
        cur.execute("SELECT DISTINCT series FROM cards_master WHERE series IS NOT NULL AND series!='' ORDER BY series")
    else:
        cur.execute("SELECT DISTINCT series FROM cards_master WHERE series IS NOT NULL AND series!='' ORDER BY series")
    series_list = [r[0] for r in cur.fetchall()]
    if USE_PG:
        cur.execute("SELECT DISTINCT rarity FROM cards_master WHERE rarity IS NOT NULL AND rarity!='' ORDER BY rarity")
    else:
        cur.execute("SELECT DISTINCT rarity FROM cards_master WHERE rarity IS NOT NULL AND rarity!='' ORDER BY rarity")
    rarity_list = [r[0] for r in cur.fetchall()]
    conn.close()

    # se User: nascondi cost e notes nei form
    is_admin = (u and u["role"] == "admin")

    content = f"""
    <form method="post" class="mb-4 grid grid-cols-1 md:grid-cols-4 gap-2">
      <input name="q" value="{q}" placeholder="Cerca: nome / set / numero / tipo ..." class="border rounded p-2"/>
      <select name="series" class="border rounded p-2">
        <option value="">Tutte le serie</option>
        {''.join(f'<option {"selected" if s==series else ""}>{s}</option>' for s in series_list)}
      </select>
      <select name="rarity" class="border rounded p-2">
        <option value="">Tutte le rarità</option>
        {''.join(f'<option {"selected" if r==rarity else ""}>{r}</option>' for r in rarity_list)}
      </select>
      <button class="bg-black text-white rounded p-2">Cerca</button>
    </form>

    <div class="text-sm text-slate-600 mb-2">Risultati: {len(results)}</div>
    <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
    """
    for r in results:
        img = r["img_large"] if isinstance(r, dict) else r["img_large"]
        name = r["name"] if isinstance(r, dict) else r["name"]
        set_name = r["set_name"] if isinstance(r, dict) else r["set_name"]
        series_v = r["series"] if isinstance(r, dict) else r["series"]
        num = r["number"] if isinstance(r, dict) else r["number"]
        rarity_v = r["rarity"] if isinstance(r, dict) else r["rarity"]
        types_v = r["types"] if isinstance(r, dict) else r["types"]
        cid = r["card_id_api"] if isinstance(r, dict) else r["card_id_api"]

        content += f"""
        <div class="bg-white rounded-xl p-3 shadow border">
          <div class="flex gap-3">
            <img src="{img or ''}" alt="" class="w-28 h-40 object-contain bg-slate-50 border rounded"/>
            <div class="flex-1">
              <div class="font-semibold">{name}</div>
              <div class="text-sm text-slate-600">{set_name} • {series_v} • #{num}</div>
              <div class="text-sm">{rarity_v or ""} {("• " + (types_v or "")) if types_v else ""}</div>

              <form method="post" action="{url_for('add_item')}" class="mt-2 grid grid-cols-2 gap-2 text-sm">
                <input type="hidden" name="card_id_api" value="{cid}"/>
                <label>Condizione
                  <select name="condition" class="border rounded p-1 w-full">
                    <option>NM</option><option>LP</option><option>EX</option><option>GD</option><option>PL</option><option>PO</option>
                  </select>
                </label>
                <label>Lingua
                  <select name="language" class="border rounded p-1 w-full">
                    <option>IT</option><option>EN</option><option>JP</option><option>DE</option><option>FR</option><option>ES</option>
                  </select>
                </label>
                <label>Foil
                  <select name="foil" class="border rounded p-1 w-full">
                    <option value="0">No</option><option value="1">Sì</option>
                  </select>
                </label>
                <label>Q.ty <input name="qty" type="number" value="1" min="1" class="border rounded p-1 w-full"/></label>
                <label>Location <input name="location" placeholder="Scaffale/Box" class="border rounded p-1 w-full"/></label>
                {"<label>Cost € <input name='cost' type='number' step='0.01' class='border rounded p-1 w-full'/></label>" if is_admin else ""}
                <label>Target € <input name="target_price" type="number" step="0.01" class="border rounded p-1 w-full"/></label>
                {"" if not is_admin else "<label class='col-span-2'>Note <input name='notes' class='border rounded p-1 w-full'/></label>"}
                <div class="col-span-2">
                  <button class="bg-emerald-600 hover:bg-emerald-700 text-white rounded p-2 w-full">Aggiungi a magazzino</button>
                </div>
              </form>
            </div>
          </div>
        </div>
        """
    content += """
    </div>

    <div class="mt-6 flex gap-4">
      <a href="/inventory" class="underline">Vai all’inventario »</a>
      <a href="/admin/users" class="underline">Gestione utenti (admin) »</a>
    </div>
    """
    return render_template_string(PAGE_BASE, title=APP_TITLE, content=content, db_label=("Postgres" if USE_PG else os.path.abspath(DB_SQLITE)), current_user=current_user())

@app.route("/add_item", methods=["POST"])
@login_required
def add_item():
    u = current_user()
    is_admin = (u and u["role"]=="admin")
    card_id_api = request.form.get("card_id_api")
    condition = request.form.get("condition") or "NM"
    language  = request.form.get("language")  or "IT"
    foil      = 1 if request.form.get("foil") == "1" else 0
    qty       = int(request.form.get("qty") or 1)
    location  = request.form.get("location") or ""
    # Se non admin, ignora cost e notes anche se provano a inviarli
    cost      = (request.form.get("cost") or None) if is_admin else None
    target    = request.form.get("target_price") or None
    notes     = (request.form.get("notes") or "") if is_admin else ""

    conn = db_conn(); cur = conn.cursor()
    if USE_PG:
        cur.execute("""
          INSERT INTO inventory_items(card_id_api,condition,language,foil,qty,location,cost,target_price,notes)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (card_id_api, condition, language, bool(foil), qty, location, cost, target, notes))
    else:
        cur.execute("""
          INSERT INTO inventory_items(card_id_api,condition,language,foil,qty,location,cost,target_price,notes)
          VALUES (?,?,?,?,?,?,?,?,?)
        """, (card_id_api, condition, language, foil, qty, location, cost, target, notes))
    conn.commit(); conn.close()
    flash("Aggiunto a magazzino ✔️")
    return redirect(url_for("home", q=request.args.get("q","")))

@app.route("/inventory")
@login_required
def inventory():
    u = current_user()
    is_admin = (u and u["role"]=="admin")
    conn = db_conn(); cur = conn.cursor()
    if USE_PG:
        cur.execute("""
          SELECT i.item_id, i.card_id_api, i.condition, i.language, i.foil, i.qty, i.location,
                 i.cost, i.target_price, i.notes, i.status, i.created_at,
                 m.name, m.set_name, m.series, m.number, m.rarity, m.img_large
          FROM inventory_items i
          JOIN cards_master m ON m.card_id_api = i.card_id_api
          ORDER BY i.created_at DESC
        """)
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in rows]
    else:
        conn.row_factory = sqlite3.Row
        cur.execute("""
          SELECT i.item_id, i.card_id_api, i.condition, i.language, i.foil, i.qty, i.location,
                 i.cost, i.target_price, i.notes, i.status, i.created_at,
                 m.name, m.set_name, m.series, m.number, m.rarity, m.img_large
          FROM inventory_items i
          JOIN cards_master m ON m.card_id_api = i.card_id_api
          ORDER BY i.created_at DESC
        """)
        rows = cur.fetchall()
    conn.close()

    total_qty = sum((r["qty"] or 0) for r in rows)
    total_cost = sum((float(r["cost"]) if (r.get("cost") not in (None, "")) else 0.0) for r in rows)

    cards_html = ""
    for r in rows:
        foil_label = "Foil" if (r["foil"] in (True,1)) else "Non foil"
        # Se user: nascondi costi e note
        cost_html = "" if not is_admin else f"Cost: {r.get('cost') or '-'} € — "
        notes_html = "" if not is_admin else f"<div class='text-xs'>{r.get('notes') or ''}</div>"
        cards_html += f"""
        <div class="bg-white rounded-xl p-3 shadow border flex gap-3">
          <img src="{r.get('img_large') or ''}" class="w-20 h-28 object-contain bg-slate-50 border rounded"/>
          <div class="flex-1">
            <div class="font-semibold">{r.get('name')} <span class="text-slate-500 text-sm">({r.get('set_name')} • #{r.get('number')})</span></div>
            <div class="text-sm">{r.get('rarity') or ''} • {foil_label} • {r.get('condition')} • {r.get('language')}</div>
            <div class="text-sm">Q.ty: <b>{r.get('qty')}</b> — Loc: {r.get('location') or '-'}</div>
            <div class="text-sm">{cost_html}Target: {r.get('target_price') or '-'} €</div>
            <div class="text-xs text-slate-500">ID: {r.get('item_id')} • Stato: {r.get('status')} • {r.get('created_at')}</div>
            {notes_html}
          </div>
        </div>
        """

    content = f"""
    <div class="mb-3 text-sm text-slate-600">
      Tot pezzi: <b>{total_qty}</b>
      {" — Costo totale: <b>"+f"{total_cost:.2f}"+" €</b>" if is_admin else ""}
    </div>
    <div class="grid grid-cols-1 gap-3">{cards_html or '<div>Nessun articolo in magazzino.</div>'}</div>
    <div class="mt-6"><a href="/" class="underline">« Torna alla ricerca</a></div>
    """
    return render_template_string(PAGE_BASE, title=f"{APP_TITLE} — Inventario", content=content, db_label=("Postgres" if USE_PG else os.path.abspath(DB_SQLITE)), current_user=current_user())

# -------- Admin: gestione utenti (semplice) --------
@app.route("/admin/users", methods=["GET","POST"])
@login_required
@roles_required("admin")
def admin_users():
    conn = db_conn(); cur = conn.cursor()
    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = (request.form.get("password") or "")
        role     = request.form.get("role") or "user"
        if not username or not password:
            flash("Username e password sono obbligatori")
        else:
            try:
                if USE_PG:
                    cur.execute("INSERT INTO users(username,password_hash,role) VALUES (%s,%s,%s)", (username, hash_pw(password), role))
                else:
                    cur.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,?)", (username, hash_pw(password), role))
                conn.commit()
                flash("Utente creato ✅")
            except Exception as e:
                conn.rollback()
                flash(f"Errore creazione utente: {e}")
    # lista utenti
    if USE_PG:
        cur.execute("SELECT id, username, role FROM users ORDER BY id")
        rows = cur.fetchall()
        cols = [d[0] for d in cur.description]
        users = [dict(zip(cols, r)) for r in rows]
    else:
        conn.row_factory = sqlite3.Row
        cur.execute("SELECT id, username, role FROM users ORDER BY id")
        users = [dict(r) for r in cur.fetchall()]
    conn.close()

    rows_html = "".join([f"<tr><td class='px-2 py-1'>{u['id']}</td><td class='px-2 py-1'>{u['username']}</td><td class='px-2 py-1'>{u['role']}</td></tr>" for u in users])

    content = f"""
    <div class="bg-white p-4 rounded-xl border shadow">
      <h2 class="font-semibold mb-2">Crea nuovo utente</h2>
      <form method="post" class="grid grid-cols-1 md:grid-cols-4 gap-2 mb-4">
        <input name="username" placeholder="Username" class="border rounded p-2"/>
        <input name="password" type="password" placeholder="Password" class="border rounded p-2"/>
        <select name="role" class="border rounded p-2">
          <option value="user">user</option>
          <option value="admin">admin</option>
        </select>
        <button class="bg-black text-white rounded p-2">Crea</button>
      </form>

      <h2 class="font-semibold mb-2">Utenti</h2>
      <table class="text-sm w-full">
        <thead><tr class="text-left">
          <th class="px-2 py-1">ID</th><th class="px-2 py-1">Username</th><th class="px-2 py-1">Ruolo</th>
        </tr></thead>
        <tbody>{rows_html}</tbody>
      </table>
    </div>
    <div class="mt-6"><a href="/" class="underline">« Torna alla ricerca</a></div>
    """
    return render_template_string(PAGE_BASE, title=f"{APP_TITLE} — Utenti", content=content, db_label=("Postgres" if USE_PG else os.path.abspath(DB_SQLITE)), current_user=current_user())

# -------- Avvio --------
if __name__ == "__main__":
    init_db()
    port = int(os.getenv("PORT", "5000"))
    host = "0.0.0.0"
    print(f"Apri dal tuo Mac: http://127.0.0.1:{port}")
    app.run(host=host, port=port, debug=False)
