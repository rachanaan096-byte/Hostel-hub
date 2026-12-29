import os, re, secrets, sqlite3
import click
from functools import wraps
from datetime import datetime
from dotenv import load_dotenv
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash

load_dotenv()
app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)

BASE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.getenv("SQLITE_PATH") or os.path.join(BASE, "hostelhub.db")
NOW = "datetime('now','localtime')"

def to_sqlite(sql):
    """Translate the MariaDB syntax used in this project."""
    for old, new in (
        ("INT AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        (" ON UPDATE NOW()", ""), ("DEFAULT NOW()", f"DEFAULT ({NOW})"),
        ("PERSISTENT", "STORED"), ("CURDATE()", "date('now','localtime')"),
        ("TIMESTAMPDIFF(MINUTE,z.started_at,NOW())",
         "CAST((julianday('now','localtime')-julianday(z.started_at))*1440 AS INTEGER)"),
        ("GREATEST(", "MAX("), ("NOW()", NOW), ("%s", "?")):
        sql = sql.replace(old, new)
    sql = re.sub(r"(\w+) ENUM\(([^)]*)\)", r"\1 TEXT CHECK(\1 IN (\2))", sql)
    sql = re.sub(r"\bINDEX\([^)]*\),\s*", "", sql)  # no inline indexes in SQLite
    return re.sub(r"\bIF\(", "iif(", sql)

# SQLite versions of the two triggers in database.sql
TRIGGERS = """
CREATE TRIGGER trg_session_start AFTER INSERT ON laundry_session BEGIN
 UPDATE machine SET status='In Use' WHERE machine_id=NEW.machine_id;
 UPDATE laundry_queue SET status='Serving' WHERE queue_id=NEW.queue_id;
END;
CREATE TRIGGER trg_session_end AFTER UPDATE ON laundry_session
WHEN OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL BEGIN
 UPDATE machine SET status='Available' WHERE machine_id=NEW.machine_id;
 UPDATE laundry_queue SET status='Done' WHERE queue_id=NEW.queue_id;
END;
CREATE TRIGGER trg_resource_updated AFTER UPDATE OF status ON resource BEGIN
 UPDATE resource SET updated_at=datetime('now','localtime') WHERE resource_id=NEW.resource_id;
END;
"""

def connect(path=DB_PATH):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)  # autocommit
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db

def init_db():
    """Build the database from database.sql if the file does not exist yet."""
    if os.path.exists(DB_PATH):
        return
    with open(os.path.join(BASE, "database.sql"), encoding="utf-8") as f:
        script = f.read()
    schema, rest = script.split("DELIMITER //")
    data = rest.split("DELIMITER ;")[1]
    schema = schema[schema.index("CREATE TABLE"):]
    tmp = f"{DB_PATH}.{os.getpid()}.tmp"
    db = connect(tmp)
    try:
        db.executescript(to_sqlite(schema) + TRIGGERS + to_sqlite(data))
        db.execute("INSERT INTO admin(email,password_hash) VALUES(?,?)",
                   ("admin@demo.com", generate_password_hash(os.getenv("ADMIN_PASSWORD", "admin1234"))))
    finally:
        db.close()
    os.replace(tmp, DB_PATH)  # only a complete database gets the real name

def run_procedure(db, name, args):
    """SQLite has no stored procedures, so the two from database.sql live here."""
    db.execute("BEGIN IMMEDIATE")  # one writer at a time
    try:
        machine_id = args[-1]
        row = db.execute("SELECT status FROM machine WHERE machine_id=?", (machine_id,)).fetchone()
        status = row["status"] if row else None
        if name == "sp_join_queue":
            if status is None or status == "Maintenance":
                raise sqlite3.OperationalError("This machine cannot be joined right now")
            db.execute("INSERT INTO laundry_queue(student_id,machine_id) VALUES(?,?)", args)
        elif name == "sp_next_wash":
            db.execute(to_sqlite("UPDATE laundry_session SET ended_at=NOW() "
                                 "WHERE machine_id=%s AND ended_at IS NULL"), (machine_id,))
            if status and status != "Maintenance":
                nxt = db.execute("SELECT queue_id FROM laundry_queue WHERE machine_id=? AND status='Waiting' "
                                 "ORDER BY join_time,queue_id LIMIT 1", (machine_id,)).fetchone()
                if nxt:
                    db.execute("INSERT INTO laundry_session(queue_id,machine_id) VALUES(?,?)",
                               (nxt["queue_id"], machine_id))
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise

def query(sql, args=(), one=False, proc=False):
    """Run one parameterized statement or procedure (autocommit)."""
    db = connect()
    try:
        if proc:
            return run_procedure(db, sql, args)
        cur = db.execute(to_sqlite(sql), args)
        if cur.description:
            rows = [dict(r) for r in cur.fetchall()]
            for r in rows:  # the dashboard template formats this as a date
                if "updated_at" in r:
                    r["updated_at"] = datetime.fromisoformat(r["updated_at"])
            return (rows[0] if rows else None) if one else rows
        return cur.rowcount
    finally:
        db.close()

init_db()

@app.before_request
def csrf():
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]:
        abort(400)

def login_required(role):
    def wrap(view):
        @wraps(view)
        def inner(*a, **kw):
            if session.get("role") != role:
                flash(f"Please log in as {role}.")
                return redirect(url_for("login", role=role))
            return view(*a, **kw)
        return inner
    return wrap

def run(success, sql, args=(), proc=False):
    """Do a write and show a success or error message."""
    try:
        changed = query(sql, args, proc=proc)
        flash("Nothing was changed." if changed == 0 else success)
    except sqlite3.Error as e:
        flash("You are already in a queue, or that name already exists." if "UNIQUE" in str(e) else str(e))

@app.route("/")
def landing():
    return render_template("auth.html", mode="home")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = {k: v if k == "password" else v.strip() for k, v in request.form.items()}
        if not all(f.get(k) for k in ("name", "email", "phone", "department", "semester")) \
           or len(f.get("password", "")) < 8 or f["semester"] not in list("12345678") or not f["phone"].isdigit():
            flash("Fill every field. Password needs 8+ characters; phone must be digits.")
        else:
            try:
                query("INSERT INTO student(name,email,phone,department,semester,password_hash) VALUES(%s,%s,%s,%s,%s,%s)",
                      (f["name"], f["email"].lower(), f["phone"], f["department"], f["semester"],
                       generate_password_hash(f["password"])))
                flash("Registered. You can log in now.")
                return redirect(url_for("login", role="student"))
            except sqlite3.Error as e:
                flash("That email is already registered." if "UNIQUE" in str(e) else "Check your details and try again.")
    return render_template("auth.html", mode="register")

@app.route("/login/<any(student,admin):role>", methods=["GET", "POST"])
def login(role):
    if request.method == "POST":
        # role is restricted to two values by the route, so it is safe as a table name
        user = query(f"SELECT * FROM {role} WHERE email=%s", (request.form.get("email", "").strip().lower(),), one=True)
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session.update(role=role, uid=user[f"{role}_id"])
            return redirect(url_for("dashboard" if role == "student" else "admin"))
        flash("Wrong email or password.")
    return render_template("auth.html", mode="login", role=role)

@app.post("/logout")
def logout():
    session.clear()
    return redirect("/")

@app.route("/dashboard")
@login_required("student")
def dashboard():
    uid = session["uid"]
    me = query("SELECT * FROM student WHERE student_id=%s", (uid,), one=True)
    booking = query("SELECT b.status,r.room_no FROM booking b JOIN room r USING(room_id) WHERE student_id=%s "
                    "ORDER BY booking_id DESC LIMIT 1", (uid,), one=True)
    stats = query("""SELECT
        (SELECT COUNT(*) FROM machine WHERE status='Available') free,
        (SELECT COUNT(*) FROM mess_queue q JOIN meal m USING(meal_id) WHERE meal_date=CURDATE() AND q.status='Waiting') mess,
        (SELECT COUNT(*) FROM complaint WHERE student_id=%s AND status<>'Resolved') pending""", (uid,), one=True)
    return render_template("dashboard.html", me=me, booking=booking, stats=stats,
        meals=query("SELECT * FROM meal WHERE meal_date=CURDATE() ORDER BY serve_time"),
        resources=query("SELECT * FROM resource"),
        notices=query("SELECT * FROM notice ORDER BY notice_date DESC, notice_id DESC LIMIT 5"))

@app.route("/laundry", methods=["GET", "POST"])
@login_required("student")
def laundry():
    uid = session["uid"]
    if request.method == "POST":
        if request.form["action"] == "join":
            run("You joined the queue.", "sp_join_queue", (uid, request.form["id"]), proc=True)
        else:
            run("You left the queue.", "UPDATE laundry_queue SET status='Cancelled' WHERE queue_id=%s "
                "AND student_id=%s AND status='Waiting'", (request.form["id"], uid))
        return redirect(url_for("laundry"))
    only = request.args.get("free") == "1"
    machines = query("SELECT * FROM v_machine" + (" WHERE status='Available'" if only else "") + " ORDER BY name")
    mine = query("SELECT * FROM v_queue WHERE student_id=%s AND status IN('Waiting','Serving')", (uid,), one=True)
    return render_template("laundry.html", machines=machines, mine=mine, only=only)

@app.route("/admin", methods=["GET", "POST"])
@login_required("admin")
def admin():
    if request.method == "POST":
        action, mid = request.form["action"], request.form.get("id")
        if action == "next":
            run("Machine updated.", "sp_next_wash", (mid,), proc=True)
        elif action == "toggle":
            run("Status changed.", "UPDATE machine SET status=IF(status='Maintenance','Available','Maintenance') "
                "WHERE machine_id=%s AND status<>'In Use'", (mid,))
        elif action == "add":
            run("Machine added.", "INSERT INTO machine(name,hostel_id,duration_min) VALUES(%s,%s,%s)",
                (request.form["name"].strip(), request.form["hostel"], request.form["duration"]))
        return redirect(url_for("admin"))
    return render_template("admin.html", machines=query("SELECT * FROM v_machine ORDER BY name"),
        hostels=query("SELECT * FROM hostel"),
        history=query("SELECT * FROM v_queue ORDER BY queue_id DESC LIMIT 30"))

def ask_password(label):
    while True:
        pw = click.prompt(label, hide_input=True, confirmation_prompt=True)
        if len(pw) >= 8:
            return pw
        click.echo("Use 8 or more characters.")

@app.cli.command("set-password")
@click.argument("role", type=click.Choice(["student", "admin"]))
@click.argument("email")
def set_password(role, email):
    """Create an admin, or reset the password of an admin or existing student."""
    email = email.strip().lower()
    user = query(f"SELECT * FROM {role} WHERE email=%s", (email,), one=True)
    if not user and role == "student":
        raise click.ClickException("No such student. Register on the website first.")
    hashed = generate_password_hash(ask_password("New password"))
    if user:
        query(f"UPDATE {role} SET password_hash=%s WHERE email=%s", (hashed, email))
    else:
        query("INSERT INTO admin(email,password_hash) VALUES(%s,%s)", (email, hashed))
    click.echo(f"Password saved for {role} {email}.")

@app.cli.command("seed")
def seed():
    """Add demo users and sample queues to a fresh database. Run once."""
    if query("SELECT student_id FROM student LIMIT 1", one=True):
        raise click.ClickException("Students already exist. Use set-password to fix a login.")
    student_hash = generate_password_hash(ask_password("Password for demo students"))
    admin_pw = ask_password("Password for admin@demo.com")
    names = "Aarav Diya Rohan Ananya Karthik Meera Vikram Sneha Arjun Priya".split()
    for i, n in enumerate(names, 1):
        query("INSERT INTO student(name,email,phone,department,semester,password_hash) VALUES(%s,%s,%s,'CSE',3,%s)",
              (n, f"{n.lower()}@demo.com", f"90000000{i:02}", student_hash))
    if not query("SELECT admin_id FROM admin WHERE email='admin@demo.com'", one=True):
        query("INSERT INTO admin(email,password_hash) VALUES('admin@demo.com',%s)", (generate_password_hash(admin_pw),))
    ids = [r["student_id"] for r in query("SELECT student_id FROM student ORDER BY student_id")]
    for n, machine in ((1, 1), (2, 1), (3, 1), (4, 2), (5, 4)):
        query("sp_join_queue", (ids[n], machine), proc=True)
    query("sp_next_wash", (1,), proc=True)
    query("INSERT INTO complaint(student_id,category,details) VALUES(%s,'Wi-Fi','Weak signal on the second floor')", (ids[0],))
    print("Demo data added.")

if __name__ == "__main__":
    app.run(debug=False)
