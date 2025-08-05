# GroupScheduler_SQL.py
# Run: streamlit run GroupScheduler_SQL.py

from datetime import datetime
from urllib.parse import quote_plus

import pandas as pd
import streamlit as st
from sqlalchemy import (
    create_engine, Column, Integer, String, Boolean, ForeignKey, UniqueConstraint
)
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.exc import IntegrityError
import os

def get_base_url():
    """
    Priority:
    1) Streamlit secrets: APP_BASE_URL (מומלץ בענן)
    2) משתנה סביבה APP_BASE_URL (למקרה שתעדיף env)
    3) ברירת מחדל: localhost
    """
    if "APP_BASE_URL" in st.secrets:
        return st.secrets["APP_BASE_URL"].rstrip("/")
    env_url = os.getenv("APP_BASE_URL")
    if env_url:
        return env_url.rstrip("/")
    return "http://localhost:8501"

# =========================
# Database setup (SQLite)
# =========================
DB_FILE = "scheduler.db"
engine = create_engine(
    f"sqlite:///{DB_FILE}",
    echo=False,
    connect_args={"check_same_thread": False}  # allow access from Streamlit threads
)
Base = declarative_base()
SessionLocal = sessionmaker(bind=engine)

# =========================
# Models
# =========================
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)

class Group(Base):
    __tablename__ = "groups"
    id = Column(Integer, primary_key=True)
    name = Column(String, unique=True, nullable=False)
    created_at = Column(String, default=lambda: datetime.utcnow().isoformat())

class Membership(Base):
    __tablename__ = "memberships"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    __table_args__ = (UniqueConstraint("user_id", "group_id", name="uq_user_group"),)

class Availability(Base):
    __tablename__ = "availability"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    group_id = Column(Integer, ForeignKey("groups.id"), nullable=False)
    day = Column(String, nullable=False)   # 'Sunday'..'Saturday'
    hour = Column(String, nullable=False)  # '00:00'..'23:00'
    is_available = Column(Boolean, default=False)
    __table_args__ = (UniqueConstraint("user_id", "group_id", "day", "hour", name="uq_avail_slot"),)

# Create tables (first time)
Base.metadata.create_all(engine)

# ---- Minimal migration: add groups.created_at if missing ----
def ensure_schema_upgrades():
    with engine.connect() as conn:
        rows = conn.exec_driver_sql("PRAGMA table_info(groups)").fetchall()
        cols = [r[1] for r in rows]  # r[1] is column name
        if "created_at" not in cols:
            conn.exec_driver_sql("ALTER TABLE groups ADD COLUMN created_at TEXT")
            conn.exec_driver_sql("UPDATE groups SET created_at = datetime('now')")

ensure_schema_upgrades()

# =========================
# Constants & helpers
# =========================
DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
HOURS = [f"{h:02}:00" for h in range(24)]

def db() -> SessionLocal:
    return SessionLocal()

def get_or_create_user(s, name: str):
    name = (name or "").strip()
    u = s.query(User).filter_by(name=name).first()
    if u:
        return u
    u = User(name=name)
    s.add(u)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        u = s.query(User).filter_by(name=name).first()
    return u

def create_group(s, group_name: str):
    group_name = group_name.strip()
    if not group_name:
        return None
    g = s.query(Group).filter_by(name=group_name).first()
    if g:
        return g
    g = Group(name=group_name)
    s.add(g)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        g = s.query(Group).filter_by(name=group_name).first()
    return g

def ensure_membership(s, user_id: int, group_id: int):
    m = s.query(Membership).filter_by(user_id=user_id, group_id=group_id).first()
    if m is None:
        s.add(Membership(user_id=user_id, group_id=group_id))
        try:
            s.commit()
        except IntegrityError:
            s.rollback()

def list_user_groups(s, user_id: int):
    return (
        s.query(Group)
        .join(Membership, Membership.group_id == Group.id)
        .filter(Membership.user_id == user_id)
        .order_by(Group.name.asc())
        .all()
    )

def list_group_members(s, group_id: int):
    return (
        s.query(User)
        .join(Membership, Membership.user_id == User.id)
        .filter(Membership.group_id == group_id)
        .order_by(User.name.asc())
        .all()
    )

def save_availability(s, user_id: int, group_id: int, availability: dict):
    """
    availability: {day: set(hours)}
    Upsert each (user, group, day, hour) to is_available True/False
    """
    for day in DAYS:
        selected_hours = availability.get(day, set())
        for hour in HOURS:
            want = hour in selected_hours
            row = (
                s.query(Availability)
                .filter_by(user_id=user_id, group_id=group_id, day=day, hour=hour)
                .first()
            )
            if row:
                if row.is_available != want:
                    row.is_available = want
            else:
                s.add(Availability(
                    user_id=user_id, group_id=group_id, day=day, hour=hour, is_available=want
                ))
    s.commit()

def load_group_matrix(s, group_id: int):
    """Return counts dataframe, names map, total members, submitted members count."""
    members = list_group_members(s, group_id)
    total = len(members)

    counts = pd.DataFrame(0, index=HOURS, columns=DAYS)
    names_map = {(d, h): [] for d in DAYS for h in HOURS}

    if total == 0:
        return counts, names_map, total, 0

    rows = (
        s.query(Availability)
        .filter(Availability.group_id == group_id, Availability.is_available == True)  # noqa: E712
        .all()
    )

    id_to_name = {u.id: u.name for u in members}
    submitted_users = set()

    for r in rows:
        submitted_users.add(r.user_id)
        counts.at[r.hour, r.day] += 1

    slot_users = {}
    for r in rows:
        slot_users.setdefault((r.day, r.hour), set()).add(r.user_id)

    for (day, hour), uids in slot_users.items():
        names_map[(day, hour)] = [id_to_name[uid] for uid in sorted(uids)]

    return counts, names_map, total, len(submitted_users)

def color_by_percent(p: float) -> str:
    # 5% steps, green/yellow/red with darker shades near extremes
    if p >= 0.95: return "#004d00"
    if p >= 0.90: return "#0a6f0a"
    if p >= 0.85: return "#138813"
    if p >= 0.80: return "#1fa31f"
    if p >= 0.75: return "#39b539"
    if p >= 0.70: return "#64c864"
    if p >= 0.65: return "#8edb8e"
    if p >= 0.60: return "#b7ebb7"
    if p >= 0.55: return "#fff59d"
    if p >= 0.50: return "#ffe97a"
    if p >= 0.45: return "#ffdd57"
    if p >= 0.40: return "#ffd033"
    if p >= 0.35: return "#ffc107"
    if p >= 0.30: return "#ffb300"
    if p >= 0.25: return "#ff8a80"
    if p >= 0.20: return "#ff6e6e"
    if p >= 0.15: return "#ff5252"
    if p >= 0.10: return "#ff3b3b"
    if p >= 0.05: return "#ff2222"
    if p >  0.00: return "#ff0d0d"
    return "#eeeeee"

def get_query_params():
    """Compatibility helper for Streamlit versions."""
    try:
        q = st.query_params  # Streamlit >= 1.32
        if isinstance(q, dict):
            return q
    except Exception:
        pass
    try:
        q = st.experimental_get_query_params()  # older versions -> dict[str, list[str]]
        flat = {}
        for k, v in q.items():
            flat[k] = v[0] if isinstance(v, list) and v else v
        return flat
    except Exception:
        return {}

# =========================
# Streamlit UI
# =========================
st.set_page_config(page_title="Group Scheduler (SQLite)", layout="wide")

# Sidebar: login + remember
with st.sidebar:
    st.header("🔑 Login")
    username = st.text_input("Enter your name:").strip()
    remember = st.checkbox("Remember me", value=True)
    if remember and username:
        st.session_state["username"] = username
    if not username and "username" in st.session_state:
        username = st.session_state["username"]

if not username:
    st.info("Enter your name in the sidebar to continue.")
    st.stop()

s = db()
user = get_or_create_user(s, username)

# Handle invite links ?group_id=ID&join=1
q = get_query_params()
group_id_from_link = q.get("group_id")
join_flag = q.get("join")
if group_id_from_link and join_flag == "1":
    try:
        ensure_membership(s, user.id, int(group_id_from_link))
        st.success("You joined the group successfully via invite link.")
    except Exception:
        st.warning("Invalid invite link or group.")

st.title("📅 Group Scheduler – SQLite Edition")

# -------- Groups (create/join/select) --------
st.subheader("Groups")

# Create group
with st.expander("➕ Create a new group"):
    new_group_name = st.text_input("Group name:", key="new_group_name")
    if st.button("Create", key="btn_create_group"):
        if new_group_name.strip():
            g = create_group(s, new_group_name.strip())
            ensure_membership(s, user.id, g.id)
            st.success(f'Group "{g.name}" created and you joined it.')
            st.rerun()

# Join existing by name
all_group_names = [g.name for g in s.query(Group).order_by(Group.name.asc()).all()]
my_groups = list_user_groups(s, user.id)
my_group_names = [g.name for g in my_groups]
joinable = [n for n in all_group_names if n not in my_group_names]

if joinable:
    with st.expander("🔗 Join existing group"):
        join_choice = st.selectbox("Select group:", options=joinable, key="join_select")
        if st.button("Join", key="btn_join_group"):
            g = s.query(Group).filter_by(name=join_choice).first()
            if g:
                ensure_membership(s, user.id, g.id)
                st.success(f"You joined {g.name}.")
                st.rerun()

# Must have at least one group to continue
my_groups = list_user_groups(s, user.id)
if not my_groups:
    st.info("You are not a member of any group yet. Create or join one above.")
    st.stop()

# Select current group
group_options = {g.name: g.id for g in my_groups}
current_group_name = st.selectbox("Select group:", options=list(group_options.keys()))
current_group_id = group_options[current_group_name]

# Share link (local demo)
base_url_default = get_base_url()
base_url = st.text_input("App base URL (for invites):", value=base_url_default)
invite_url = f"{base_url}?group_id={current_group_id}&join=1"
st.write("Invite link (share with friends):")
st.code(invite_url, language="text")
st.markdown(
    f"[Share via WhatsApp](https://wa.me/?text={quote_plus(f'Join our group {current_group_name}: {invite_url}')})"
)

# -------- Tabs: Update availability | View group --------
tab_update, tab_view = st.tabs(["📝 Update My Availability", "📊 Group Availability"])

with tab_update:
    st.markdown(f"**User:** {user.name} | **Group:** {current_group_name}")
    st.caption("Select your available hours (00:00–23:00).")

    # Load current availability
    rows = s.query(Availability).filter_by(user_id=user.id, group_id=current_group_id).all()
    preselected = {day: set() for day in DAYS}
    for r in rows:
        if r.is_available:
            preselected[r.day].add(r.hour)

    new_avail = {}
    for day in DAYS:
        selected = st.multiselect(day, HOURS, default=sorted(preselected[day]), key=f"ms_{day}")
        new_avail[day] = set(selected)

    if st.button("💾 Save Availability"):
        save_availability(s, user.id, current_group_id, new_avail)
        st.success("Saved.")
        st.rerun()

with tab_view:
    st.markdown(f"**Group:** {current_group_name}")
    counts_df, names_map, total_members, submitted_members = load_group_matrix(s, current_group_id)

    st.caption(f"Members: {total_members} | Submitted availability: {submitted_members}")
    if total_members == 0:
        st.info("No members in this group.")
        st.stop()

    percent_df = counts_df / total_members  # 0..1
    min_pct, max_pct = st.slider("Filter by availability range (%)", 0, 100, (0, 100), step=5)

    # Build colorized HTML table with tooltip names
    html = ["<style>td {text-align:center; font-weight:600;}</style>"]
    html.append("<table border='1' cellspacing='0' cellpadding='4'>")
    html.append("<tr><th>Hour ↓ / Day →</th>" + "".join(f"<th>{d}</th>" for d in DAYS) + "</tr>")

    for hour in HOURS:
        cells = [f"<td><b>{hour}</b></td>"]
        for day in DAYS:
            p = float(percent_df.at[hour, day]) if day in percent_df.columns else 0.0
            pct_int = int(round(p * 100))
            if min_pct <= pct_int <= max_pct and pct_int > 0:
                color = color_by_percent(p)
                names = ", ".join(names_map.get((day, hour), []))
                cells.append(f"<td style='background-color:{color}' title='{names}'>{pct_int}%</td>")
            else:
                cells.append("<td style='background-color:#f5f5f5'>—</td>")
        html.append("<tr>" + "".join(cells) + "</tr>")

    html.append("</table>")
    st.components.v1.html("\n".join(html), height=650, scrolling=True)

    st.markdown("#### Who is available at a specific time?")
    c1, c2 = st.columns(2)
    with c1:
        sel_day = st.selectbox("Day", DAYS, key="ins_day")
    with c2:
        sel_hour = st.selectbox("Hour", HOURS, key="ins_hour")
    names = names_map.get((sel_day, sel_hour), [])
    if names:
        st.info(f"Available at **{sel_day} {sel_hour}**: {', '.join(names)}")
    else:
        st.warning("No one is available for that slot.")


