import streamlit as st
import pandas as pd
import json
import os

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
HOURS = [f"{str(h).zfill(2)}:00" for h in range(24)]

GROUPS_FILE = "groups.json"
USERS_FILE = "users.json"

def load_json(file, default):
    if not os.path.exists(file):
        with open(file, "w") as f:
            json.dump(default, f)
    with open(file, "r") as f:
        return json.load(f)

def save_json(file, data):
    with open(file, "w") as f:
        json.dump(data, f, indent=2)

def init_user(name):
    users = load_json(USERS_FILE, {})
    if name not in users:
        users[name] = {"groups": [], "availabilities": {}}
        save_json(USERS_FILE, users)
    return users

def update_availability(name, group, availability):
    users = load_json(USERS_FILE, {})
    users[name]["availabilities"][group] = availability
    save_json(USERS_FILE, users)

def add_group(group_name, creator):
    groups = load_json(GROUPS_FILE, {})
    if group_name not in groups:
        groups[group_name] = {"members": [creator]}
        save_json(GROUPS_FILE, groups)
        users = load_json(USERS_FILE, {})
        users[creator]["groups"].append(group_name)
        save_json(USERS_FILE, users)
    return group_name

def join_group(group_name, username):
    groups = load_json(GROUPS_FILE, {})
    if group_name not in groups:
        return False
    if username not in groups[group_name]["members"]:
        groups[group_name]["members"].append(username)
        save_json(GROUPS_FILE, groups)
    users = load_json(USERS_FILE, {})
    if group_name not in users[username]["groups"]:
        users[username]["groups"].append(group_name)
        save_json(USERS_FILE, users)
    return True

def get_group_availability(group, group_users):
    full_table = pd.DataFrame(0, index=DAYS, columns=HOURS)
    members_available = {(day, hour): [] for day in DAYS for hour in HOURS}

    for user in group_users:
        availability = load_json(USERS_FILE, {}).get(user, {}).get("availabilities", {}).get(group, {})
        for day, hours in availability.items():
            for hour in hours:
                full_table.at[day, hour] += 1
                members_available[(day, hour)].append(user)
    count = len(group_users)
    percent_table = full_table.applymap(lambda x: int((x / count) * 100) if count else 0)
    return percent_table, members_available

def get_color(pct):
    if pct >= 85:
        return "#006400"
    elif pct >= 70:
        return "#228B22"
    elif pct >= 55:
        return "#66CDAA"
    elif pct >= 40:
        return "#CCCC00"
    elif pct >= 25:
        return "#FFA500"
    elif pct >= 10:
        return "#FF6347"
    elif pct > 0:
        return "#B22222"
    return "#E0E0E0"

st.set_page_config(layout="wide")
st.sidebar.title("🔑 Login")
name = st.sidebar.text_input("Enter your name:", value=st.session_state.get("name", ""))
remember = st.sidebar.checkbox("Remember me (browser)", value=True)

if remember and name:
    st.session_state["name"] = name

if not name:
    st.stop()

users = init_user(name)

st.sidebar.title("👥 Groups")
user_groups = users[name]["groups"]

if user_groups:
    selected_group = st.sidebar.selectbox("Select group:", user_groups)
else:
    st.sidebar.info("You are not part of any group yet.")
    new_group = st.sidebar.text_input("Create a new group:")
    if new_group and st.sidebar.button("➕ Create Group"):
        group = add_group(new_group, name)
        st.rerun()

# View and Join groups
all_groups = list(load_json(GROUPS_FILE, {}).keys())
public_groups = [g for g in all_groups if g not in user_groups]
if public_groups:
    with st.sidebar.expander("Join other groups"):
        joinable = st.selectbox("Join group:", public_groups)
        if st.button("✅ Join"):
            if join_group(joinable, name):
                st.success(f"Joined {joinable}")
                st.rerun()

if "selected_group" not in locals():
    st.stop()

st.title("📅 Group Scheduler – Multi-User + Group Availability")
group_members = load_json(GROUPS_FILE, {}).get(selected_group, {}).get("members", [])
st.markdown(f"**Group:** `{selected_group}` | 👥 Members: {len(group_members)}")

tab1, tab2 = st.tabs(["🔄 Update Availability", "📊 View Group Availability"])

with tab1:
    st.subheader("🕒 Select your available hours:")
    availability = {day: [] for day in DAYS}
    for day in DAYS:
        selected = st.multiselect(f"{day}:", HOURS, key=day)
        availability[day] = selected
    if st.button("💾 Save Availability"):
        update_availability(name, selected_group, availability)
        st.success("Availability saved!")

with tab2:
    st.subheader("📈 Group Availability Table")
    table, member_map = get_group_availability(selected_group, group_members)

    min_pct, max_pct = st.slider("Filter by availability %:", 0, 100, (0, 100))
    filtered = table.applymap(lambda x: x if min_pct <= x <= max_pct else None)

    def highlight(val):
        if pd.isna(val):
            return 'background-color: #FFFFFF; color: #FFFFFF'
        color = get_color(val)
        return f'background-color: {color}; color: black; font-weight: bold'

    styled_table = filtered.style.applymap(highlight)
    st.dataframe(styled_table, height=600, use_container_width=True)

    st.caption("Click a cell to view names of available members:")
    selected_day = st.selectbox("Day:", DAYS)
    selected_hour = st.selectbox("Hour:", HOURS)
    names = member_map.get((selected_day, selected_hour), [])
    if names:
        st.info(f"Available at {selected_day} {selected_hour}: {', '.join(names)}")
    else:
        st.warning("No users available at this time.")
