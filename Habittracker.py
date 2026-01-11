import streamlit as st
import sqlite3
import bcrypt
from datetime import date, timedelta, datetime
from typing import List, Dict, Tuple

DB_PATH = "habit_tracker.db"

# -----------------------------
# DB HELPERS
# -----------------------------
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        pw_hash BLOB NOT NULL,
        created_at TEXT NOT NULL
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS habits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        is_active INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    );
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS habit_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        habit_id INTEGER NOT NULL,
        log_date TEXT NOT NULL,             -- YYYY-MM-DD
        done INTEGER NOT NULL DEFAULT 0,    -- 0/1
        updated_at TEXT NOT NULL,
        UNIQUE(user_id, habit_id, log_date),
        FOREIGN KEY(user_id) REFERENCES users(id),
        FOREIGN KEY(habit_id) REFERENCES habits(id)
    );
    """)

    conn.commit()
    conn.close()

def create_user(username: str, password: str) -> Tuple[bool, str]:
    if len(username.strip()) < 3:
        return False, "Username muss mindestens 3 Zeichen haben."
    if len(password) < 6:
        return False, "Passwort muss mindestens 6 Zeichen haben."

    pw_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt())
    conn = get_conn()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
            (username.strip(), pw_hash, datetime.utcnow().isoformat())
        )
        conn.commit()
        return True, "Account erstellt. Du kannst dich jetzt einloggen."
    except sqlite3.IntegrityError:
        return False, "Username existiert bereits."
    finally:
        conn.close()

def authenticate_user(username: str, password: str):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, username, pw_hash FROM users WHERE username = ?", (username.strip(),))
    row = cur.fetchone()
    conn.close()
    if not row:
        return None
    if bcrypt.checkpw(password.encode("utf-8"), row["pw_hash"]):
        return {"id": row["id"], "username": row["username"]}
    return None

def get_habits(user_id: int) -> List[sqlite3.Row]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, name, is_active, sort_order
        FROM habits
        WHERE user_id = ?
        ORDER BY sort_order ASC, id ASC
    """, (user_id,))
    rows = cur.fetchall()
    conn.close()
    return rows

def add_habit(user_id: int, name: str):
    name = name.strip()
    if not name:
        return False, "Name darf nicht leer sein."
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT COALESCE(MAX(sort_order), 0) + 1 AS nxt FROM habits WHERE user_id = ?", (user_id,))
    nxt = cur.fetchone()["nxt"]
    cur.execute("""
        INSERT INTO habits (user_id, name, is_active, sort_order, created_at)
        VALUES (?, ?, 1, ?, ?)
    """, (user_id, name, nxt, datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()
    return True, "Habit hinzugefügt."

def set_habit_active(user_id: int, habit_id: int, is_active: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        UPDATE habits
        SET is_active = ?
        WHERE user_id = ? AND id = ?
    """, (is_active, user_id, habit_id))
    conn.commit()
    conn.close()

def rename_habit(user_id: int, habit_id: int, new_name: str):
    new_name = new_name.strip()
    if not new_name:
        return
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        UPDATE habits
        SET name = ?
        WHERE user_id = ? AND id = ?
    """, (new_name, user_id, habit_id))
    conn.commit()
    conn.close()

def delete_habit(user_id: int, habit_id: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM habit_logs WHERE user_id = ? AND habit_id = ?", (user_id, habit_id))
    cur.execute("DELETE FROM habits WHERE user_id = ? AND id = ?", (user_id, habit_id))
    conn.commit()
    conn.close()

def upsert_log(user_id: int, habit_id: int, log_date: date, done: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO habit_logs (user_id, habit_id, log_date, done, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, habit_id, log_date)
        DO UPDATE SET done = excluded.done, updated_at = excluded.updated_at
    """, (user_id, habit_id, log_date.isoformat(), int(done), datetime.utcnow().isoformat()))
    conn.commit()
    conn.close()

def get_logs_for_range(user_id: int, habit_ids: List[int], start: date, end: date) -> Dict[Tuple[int, str], int]:
    if not habit_ids:
        return {}
    conn = get_conn()
    cur = conn.cursor()
    placeholders = ",".join(["?"] * len(habit_ids))
    cur.execute(f"""
        SELECT habit_id, log_date, done
        FROM habit_logs
        WHERE user_id = ?
          AND habit_id IN ({placeholders})
          AND log_date BETWEEN ? AND ?
    """, [user_id, *habit_ids, start.isoformat(), end.isoformat()])
    rows = cur.fetchall()
    conn.close()
    out = {}
    for r in rows:
        out[(r["habit_id"], r["log_date"])] = int(r["done"])
    return out

# -----------------------------
# BUSINESS LOGIC
# -----------------------------
def days_90_window() -> List[date]:
    today = date.today()
    return [today - timedelta(days=i) for i in range(89, -1, -1)]  # oldest -> newest

def compute_day_green(active_habit_ids: List[int], logs: Dict[Tuple[int, str], int], d: date) -> bool:
    if not active_habit_ids:
        return False
    key = d.isoformat()
    for hid in active_habit_ids:
        if logs.get((hid, key), 0) != 1:
            return False
    return True

def compute_streak(active_habit_ids: List[int], logs: Dict[Tuple[int, str], int]) -> int:
    if not active_habit_ids:
        return 0
    today = date.today()
    streak = 0
    for i in range(0, 90):
        d = today - timedelta(days=i)
        if compute_day_green(active_habit_ids, logs, d):
            streak += 1
        else:
            break
    return streak

def habit_counter_90(habit_id: int, logs: Dict[Tuple[int, str], int], days: List[date]) -> int:
    return sum(1 for d in days if logs.get((habit_id, d.isoformat()), 0) == 1)

def week_grid_dates(days: List[date]) -> List[List[date]]:
    """
    Return 13 rows x 7 cols (weeks x weekdays) covering the 90-day range.
    Week starts Monday (0) .. Sunday (6).
    We pad at start/end with dates outside range but we will render them muted.
    """
    start = days[0]
    end = days[-1]

    # Align to Monday for grid start
    start_monday = start - timedelta(days=start.weekday())
    # Align to Sunday for grid end
    end_sunday = end + timedelta(days=(6 - end.weekday()))

    all_dates = []
    d = start_monday
    while d <= end_sunday:
        all_dates.append(d)
        d += timedelta(days=1)

    # chunk into weeks
    weeks = [all_dates[i:i+7] for i in range(0, len(all_dates), 7)]
    return weeks

def render_cell(symbol: str, label: str, muted: bool = False):
    # simple emoji cell; muted uses smaller opacity via markdown
    if muted:
        st.markdown(f"<div style='opacity:0.35; font-size:18px; line-height:1.2'>{symbol}<br><span style='font-size:11px'>{label}</span></div>", unsafe_allow_html=True)
    else:
        st.markdown(f"<div style='font-size:18px; line-height:1.2'>{symbol}<br><span style='font-size:11px'>{label}</span></div>", unsafe_allow_html=True)

# -----------------------------
# AUTH UI
# -----------------------------
def require_login():
    if "user" not in st.session_state:
        st.session_state.user = None

def login_ui():
    st.title("🧭 90-Tage Habit Tracker")

    tab1, tab2 = st.tabs(["Einloggen", "Registrieren"])
    with tab1:
        u = st.text_input("Username", key="login_u")
        p = st.text_input("Passwort", type="password", key="login_p")
        if st.button("Einloggen", type="primary"):
            user = authenticate_user(u, p)
            if user:
                st.session_state.user = user
                st.rerun()
            else:
                st.error("Login fehlgeschlagen. Username/Passwort prüfen.")

    with tab2:
        u2 = st.text_input("Neuer Username", key="reg_u")
        p2 = st.text_input("Neues Passwort", type="password", key="reg_p")
        if st.button("Account erstellen"):
            ok, msg = create_user(u2, p2)
            (st.success if ok else st.error)(msg)

# -----------------------------
# APP UI
# -----------------------------
def app_ui(user):
    st.title("🧭 90-Tage Habit Tracker")
    st.caption(f"Eingeloggt als: **{user['username']}**")
    if st.button("Logout"):
        st.session_state.user = None
        st.rerun()

    habits = get_habits(user["id"])
    active_habits = [h for h in habits if int(h["is_active"]) == 1]
    active_ids = [int(h["id"]) for h in active_habits]

    days = days_90_window()
    start, end = days[0], days[-1]

    logs = get_logs_for_range(user["id"], [int(h["id"]) for h in habits], start, end)

    # Sidebar: Habit Management
    with st.sidebar:
        st.header("⚙️ Habits verwalten")
        new_name = st.text_input("Neues Habit hinzufügen")
        if st.button("Hinzufügen"):
            ok, msg = add_habit(user["id"], new_name)
            (st.success if ok else st.error)(msg)
            st.rerun()

        st.divider()
        if habits:
            st.subheader("Bestehende Habits")
            for h in habits:
                hid = int(h["id"])

                cols = st.columns([1, 2, 1])
                with cols[0]:
                    active = st.checkbox("aktiv", value=bool(int(h["is_active"])), key=f"act_{hid}")
                with cols[1]:
                    nm = st.text_input("Name", value=h["name"], key=f"name_{hid}")
                with cols[2]:
                    if st.button("🗑️", key=f"del_{hid}"):
                        delete_habit(user["id"], hid)
                        st.rerun()

                if st.button("Speichern", key=f"save_{hid}"):
                    set_habit_active(user["id"], hid, 1 if active else 0)
                    rename_habit(user["id"], hid, nm)
                    st.rerun()
        else:
            st.info("Noch keine Habits. Füge links eins hinzu.")

    # Guard
    if not active_habits:
        st.warning("Du hast keine aktiven Habits. Aktiviere oder erstelle mindestens eins.")
        st.stop()

    # -----------------------------
    # Date selection + checklist
    # -----------------------------
    st.header("✅ Checkliste")
    st.write("Wähle ein Datum (auch zum Nachtragen). **Der Tag wird nur grün, wenn ALLE aktiven Habits erledigt sind.**")

    selected_date = st.date_input(
        "Datum",
        value=date.today(),
        min_value=start,
        max_value=end
    )
    selected_key = selected_date.isoformat()

    changed = False
    for h in active_habits:
        hid = int(h["id"])
        current = logs.get((hid, selected_key), 0) == 1
        val = st.checkbox(h["name"], value=current, key=f"log_{selected_key}_{hid}")
        if val != current:
            upsert_log(user["id"], hid, selected_date, 1 if val else 0)
            changed = True

    if changed:
        st.rerun()

    # Status metrics (today streak is still today-based; selected day shown separately)
    today = date.today()
    today_green = compute_day_green(active_ids, logs, today)
    selected_green = compute_day_green(active_ids, logs, selected_date)
    streak = compute_streak(active_ids, logs)
    reached = (streak >= 90)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Heutiger Status", "🟩 Grün" if today_green else "🟥 Rot")
    c2.metric("Status (gewähltes Datum)", "🟩 Grün" if selected_green else "🟥 Rot")
    c3.metric("Aktueller Streak", f"{streak} / 90")
    c4.metric("Ziel", "✅ Erreicht" if reached else "⏳ Nicht erreicht")

    st.divider()

    # Habit counters
    st.subheader("📌 Counter je Habit (letzte 90 Tage)")
    for h in active_habits:
        hid = int(h["id"])
        cnt = habit_counter_90(hid, logs, days)
        st.write(f"**{h['name']}**: {cnt} / 90")

    st.divider()

    # -----------------------------
    # Grid view toggle
    # -----------------------------
    st.header("🗓️ 90-Tage-Übersicht")
    view = st.radio(
        "Ansicht",
        options=["Wochen-Grid (13×7)", "90-Zellen (9×10)"],
        horizontal=True
    )

    if view == "90-Zellen (9×10)":
        st.write("Grün = alle aktiven Habits an dem Tag erledigt. Rot = mindestens eins fehlt.")
        cells = []
        for d in days:
            green = compute_day_green(active_ids, logs, d)
            symbol = "🟩" if green else "🟥"
            label = d.strftime("%d.%m")
            cells.append((symbol, label))

        rows, cols = 9, 10
        idx = 0
        for _ in range(rows):
            line = ""
            for _ in range(cols):
                sym, lab = cells[idx]
                line += f"{sym} `{lab}`  "
                idx += 1
            st.markdown(line)

    else:
        st.write("Kalender-Grid: Wochenzeilen, Wochentage-Spalten (Mo–So). Tage außerhalb der 90-Tage-Spanne sind ausgegraut.")
        weekdays = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
        header_cols = st.columns(7)
        for i, wd in enumerate(weekdays):
            header_cols[i].markdown(f"**{wd}**")

        weeks = week_grid_dates(days)
        start_range = days[0]
        end_range = days[-1]

        for w in weeks:
            cols = st.columns(7)
            for i, d in enumerate(w):
                muted = not (start_range <= d <= end_range)
                green = compute_day_green(active_ids, logs, d) if not muted else False
                symbol = "🟩" if green else "🟥"
                label = d.strftime("%d.%m")
                with cols[i]:
                    render_cell(symbol, label, muted=muted)

    st.caption("Hinweis: Der Streak zählt *nur* konsektive grüne Tage bis heute. Nachtragen macht die Historie korrekt, aber der Streak richtet sich immer am heutigen Tag aus.")

def main():
    st.set_page_config(page_title="90-Tage Habit Tracker", layout="wide")
    init_db()
    require_login()

    if st.session_state.user is None:
        login_ui()
    else:
        app_ui(st.session_state.user)

if __name__ == "__main__":
    main()