import os
import re
import pandas as pd
import requests
import urllib3
import json
import datetime
import random

# --- CONFIGURATION ---
GOPHISH_API_KEY = os.getenv('API_KEY')

# Validate API key is set
if not GOPHISH_API_KEY:
    print("❌ Error: API_KEY environment variable is not set.")
    print("\nPlease set your Gophish API key:")
    print("  On macOS/Linux: export API_KEY='your_api_key_here'")
    print("  On Windows: setx API_KEY \"your_api_key_here\"")
    exit(1)

GOPHISH_URL = 'https://127.0.0.1:3333'
GOPHISH_UI_BASE_URL = 'https://127.0.0.1:3333'
FOLDER_PATH = './output'
CONFIG_FILE = 'campaign_config.json'
VERIFY_SSL = False  # Set to True if using a valid certificate

if not VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

headers = {'Authorization': GOPHISH_API_KEY}


def create_groups_for_campaign(campaign_name,config):
    pattern = re.compile(r"output_day_?(\d+)_chunk(\d+)\.csv", re.IGNORECASE)

    file_infos = []
    for filename in os.listdir(FOLDER_PATH):
        match = pattern.match(filename)
        if match:
            file_infos.append({
                'filename': filename,
                'day': int(match.group(1)),
                'chunk': int(match.group(2))
            })

    file_infos.sort(key=lambda x: (x['day'], x['chunk']))
    upload_all = False

    for info in file_infos:
        filename = info['filename']
        day = info['day']
        chunk = info['chunk']
        group_name = f"{campaign_name}-Day{day}-{chunk}"
        file_path = os.path.join(FOLDER_PATH, filename)

        try:
            df = pd.read_csv(file_path, encoding='utf-8')
            df.columns = [col.strip().lower() for col in df.columns]
            expected_cols = ['firstname', 'lastname', 'email', 'position']
            if not all(col in df.columns for col in expected_cols):
                print(f"❌ Missing required columns in {filename}. Skipping.")
                continue

            df = df.fillna('')
            df = df.dropna(subset=['email'])
            df = df[expected_cols]

        except Exception as e:
            print(f"❌ Error reading or cleaning {filename}: {e}")
            continue

        print(f"\n📄 Group: {group_name}")
        print(f"📁 File: {filename}")
        print(f"👥 Total recipients: {len(df)}")
        print("🔍 Preview (first 3 entries):")
        print(df.head(3).to_string(index=False))

        if not upload_all:
            choice = input("\n➡️ Options: [Enter] skip | [u] upload | [a] upload all | [q] quit: ").strip().lower()
            if choice == 'q':
                print("🛑 Quitting.")
                break
            elif choice == 'a':
                upload_all = True
                print("🚀 Uploading all remaining groups...")
            elif choice != 'u':
                print("⏭️ Skipping.\n")
                continue

        # Upload logic (runs if choice was 'u', 'a', or upload_all is True)
        targets = [
            {
                "first_name": row['firstname'].strip(),
                "last_name": row['lastname'].strip(),
                "email": row['email'].strip(),
                "position": row['position'].strip() if row['position'].strip() else "-"
            }
            for _, row in df.iterrows()
        ]

        create_payload = {
            "name": group_name,
            "targets": targets
        }

        if config.get("debug"):
            print("🚀 Payload being sent to Gophish:")
            print(json.dumps(create_payload, indent=2))

        create_response = requests.post(
            f"{GOPHISH_URL}/api/groups/",
            headers={**headers, 'Content-Type': 'application/json'},
            json=create_payload,
            verify=VERIFY_SSL,
            allow_redirects=False
        )

        if create_response.status_code == 201:
            print(f"✅ Group '{group_name}' created with {len(targets)} recipients.")
            print(f"🔗 View in UI: {GOPHISH_UI_BASE_URL}/groups\n")
        else:
            print(f"❌ Failed to create group: {group_name}")
            print(f"Status: {create_response.status_code}")
            try:
                print("Response JSON:", create_response.json())
            except:
                print(f"Response Text: {create_response.text}")

def list_campaigns_by_prefix(prefix):
    try:
        resp = requests.get(f"{GOPHISH_URL}/api/campaigns/", headers=headers, verify=VERIFY_SSL)
        resp.raise_for_status()
        campaigns = resp.json()
    except Exception as e:
        print(f"❌ Failed to fetch campaigns: {e}")
        return

    matching = [c for c in campaigns if c['name'].startswith(prefix)]
    if not matching:
        print(f"✅ No campaigns found with prefix '{prefix}'")
        return

    print(f"\n📋 Campaigns starting with '{prefix}':")
    print("─" * 80)
    
    for c in matching:
        name = c['name']
        status = c['status']
        
        # Show scheduled start date for queued/scheduled campaigns
        start_info = ""
        if status in ['Queued', 'Scheduled', 'Created']:
            # Try different possible field names for launch date
            launch_date = c.get('launch_date') or c.get('send_by_date') or c.get('scheduled_date')
            if launch_date:
                start_info = f" | Scheduled: {launch_date}"
        
        print(f"📌 {name} | Status: {status}{start_info}")
    
    print("─" * 80)
                
def schedule_campaigns_for_groups(campaign_prefix, start_date, end_date, campaigns_per_day, config, gophish_url, api_key, verify_ssl=False):
    headers = {
        'Authorization': api_key,
        'Content-Type': 'application/json'
    }

    # 1. Get all available groups
    groups_resp = requests.get(f"{gophish_url}/api/groups/", headers=headers, verify=verify_ssl)
    groups_resp.raise_for_status()
    all_groups = groups_resp.json()

    # 2. Filter relevant groups
    campaign_groups = sorted(
        [g for g in all_groups if g['name'].startswith(campaign_prefix)],
        key=lambda g: g['name']
    )

    if not campaign_groups:
        print(f"❌ No groups found for prefix '{campaign_prefix}'")
        return

    # 3. Generate launch schedule
    schedule = generate_campaign_schedule(start_date, end_date, campaigns_per_day)
    if len(schedule) < len(campaign_groups):
        print(f"⚠️ Not enough slots for all groups! Only {len(schedule)} slots for {len(campaign_groups)} groups.")
        return

    print(f"📆 Scheduling {len(campaign_groups)} campaigns between {start_date.date()} and {end_date.date()}.\n")

    # 4. Fetch full objects
    template = get_object_by_id(f"{gophish_url}/api/templates/", config["email_template_id"], headers, verify_ssl)
    page = get_object_by_id(f"{gophish_url}/api/pages/", config["landing_page_id"], headers, verify_ssl)
    smtp = get_object_by_id(f"{gophish_url}/api/smtp/", config["smtp_profile_id"], headers, verify_ssl)
    url = config["url"]

    for group_obj, launch_date in zip(campaign_groups, schedule):
        campaign_name = f"{group_obj['name']}-Campaign"

        payload = {
            "name": campaign_name,
            "template": { "name": template["name"] },
            "page": { "name": page["name"] },
            "smtp": { "name": smtp["name"] },
            "url": url,
           "launch_date": launch_date.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "groups": [ { "name": group_obj["name"] } ]
        }

        if config.get("debug"):
            print("\n📤 Payload being sent to Gophish:")
            print(json.dumps(payload, indent=2))

            input("🔍 Press [Enter] to continue and send this campaign...\n")
        else:
            print(f"🚀 Sending campaign '{campaign_name}'...")
        response = requests.post(f"{gophish_url}/api/campaigns/", headers=headers, json=payload, verify=verify_ssl)

        if response.status_code == 201:
            print(f"✅ Campaign '{campaign_name}' scheduled successfully.")
        else:
            print(f"❌ Failed: {campaign_name} | Status: {response.status_code}")
            try:
                print(response.json())
            except:
                print(response.text)

def get_object_by_id(endpoint_url, obj_id, headers, verify_ssl):
    resp = requests.get(endpoint_url, headers=headers, verify=verify_ssl)
    resp.raise_for_status()
    objects = resp.json()
    return next((obj for obj in objects if obj['id'] == obj_id), None)


def fetch_group_with_targets(group_id):
    try:
        resp = requests.get(f"{GOPHISH_URL}/api/groups/{group_id}", headers=headers, verify=VERIFY_SSL)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"❌ Failed to fetch group ID {group_id}: {e}")
        return None

def generate_campaign_schedule(start_date, end_date, per_day):
    current = start_date
    schedule = []
    while current <= end_date:
        if current.weekday() < 5:  # 0-4 = Mon-Fri
            times = random.sample(range(7*60, 9*60 + 30), per_day)
            for t in sorted(times):
                hour, minute = divmod(t, 60)
                launch_time = current.replace(hour=hour, minute=minute, second=0) - datetime.timedelta(hours=2)
                schedule.append(launch_time)
        current += datetime.timedelta(days=1)
    return schedule


def delete_campaign_groups(campaign_prefix, gophish_url, api_key, verify_ssl=True):
    print(f"\n⚠️  You are about to delete all groups with names starting with '{campaign_prefix}'.")

    confirm = input("Type 'DELETE' to confirm, or anything else to cancel: ").strip()
    if confirm != 'DELETE':
        print("❌ Deletion cancelled.")
        return

    try:
        response = requests.get(f"{gophish_url}/api/groups/", headers=headers, verify=verify_ssl)
        response.raise_for_status()
        groups = response.json()
    except Exception as e:
        print(f"❌ Error fetching groups: {e}")
        return

    matching_groups = [g for g in groups if g['name'].startswith(campaign_prefix)]
    if not matching_groups:
        print("✅ No matching groups found to delete.")
        return

    print(f"\n🗑️  The following {len(matching_groups)} group(s) will be deleted:")
    for g in matching_groups:
        print(f" - {g['name']} (ID: {g['id']})")

    confirm_final = input("Final confirmation — type 'YES' to proceed: ").strip()
    if confirm_final != 'YES':
        print("❌ Deletion aborted.")
        return

    for g in matching_groups:
        try:
            del_resp = requests.delete(f"{gophish_url}/api/groups/{g['id']}", headers=headers, verify=verify_ssl)
            if del_resp.status_code == 200:
                print(f"✅ Deleted group: {g['name']}")
            else:
                print(f"❌ Failed to delete group {g['name']} (Status: {del_resp.status_code})")
        except Exception as e:
            print(f"❌ Error deleting group {g['name']}: {e}")

    print("\n✅ Deletion complete.")

def load_or_create_campaign_config(force_update=False):
    config_path = CONFIG_FILE
    required_keys = {"email_template_id", "landing_page_id", "smtp_profile_id", "url"}
    config = {}

    # Load existing config if present
    if os.path.exists(config_path) and not force_update:
        try:
            with open(config_path, 'r') as f:
                config = json.load(f)
            print("📁 Found existing campaign_config.json")
            for key in required_keys:
                val = config.get(key)
                if val:
                    print(f"   ✅ {key}: {val}")
                else:
                    print(f"   ❌ {key}: not set")
        except Exception as e:
            print(f"⚠️  Failed to load config: {e}")
            config = {}

    # Fetch from Gophish if anything is missing
    def fetch_json(name, url):
        try:
            resp = requests.get(url, headers=headers, verify=VERIFY_SSL)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            print(f"❌ Failed to fetch {name}: {e}")
            print(f"   Response: {resp.text if 'resp' in locals() else 'N/A'}")
            return []

    def choose(name, items):
        if not items:
            print(f"❌ No {name} options available.")
            return None
        print(f"\n📂 Select {name}:")
        for i, item in enumerate(items):
            print(f" [{i+1}] {item['name']} (ID: {item['id']})")
        while True:
            try:
                idx = int(input(f"Enter choice [1-{len(items)}]: ").strip()) - 1
                if 0 <= idx < len(items):
                    return items[idx]['id']
            except:
                pass
            print("❌ Invalid selection. Try again.")

    updated = False

    if "email_template_id" not in config:
        templates = fetch_json("email templates", f"{GOPHISH_URL}/api/templates/")
        chosen = choose("email template", templates)
        if chosen:
            config["email_template_id"] = chosen
            updated = True

    if "landing_page_id" not in config:
        pages = fetch_json("landing pages", f"{GOPHISH_URL}/api/pages")
        chosen = choose("landing page", pages)
        if chosen:
            config["landing_page_id"] = chosen
            updated = True

    if "smtp_profile_id" not in config:
        profiles = fetch_json("SMTP profiles", f"{GOPHISH_URL}/api/smtp/")
        chosen = choose("SMTP profile", profiles)
        if chosen:
            config["smtp_profile_id"] = chosen
            updated = True

    if "url" not in config:
        config["url"] = input("🌐 Enter campaign URL (e.g. https://phish.example.com): ").strip()
        updated = True

    # Save only if needed
    if updated:
        try:
            with open(config_path, 'w') as f:
                json.dump(config, f, indent=2)
            print(f"\n✅ Updated configuration saved to {config_path}")
        except Exception as e:
            print(f"⚠️  Failed to save config file: {e}")

    # Final check
    if not required_keys.issubset(config.keys()):
        print("❌ Configuration incomplete. Aborting.")
        return None

    if "debug" not in config:
        config["debug"] = False  # Default to False if not set
    return config


def delete_campaigns_by_prefix(prefix):
    try:
        resp = requests.get(f"{GOPHISH_URL}/api/campaigns/", headers=headers, verify=VERIFY_SSL)
        resp.raise_for_status()
        campaigns = resp.json()
    except Exception as e:
        print(f"❌ Failed to fetch campaigns: {e}")
        return

    matching = [c for c in campaigns if c['name'].startswith(prefix)]
    if not matching:
        print("✅ No campaigns matched the prefix.")
        return

    print(f"\n🗑️ The following campaigns will be deleted:")
    for c in matching:
        print(f" - {c['name']} (ID: {c['id']})")

    if input("Type 'YES' to confirm deletion: ").strip() != "YES":
        print("❌ Aborted.")
        return

    for c in matching:
        try:
            del_resp = requests.delete(f"{GOPHISH_URL}/api/campaigns/{c['id']}", headers=headers, verify=VERIFY_SSL)
            if del_resp.status_code == 200:
                print(f"✅ Deleted: {c['name']}")
            else:
                print(f"❌ Failed to delete {c['name']} (Status: {del_resp.status_code})")
        except Exception as e:
            print(f"❌ Error deleting {c['name']}: {e}")


# --- MAIN MENU ---
def main():
    print("\n📋 Main Menu")
    print("─────────────────────────────")
    print(" [1] ➕ Groups - Add")
    print(" [2] 🗑️  Groups - Delete by prefix (e.g. K1)")
    print(" [3] 🗓️  Campaigns - Schedule")
    print(" [4] ⚙️  Campaigns - Update config")
    print(" [5] 🗑️  Campaigns - Delete by prefix (e.g. K1)")
    print(" [6] 📋 Campaigns - List by prefix")
    print(" [q] ❌ Quit")
    print("─────────────────────────────")

    choice = input("Select an option: ").strip()

    if choice == '1':
        config = load_or_create_campaign_config()
        if not config:
            print("❌ Could not load campaign configuration.")
            return
        campaign_name = input("📝 Enter campaign name (e.g. K1): ").strip()
        create_groups_for_campaign(campaign_name, config)

    elif choice == '2':
        campaign_name = input("📝 Enter campaign name to delete (e.g. K1): ").strip()
        delete_campaign_groups(
            campaign_prefix=f"{campaign_name}-",
            gophish_url=GOPHISH_URL,
            api_key=GOPHISH_API_KEY,
            verify_ssl=VERIFY_SSL
        )
    elif choice == '3':
        campaign_prefix = input("📝 Enter campaign prefix (e.g. K1-): ").strip()
        start = input("📅 Enter start date (YYYY-MM-DD): ").strip()
        end = input("📅 Enter end date (YYYY-MM-DD): ").strip()
        per_day = int(input("📊 How many campaigns per day? ").strip())

        try:
            start_date = datetime.datetime.strptime(start, '%Y-%m-%d')
            end_date = datetime.datetime.strptime(end, '%Y-%m-%d')
            config = load_or_create_campaign_config()
            if not config:
                print("❌ Could not load campaign configuration.")
                return

            schedule_campaigns_for_groups(
                campaign_prefix=campaign_prefix,
                start_date=start_date,
                end_date=end_date,
                campaigns_per_day=per_day,
                config=config,  # ✅ This is now the actual config dictionary
                gophish_url=GOPHISH_URL,
                api_key=GOPHISH_API_KEY,
                verify_ssl=VERIFY_SSL
            )

        except ValueError:
            print("❌ Invalid date format.")
    elif choice == '4':
        config = load_or_create_campaign_config(force_update=True)
    elif choice == '5':
        prefix = input("🗑️ Enter campaign name prefix to delete (e.g. K1): ").strip()
        delete_campaigns_by_prefix(prefix)
    elif choice == '6':
        prefix = input("📝 Enter campaign prefix to list (e.g. K1): ").strip()
        list_campaigns_by_prefix(prefix)
    elif choice.lower() == 'q':
        print("👋 Exiting.")
    else:
        print("❌ Invalid option. Please try again.")


if __name__ == "__main__":
    main()
