from datetime import date, datetime, timezone
from googleapiclient.discovery import build
from auth import get_credentials
import pandas as pd
import json, time, hashlib, os
import tkinter as tk
import sys
import subprocess
import argparse

from tkinter import Tk
from tkinter.filedialog import askdirectory
from tkinter import simpledialog
from tkcalendar import DateEntry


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
        parts.append(f'time > "{rfc3339(last_time)}"')
    return " AND ".join(parts) if parts else None

def open_file_with_default_app(path):
    """Open a file with the OS default application (Win/macOS/Linux)."""
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.run(["open", path], check=False)
    else:
        subprocess.run(["xdg-open", path], check=False)

def get_drive_activity(max_activities=20000, start_time=None, end_time=None, page_size=100, filter_extra=None):
    """Historical fetch using Drive Activity API with optional time bounds."""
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
    """Incremental poller that appends new events to NDJSON."""
    creds = get_credentials()
    service = build('driveactivity', 'v2', credentials=creds)
    state = load_state(state_file)
    seen = set(state.get("seen", []))
    last_ts = state.get("last_ts")
    try:
        while True:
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

def ask_datetime_range():
    """GUI popup for selecting date range with calendar and time spinboxes."""
    root = tk.Tk()
    root.withdraw()

    win = tk.Toplevel(root)
    win.title("Select time range")

    tk.Label(win, text="Start date:").grid(row=0, column=0, padx=5, pady=5, sticky="e")
    start_date = DateEntry(win, width=12)
    start_date.grid(row=0, column=1, padx=5, pady=5)

    tk.Label(win, text="Start time (HH:MM):").grid(row=0, column=2, padx=5, pady=5, sticky="e")
    start_hour_var = tk.StringVar(value="00")
    start_min_var = tk.StringVar(value="00")
    tk.Spinbox(win, from_=0, to=23, wrap=True, width=3, textvariable=start_hour_var).grid(row=0, column=3, padx=2)
    tk.Spinbox(win, from_=0, to=59, wrap=True, width=3, textvariable=start_min_var).grid(row=0, column=4, padx=2)

    tk.Label(win, text="End date:").grid(row=1, column=0, padx=5, pady=5, sticky="e")
    end_date = DateEntry(win, width=12)
    end_date.grid(row=1, column=1, padx=5, pady=5)

    tk.Label(win, text="End time (HH:MM):").grid(row=1, column=2, padx=5, pady=5, sticky="e")
    end_hour_var = tk.StringVar(value="23")
    end_min_var = tk.StringVar(value="59")
    tk.Spinbox(win, from_=0, to=23, wrap=True, width=3, textvariable=end_hour_var).grid(row=1, column=3, padx=2)
    tk.Spinbox(win, from_=0, to=59, wrap=True, width=3, textvariable=end_min_var).grid(row=1, column=4, padx=2)

    start_enabled = tk.BooleanVar(value=True)
    end_enabled = tk.BooleanVar(value=True)
    tk.Checkbutton(win, text="no start date", variable=start_enabled).grid(row=0, column=5, padx=5)
    tk.Checkbutton(win, text="no end date", variable=end_enabled).grid(row=1, column=5, padx=5)

    result = {"start": None, "end": None}

    def on_ok():
        if start_enabled.get():
            sd = start_date.get_date()
            sh = int(start_hour_var.get() or 0)
            sm = int(start_min_var.get() or 0)
            dt = datetime(sd.year, sd.month, sd.day, sh, sm, tzinfo=timezone.utc)
            result["start"] = dt.isoformat().replace("+00:00", "Z")
        if end_enabled.get():
            ed = end_date.get_date()
            eh = int(end_hour_var.get() or 0)
            em = int(end_min_var.get() or 0)
            dt = datetime(ed.year, ed.month, ed.day, eh, em, tzinfo=timezone.utc)
            result["end"] = dt.isoformat().replace("+00:00", "Z")
        win.destroy()
        root.quit()

    def on_cancel():
        win.destroy()
        root.quit()

    tk.Button(win, text="OK", command=on_ok).grid(row=2, column=3, pady=10)
    tk.Button(win, text="Cancel", command=on_cancel).grid(row=2, column=4, pady=10)

    win.grab_set()
    root.mainloop()
    root.destroy()

    return result["start"], result["end"]


def export_to_csv(activities, output_path):
    """Export activities to CSV at specified path."""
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
    df.to_csv(output_path, index=False)
    print(f"Exported {len(data)} activities to {output_path}")
    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Fetch Google Drive activity logs",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Fetch all activities (max range) and save to CSV
  python get_activity.py -o drive_log.csv

  # Fetch activities for a date range
  python get_activity.py -o oct2024.csv --start 2024-10-01T00:00:00Z --end 2024-11-01T00:00:00Z

  # Start incremental poller (appends to NDJSON every 30s)
  python get_activity.py -p

  # Poll with custom interval and output file
  python get_activity.py -p --poll-interval 60 --poll-output my_events.ndjson

  # Interactive GUI mode (no args)
  python get_activity.py
        """
    )
    
    parser.add_argument('-o', '--output', type=str,
                        help='Output CSV file path (one-time fetch)')
    parser.add_argument('-p', '--poll', action='store_true',
                        help='Run in polling mode (incremental fetch)')
    parser.add_argument('--start', type=str,
                        help='Start time (RFC3339, e.g., 2024-10-01T00:00:00Z)')
    parser.add_argument('--end', type=str,
                        help='End time (RFC3339, e.g., 2024-11-01T00:00:00Z)')
    parser.add_argument('--poll-interval', type=int, default=30,
                        help='Polling interval in seconds (default: 30)')
    parser.add_argument('--poll-output', type=str, default=OUT_NDJSON,
                        help=f'NDJSON output file for polling mode (default: {OUT_NDJSON})')
    parser.add_argument('--max-activities', type=int, default=20000,
                        help='Max activities to fetch in one-time mode (default: 20000)')

    args = parser.parse_args()

    # Mode 1: Polling
    if args.poll:
        print(f"Starting polling mode (interval={args.poll_interval}s, output={args.poll_output})")
        poll_drive_activity(
            poll_seconds=args.poll_interval,
            out_ndjson=args.poll_output
        )
        return

    # Mode 2: One-time fetch with CLI args
    if args.output or args.start or args.end:
        start_time = args.start
        end_time = args.end
        output_path = args.output or f"drive_activity_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"

        print(f"Fetching activities (start={start_time}, end={end_time})")
        activities = get_drive_activity(
            max_activities=args.max_activities,
            start_time=start_time,
            end_time=end_time
        )
        
        csv_path = export_to_csv(activities, output_path)
        open_file_with_default_app(csv_path)
        return

    # Mode 3: Interactive GUI (original behavior)
    print("Running in interactive GUI mode...")
    Tk().withdraw()
    print("Please select a directory to save the CSV file.")
    selected_directory = askdirectory(title="Select Output Folder")
    if not selected_directory:
        print("No directory selected. Exiting.")
        return

    base_name = simpledialog.askstring(
        "File name",
        "Enter a base name for the log file:",
        initialvalue="drive_activity_log",
    )
    if not base_name:
        base_name = "drive_activity_log"

    start, end = ask_datetime_range()
    print(f"Using start={start}, end={end}")

    activities = get_drive_activity(
        max_activities=args.max_activities,
        start_time=start,
        end_time=end,
    )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = os.path.join(selected_directory, f"{base_name}_{timestamp}.csv")
    csv_path = export_to_csv(activities, output_path)
    open_file_with_default_app(csv_path)


if __name__ == '__main__':
    main()