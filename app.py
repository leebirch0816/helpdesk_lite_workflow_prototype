from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
from typing import Any, Optional

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

DB_PATH = os.environ.get("HELPDESK_DB", "helpdesk.db")

ALLOWED_TRANSITIONS: dict[str, list[str]] = {
    "New": ["In Progress"],
    "In Progress": ["Waiting for Customer", "Resolved"],
    "Waiting for Customer": ["In Progress", "Resolved"],
    "Resolved": ["Closed", "In Progress"],  # allow reopen
    "Closed": [],
}

ROLES = {"Requester", "Agent", "Admin"}

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key-change-me")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(_: Optional[BaseException]) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS users (
            user_id     INTEGER PRIMARY KEY AUTOINCREMENT,
            username    TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            role        TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS categories (
            category_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS tickets (
            ticket_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            title       TEXT NOT NULL,
            description TEXT NOT NULL,
            category_id INTEGER NOT NULL,
            priority    TEXT NOT NULL,
            status      TEXT NOT NULL,
            requester_id INTEGER NOT NULL,
            created_at  TEXT NOT NULL,
            updated_at  TEXT NOT NULL,
            FOREIGN KEY (category_id) REFERENCES categories(category_id),
            FOREIGN KEY (requester_id) REFERENCES users(user_id)
        );

        CREATE TABLE IF NOT EXISTS ticket_status_history (
            history_id  INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id   INTEGER NOT NULL,
            from_status TEXT NOT NULL,
            to_status   TEXT NOT NULL,
            changed_by  INTEGER NOT NULL,
            changed_at  TEXT NOT NULL,
            FOREIGN KEY (ticket_id) REFERENCES tickets(ticket_id),
            FOREIGN KEY (changed_by) REFERENCES users(user_id)
        );
        """
    )

    # Seed categories
    conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", ("General",))
    conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", ("Bug",))
    conn.execute("INSERT OR IGNORE INTO categories(name) VALUES (?)", ("Account",))

    # Seed users (simple demo accounts)
    seeds = [
        ("requester1", "Requester One", "Requester"),
        ("agent1", "Agent One", "Agent"),
        ("admin1", "Admin One", "Admin"),
    ]
    for username, display_name, role in seeds:
        conn.execute(
            "INSERT OR IGNORE INTO users(username, display_name, role) VALUES (?, ?, ?)",
            (username, display_name, role),
        )

    conn.commit()
    conn.close()


@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    username: str
    display_name: str
    role: str


def load_current_user() -> Optional[CurrentUser]:
    uid = session.get("user_id")
    if not uid:
        return None
    db = get_db()
    row = db.execute(
        "SELECT user_id, username, display_name, role FROM users WHERE user_id = ?",
        (uid,),
    ).fetchone()
    if not row:
        return None
    return CurrentUser(
        user_id=row["user_id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
    )


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        user = load_current_user()
        if user is None:
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)

    return wrapper


def roles_required(*roles: str):
    role_set = set(roles)

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = load_current_user()
            if user is None:
                return redirect(url_for("login", next=request.path))
            if user.role not in role_set:
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    return decorator


@app.context_processor
def inject_user():
    return {"current_user": load_current_user(), "allowed_transitions": ALLOWED_TRANSITIONS}


@app.route("/")
@login_required
def index():
    user = load_current_user()
    assert user is not None
    db = get_db()

    if user.role == "Requester":
        tickets = db.execute(
            """
            SELECT t.ticket_id, t.title, t.status, t.priority, t.updated_at, c.name AS category
            FROM tickets t
            JOIN categories c ON c.category_id = t.category_id
            WHERE t.requester_id = ?
            ORDER BY t.updated_at DESC
            """,
            (user.user_id,),
        ).fetchall()
    else:
        tickets = db.execute(
            """
            SELECT t.ticket_id, t.title, t.status, t.priority, t.updated_at, c.name AS category, u.display_name AS requester
            FROM tickets t
            JOIN categories c ON c.category_id = t.category_id
            JOIN users u ON u.user_id = t.requester_id
            ORDER BY t.updated_at DESC
            """
        ).fetchall()

    return render_template("index.html", tickets=tickets)


@app.route("/login", methods=["GET", "POST"])
def login():
    db = get_db()
    users = db.execute(
        "SELECT user_id, username, display_name, role FROM users ORDER BY role, username"
    ).fetchall()

    if request.method == "POST":
        user_id = request.form.get("user_id", type=int)
        row = db.execute(
            "SELECT user_id, username, display_name, role FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            flash("Invalid user selection.", "error")
            return redirect(url_for("login"))
        session["user_id"] = row["user_id"]
        nxt = request.args.get("next") or url_for("index")
        return redirect(nxt)

    return render_template("login.html", users=users)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/tickets/new", methods=["GET", "POST"])
@login_required
def create_ticket():
    user = load_current_user()
    assert user is not None
    db = get_db()
    categories = db.execute("SELECT category_id, name FROM categories ORDER BY name").fetchall()
    priorities = ["Low", "Medium", "High"]

    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        category_id = request.form.get("category_id", type=int)
        priority = request.form.get("priority") or "Medium"

        errors = []
        if not title:
            errors.append("Title is required.")
        if not description:
            errors.append("Description is required.")
        if category_id is None:
            errors.append("Category is required.")
        if priority not in priorities:
            errors.append("Invalid priority.")

        if errors:
            for e in errors:
                flash(e, "error")
            return render_template(
                "new_ticket.html",
                categories=categories,
                priorities=priorities,
                form=request.form,
            )

        now = utc_now_iso()
        cur = db.execute(
            """
            INSERT INTO tickets(title, description, category_id, priority, status, requester_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, description, category_id, priority, "New", user.user_id, now, now),
        )
        ticket_id = cur.lastrowid

        # initial history record (New -> New) is optional; skip to keep history meaningful
        db.commit()
        flash(f"Ticket #{ticket_id} created.", "success")
        return redirect(url_for("ticket_detail", ticket_id=ticket_id))

    return render_template("new_ticket.html", categories=categories, priorities=priorities, form={})


@app.route("/tickets/<int:ticket_id>")
@login_required
def ticket_detail(ticket_id: int):
    user = load_current_user()
    assert user is not None
    db = get_db()

    ticket = db.execute(
        """
        SELECT t.*, c.name AS category, u.display_name AS requester_name
        FROM tickets t
        JOIN categories c ON c.category_id = t.category_id
        JOIN users u ON u.user_id = t.requester_id
        WHERE t.ticket_id = ?
        """,
        (ticket_id,),
    ).fetchone()

    if ticket is None:
        abort(404)

    # RBAC: requesters can only access their own tickets
    if user.role == "Requester" and ticket["requester_id"] != user.user_id:
        abort(403)

    history = db.execute(
        """
        SELECT h.history_id, h.from_status, h.to_status, h.changed_at, u.display_name AS actor
        FROM ticket_status_history h
        JOIN users u ON u.user_id = h.changed_by
        WHERE h.ticket_id = ?
        ORDER BY h.changed_at ASC, h.history_id ASC
        """,
        (ticket_id,),
    ).fetchall()

    current_status = ticket["status"]
    next_statuses = ALLOWED_TRANSITIONS.get(current_status, [])
    can_change_status = user.role in {"Agent", "Admin"} and len(next_statuses) > 0

    return render_template(
        "ticket_detail.html",
        ticket=ticket,
        history=history,
        next_statuses=next_statuses,
        can_change_status=can_change_status,
    )


def validate_transition(from_status: str, to_status: str) -> bool:
    return to_status in ALLOWED_TRANSITIONS.get(from_status, [])


@app.route("/tickets/<int:ticket_id>/status", methods=["POST", "PUT"])
@roles_required("Agent", "Admin")
def update_status(ticket_id: int):
    user = load_current_user()
    assert user is not None
    db = get_db()

    # support both HTML form and JSON
    if request.is_json:
        payload = request.get_json(silent=True) or {}
        new_status = (payload.get("new_status") or "").strip()
    else:
        new_status = (request.form.get("new_status") or "").strip()

    ticket = db.execute(
        "SELECT ticket_id, status FROM tickets WHERE ticket_id = ?",
        (ticket_id,),
    ).fetchone()
    if ticket is None:
        abort(404)

    old_status = ticket["status"]

    if not validate_transition(old_status, new_status):
        msg = f"Invalid transition: {old_status} -> {new_status}"
        if request.is_json:
            return jsonify({"ok": False, "error": msg}), 422
        flash(msg, "error")
        return redirect(url_for("ticket_detail", ticket_id=ticket_id))

    now = utc_now_iso()

    # Atomic write: update ticket + insert history
    try:
        db.execute("BEGIN")
        db.execute(
            "UPDATE tickets SET status = ?, updated_at = ? WHERE ticket_id = ?",
            (new_status, now, ticket_id),
        )
        db.execute(
            """
            INSERT INTO ticket_status_history(ticket_id, from_status, to_status, changed_by, changed_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (ticket_id, old_status, new_status, user.user_id, now),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    if request.is_json:
        return jsonify({"ok": True, "ticket_id": ticket_id, "from": old_status, "to": new_status, "changed_at": now})

    flash(f"Status updated: {old_status} -> {new_status}", "success")
    return redirect(url_for("ticket_detail", ticket_id=ticket_id))


@app.errorhandler(403)
def forbidden(_: Any):
    if request.accept_mimetypes.best == "application/json":
        return jsonify({"ok": False, "error": "Forbidden"}), 403
    return render_template("error.html", code=403, message="Forbidden"), 403


@app.errorhandler(404)
def not_found(_: Any):
    if request.accept_mimetypes.best == "application/json":
        return jsonify({"ok": False, "error": "Not found"}), 404
    return render_template("error.html", code=404, message="Not found"), 404


def main() -> None:
    init_db()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=True)


if __name__ == "__main__":
    main()
