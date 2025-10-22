from googleapiclient.discovery import build
from auth import get_credentials
import pandas as pd

def get_drive_activity(max_activities=20000):
    creds = get_credentials()
    service = build('driveactivity', 'v2', credentials=creds)
    
    all_activities = []
    page_token = None

    while True:
        body = {'pageSize': 100}
        if page_token:
            body['pageToken'] = page_token

        results = service.activity().query(body=body).execute()
        activities = results.get('activities', [])
        
        all_activities.extend(activities)
        print(f"Retrieved {len(all_activities)} activities so far...")

        if len(all_activities) >= max_activities:
            print(f"Reached the max of {max_activities} activities. Stopping.")
            all_activities = all_activities[:max_activities]  # Trim any excess
            break

        page_token = results.get('nextPageToken')
        if not page_token:
            break

    print(f"Total activities retrieved: {len(all_activities)}")
    return all_activities

def export_to_csv(activities):
    data = []
    for a in activities:
        time = a.get('timestamp', a.get('timeRange', {}).get('endTime', 'unknown'))
        action = list(a.get('primaryActionDetail', {}).keys())[0] if a.get('primaryActionDetail') else 'unknown'
        actor = (
            a.get('actors', [{}])[0]
            .get('user', {})
            .get('knownUser', {})
            .get('personName', 'unknown')
        )

        # Safe handling for missing driveItem or alternative target types
        target = 'unknown'
        targets = a.get('targets', [])
        if targets and isinstance(targets, list):
            target_info = targets[0]
            if 'driveItem' in target_info:
                target = target_info['driveItem'].get('title', 'unknown')
            elif 'fileComment' in target_info:
                target = target_info['fileComment'].get('parent', {}).get('driveItem', {}).get('title', 'unknown')
            
        data.append({
            'Timestamp': time,
            'Action': action,
            'User': actor,
            'Target': target
        })

    df = pd.DataFrame(data)
    df.to_csv('drive_activity_log.csv', index=False)
    print("Exported to drive_activity_log.csv")

if __name__ == '__main__':
    activities = get_drive_activity(max_activities=20000)
    export_to_csv(activities)

