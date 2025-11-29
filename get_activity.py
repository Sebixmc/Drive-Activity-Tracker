from datetime import date, datetime, timezone
from googleapiclient.discovery import build
from auth import get_credentials
import pandas as pd
import json, time, hashlib, os

STATE_FILE = "drive_state.json"
OUT_NDJSON = "drive_events.ndjson"

def rfc3339(dt):
    if isinstance(dt, datetime):
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return dt

def build_time_filter(start_time=None, end_time=None, last_time=None):
    parts = []
    if start_time:
        parts.append(f'time >= "{rfc3339(start_time)}"')
    if end_time:
        parts.append(f'time < "{rfc3339(end_time)}"')
    if last_time:
        # use strict greater-than to avoid reprocessing exact-last if dedupe fails
        parts.append(f'time > "{rfc3339(last_time)}"')
    return " AND ".join(parts) if parts else None

def get_drive_activity(max_activities=20000, start_time=None, end_time=None, page_size=100, filter_extra=None):
    """Fetch activities using Drive Activity API with a time filter (historical or bounded)."""
    creds = get_credentials()
    service = build('driveactivity', 'v2', credentials=creds)
    all_activities = []
    page_token = None

    while True:
        body = {'pageSize': page_size}
        time_filter = build_time_filter(start_time=start_time, end_time=end_time)
        if time_filter:
            if filter_extra:
                body['filter'] = f'({time_filter}) AND ({filter_extra})'
            else:
                body['filter'] = time_filter
        if page_token:
            body['pageToken'] = page_token

        results = service.activity().query(body=body).execute()
        activities = results.get('activities', [])
        all_activities.extend(activities)
        print(f"Retrieved {len(all_activities)} activities so far...")

        if len(all_activities) >= max_activities:
            all_activities = all_activities[:max_activities]
            break

        page_token = results.get('nextPageToken')
        if not page_token:
            break

    print(f"Total activities retrieved: {len(all_activities)}")
    return all_activities

def activity_time(a):
    # Drive Activity may provide 'timestamp' or a timeRange with endTime
    t = a.get('timestamp') or a.get('timeRange', {}).get('endTime')
    return t

def ev_hash(ev):
    return hashlib.sha256(json.dumps(ev, sort_keys=True).encode()).hexdigest()

def load_state(path=STATE_FILE):
    if not os.path.exists(path):
        return {"last_ts": None, "seen": []}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_state(state, path=STATE_FILE):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f)

def append_ndjson(events, out_path=OUT_NDJSON):
    with open(out_path, "a", encoding="utf-8") as out:
        for e in events:
            out.write(json.dumps(e) + "\n")

def poll_drive_activity(poll_seconds=30, state_file=STATE_FILE, out_ndjson=OUT_NDJSON, max_per_poll=500):
    """
    Incremental poller:
    - Stores last processed timestamp in state_file
    - Uses Drive Activity filter 'time > "<last_ts>"' to fetch new items
    - Dedupes with a small seen-hash cache in state_file
    - Appends new raw activities to out_ndjson
    """
    creds = get_credentials()
    service = build('driveactivity', 'v2', credentials=creds)
    state = load_state(state_file)
    seen = set(state.get("seen", []))
    last_ts = state.get("last_ts")
    try:
        while True:
            # build filter to get new events since last_ts
            tf = build_time_filter(last_time=last_ts)
            body = {'pageSize': 100}
            if tf:
                body['filter'] = tf

            results = service.activity().query(body=body).execute()
            activities = results.get('activities', [])
            activities = sorted(activities, key=lambda a: activity_time(a) or "")
            new_events = []
            newest_ts = last_ts
            for a in activities:
                h = ev_hash(a)
                if h in seen:
                    continue
                new_events.append(a)
                seen.add(h)
                t = activity_time(a)
                if t and (newest_ts is None or t > newest_ts):
                    newest_ts = t
                if len(new_events) >= max_per_poll:
                    break

            if new_events:
                append_ndjson(new_events, out_ndjson)
                print(f"Appended {len(new_events)} events to {out_ndjson}")
                # persist state; keep seen size bounded
                state['last_ts'] = newest_ts
                state['seen'] = list(seen)[-5000:]
                save_state(state, state_file)
                last_ts = newest_ts
            else:
                print("No new events")

            time.sleep(poll_seconds)
    except KeyboardInterrupt:
        print("Stopped by user")
        state['seen'] = list(seen)[-5000:]
        save_state(state, state_file)

def export_to_csv(activities, out_csv='drive_activity_log.csv'):
    data = []
    for a in activities:
        time_val = activity_time(a) or 'unknown'
        action = list(a.get('primaryActionDetail', {}).keys())[0] if a.get('primaryActionDetail') else 'unknown'
        actor = (
            a.get('actors', [{}])[0]
            .get('user', {})
            .get('knownUser', {})
            .get('personName', 'unknown')
        )

        target = 'unknown'
        targets = a.get('targets', [])
        if targets and isinstance(targets, list):
            target_info = targets[0]
            if 'driveItem' in target_info:
                target = target_info['driveItem'].get('title', 'unknown')
            elif 'fileComment' in target_info:
                target = target_info['fileComment'].get('parent', {}).get('driveItem', {}).get('title', 'unknown')
            
        data.append({
            'Timestamp': time_val,
            'Action': action,
            'User': actor,
            'Target': target
        })

    df = pd.DataFrame(data)
    df.to_csv(out_csv, index=False)
    print(f"Exported to {out_csv}")

if __name__ == '__main__':
    # Example 1: historical fetch for Oct 2024
    # start = "2025-07-01T00:00:00Z"; end = "2025-11-01T00:00:00Z"
    # activities = get_drive_activity(max_activities=20000, start_time=start, end_time=end)
    # export_to_csv(activities)

    # Example 2: run incremental poller (near real-time). Stops on Ctrl+C
    poll_drive_activity(poll_seconds=5)