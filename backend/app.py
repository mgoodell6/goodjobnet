from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
import pygsheets
import datetime
import os
import traceback
import json
import time
import re
import sqlite3
import math
import csv
import io
import urllib.request
import urllib.parse
import gc as garbage_collector
import threading
import atexit
from werkzeug.security import generate_password_hash, check_password_hash
from collections import defaultdict


frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'frontend', 'dist'))
app = Flask(__name__, static_folder=frontend_dir, static_url_path='/static_dist')
CORS(app)

# Configuration
# Assuming credentials.json is in the parent directory (same as JobEntryForm)
SERVICE_ACCOUNT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'JobEntryForm', 'credentials.json')

if not os.path.exists(SERVICE_ACCOUNT_FILE):
    # Fallback to current directory if not found
    SERVICE_ACCOUNT_FILE = os.path.join(os.path.dirname(__file__), 'credentials.json')

SPREADSHEET_ID_MASTER_JOBBANK = '1NxDQTta3xvch5jn_j-DpWvGg0zRfJhpGnLv9rFQxw6I'
SPREADSHEET_ID_JOBS = '1YIGS6DRmnEH3be9TG59nFVhGee2DVcc4MaaXFhKgSic'
WORKSHEET_NAME_JOBS = 'Sheet1'
SPREADSHEET_NAME_SEEKERS = 'GoodJobNet_JobSeekers' # Name of new sheet to create
WORKSHEET_NAME_SEEKERS = 'Sheet1'
SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT = '1khmTUewP3EJremrR388R4-rjLZ8ej0RcnGyCfLFYpuY'
SPREADSHEET_ID_PHONE_VERIFICATION = '1aUTms82Rgci168ATaD7XcyU1SFUjjnq4HxamxRJtFQw'
SPREADSHEET_ID_HOT_JOBS_MAP = '1IlSEHWOyN7fr0osR4IMEyhc-UvxGCI7bUtbTbCRUBlY'
SPREADSHEET_ID_USAGE_TRACKING = '1tGEEXUo5AIV1H0vMsiDGS9ImzbJ5sRfDaphOAVXvGvY'  # GoodJobNet_Usage
DRIVE_DOC_ID_COMBINED_EMAILS = '1Hc-dRoQtzFILVlT0P9FdjYy8-M2pT-Ou'
SPREADSHEET_ID_EMAIL_JOB_EXTRACTION = '13TwWdn8CiQraujoVddsalVC5uTuP84xAe-jixsj0KVo'
DEEPINFRA_API_KEY = os.environ.get('DEEPINFRA_API_KEY', '')
DEEPINFRA_MODEL = os.environ.get('DEEPINFRA_MODEL', 'Qwen/Qwen2.5-72B-Instruct')
WORKSHEET_NAME_JOBSEEKER_USAGE = 'JobSeekerUsage'
WORKSHEET_NAME_EMPLOYMENT_CENTER_USAGE = 'EmploymentCenterUsage'


_gsheets_client = None

# Global In-Memory Cache
_cache = {}
CACHE_TTL = 300 # 5 minutes

def get_cached_data(key, fetch_fn, ttl=CACHE_TTL):
    now = time.time()
    if key in _cache and (now - _cache[key]['timestamp']) < ttl:
        return _cache[key]['data']
    try:
        data = fetch_fn()
        _cache[key] = {
            'timestamp': now,
            'data': data
        }
        return data
    except Exception as e:
        print(f"Error fetching data for cache key {key}: {e}")
        if key in _cache:
            print(f"Returning stale cache for key: {key}")
            return _cache[key]['data']
        raise e

def invalidate_cache(key=None):
    global _cache
    if key:
        if key in _cache:
            del _cache[key]
            print(f"Invalidated cache key: {key}")
    else:
        _cache.clear()
        print("Invalidated entire cache")

def parse_date_string(date_str):
    if not date_str:
        return None
    d_str = str(date_str).strip().split(" ")[0]
    if not d_str:
        return None
    formats = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y"]
    for fmt in formats:
        try:
            return datetime.datetime.strptime(d_str, fmt)
        except ValueError:
            continue
    return None

# ZIP Code Distance Helpers
_zip_cache = {}

def get_zip_coordinates(zip_code):
    zip_str = str(zip_code).strip()[:5]
    if not zip_str.isdigit():
        return None
    if zip_str in _zip_cache:
        return _zip_cache[zip_str]
        
    db_path = os.path.join(os.path.dirname(__file__), "zips.db")
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        cursor.execute("SELECT lat, lon FROM zips WHERE zip = ?", (zip_str,))
        row = cursor.fetchone()
        if row:
            coords = (row[0], row[1])
            _zip_cache[zip_str] = coords
            return coords
        else:
            _zip_cache[zip_str] = None
    except Exception as e:
        print(f"Error querying ZIP {zip_str}: {e}")
    finally:
        if conn:
            conn.close()
    return None


def calculate_distance(lat1, lon1, lat2, lon2):
    R = 3958.8  # Earth radius in miles
    try:
        lat1, lon1, lat2, lon2 = map(math.radians, [float(lat1), float(lon1), float(lat2), float(lon2)])
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = math.sin(dlat / 2)**2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2)**2
        c = 2 * math.asin(math.sqrt(a))
        return R * c
    except (ValueError, TypeError, ZeroDivisionError):
        return float('inf')


FL_CITY_ZIPS = {
    "orlando": "32801",
    "kissimmee": "34741",
    "kissmmee": "34741",
    "davenport": "33837",
    "st cloud": "34769",
    "st. cloud": "34769",
    "saint cloud": "34769",
    "leesburg": "34748",
    "haines city": "33844",
    "belle isle": "32809",
    "windermere": "34786",
    "winter garden": "34787",
    "wintergarden": "34787",
    "winter park": "32789",
    "oviedo": "32765",
    "longwood": "32750",
    "altamonte springs": "32701",
    "alt spring": "32701",
    "altamonte": "32701",
    "ocoee": "34761",
    "lake hamilton": "33851",
    "miami": "33101",
    "coral springs": "33065",
    "palm bay": "32905",
    "live oak": "32064",
    "williamsburg": "32821",
    "apopka": "32703",
    "sanford": "32771",
    "clermont": "34711",
    "deltona": "32725",
    "daytona beach": "32114",
    "lakeland": "33801",
    "tampa": "33602",
    "deland": "32720",
    "poinciana": "34759",
    "groveland": "34736",
    "minneola": "34715",
    "mount dora": "32757",
    "tavares": "32778",
    "eustis": "32726",
    "casselberry": "32707",
    "maitland": "32751",
    "lake mary": "32746",
    "the villages": "32159",
    "lady lake": "32159",
    "ocala": "34470",
    "wildwood": "34785",
    "howey-in-the-hills": "34737",
    "fruitland park": "34731"
}

def resolve_zip(zip_val, city_val=""):
    """Returns a valid 5-digit zip code if present, otherwise falls back to a representative zip for known cities."""
    clean_zip = str(zip_val or "").strip()
    if clean_zip.endswith(".0"):
        clean_zip = clean_zip[:-2]
    clean_zip = clean_zip[:5]
    if clean_zip.isdigit() and len(clean_zip) == 5:
        return clean_zip
    clean_city = str(city_val or "").strip().lower()
    return FL_CITY_ZIPS.get(clean_city, "")


# Helper functions for loose job type matching
def clean_and_tokenize(s):
    s = str(s).lower().strip()
    # replace punctuation/separators
    for char in ['/', '-', '&', '(', ')', '.', ',', '_']:
        s = s.replace(char, ' ')
    # normalize spelling
    s = s.replace("warehouseing", "warehousing")
    words = s.split()
    
    cleaned = []
    for w in words:
        # simple stemmer
        if w.endswith('ies'):
            w = w[:-3] + 'y'
        elif w.endswith('ying'):
            w = w[:-4] + 'y'
        elif w.endswith('ing'):
            w = w[:-3]
        elif w.endswith('ers'):
            w = w[:-3]
        elif w.endswith('er'):
            w = w[:-2]
        elif w.endswith('es'):
            w = w[:-2]
        elif w.endswith('s') and not w.endswith('ss'):
            w = w[:-1]
        if len(w) > 1:
            cleaned.append(w)
    return cleaned

def is_loose_match(seeker_job, bank_job):
    seeker_words = clean_and_tokenize(seeker_job)
    bank_words = clean_and_tokenize(bank_job)
    
    if not seeker_words or not bank_words:
        return False
        
    for sw in seeker_words:
        for jw in bank_words:
            if sw == jw:
                return True
            # Refined check to avoid common false positives from generic words
            if sw in ['care', 'house', 'part'] or jw in ['care', 'house', 'part']:
                continue
            if len(sw) >= 4 and sw in jw:
                return True
            if len(jw) >= 4 and jw in sw:
                return True
    return False

def matches_name_loose(query_name, seeker_name):
    import difflib
    q = str(query_name).lower().strip()
    s = str(seeker_name).lower().strip()
    if not q or not s:
        return False
    if q in s or s in q:
        return True
    
    q_words = [w for w in q.split() if w]
    s_words = [w for w in s.split() if w]
    if not q_words or not s_words:
        return False
        
    all_matched = True
    for qw in q_words:
        word_matched = False
        for sw in s_words:
            if qw == sw or qw in sw or sw in qw:
                word_matched = True
                break
            if len(qw) >= 3 and len(sw) >= 3:
                if difflib.SequenceMatcher(None, qw, sw).ratio() >= 0.75:
                    word_matched = True
                    break
        if not word_matched:
            all_matched = False
            break
    return all_matched

def rows_to_dicts(headers, data_rows):
    header_indices = {}
    for idx, h in enumerate(headers):
        if not h or not str(h).strip():
            continue
        h_clean = str(h).strip()
        if h_clean not in header_indices:
            header_indices[h_clean] = idx
            
    records = []
    for row in data_rows:
        record = {}
        for h_name, col_idx in header_indices.items():
            if col_idx < len(row):
                val = str(row[col_idx]).strip()
                if val.lower() == 'nan':
                    val = ""
                record[h_name] = val
            else:
                record[h_name] = ""
        records.append(record)
    return records

# Cached Sheets Helpers
def get_seekers_records():
    def fetch_seekers():
        # 1. Try opening via pygsheets and service account (preferred)
        try:
            gc = get_gsheets_client()
            sh = gc.open_by_key(SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT)
            wks = sh.sheet1
            all_values = wks.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
            if not all_values:
                return []
            headers = all_values[0]
            records = rows_to_dicts(headers, all_values[1:])
            print(f"Successfully fetched {len(records)} seekers via pygsheets")
            return records
        except Exception as e:
            print(f"Failed to fetch seekers via pygsheets: {e}")
            
        # 2. Try fetching via public CSV export as fallback
        try:
            url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT}/export?format=csv"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=10) as response:
                csv_data = response.read().decode('utf-8')
            reader = csv.reader(io.StringIO(csv_data))
            all_values = list(reader)
            if not all_values:
                return []
            headers = all_values[0]
            records = rows_to_dicts(headers, all_values[1:])
            print(f"Successfully fetched {len(records)} seekers via fallback CSV URL")
            return records
        except Exception as e2:
            print(f"Failed to fetch seekers via fallback CSV URL: {e2}")
            raise e2
            
    return get_cached_data('seekers_records', fetch_seekers)

def get_master_jobs_records():
    def fetch_master_jobs():
        gc = get_gsheets_client()
        try:
            sh = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
        except Exception:
            sh = gc.open_by_key(SPREADSHEET_ID_JOBS)
        try:
            wks = sh.worksheet_by_title("Destinations")
        except Exception:
            wks = sh.sheet1
        return wks.get_all_records()
    return get_cached_data('master_jobs_records', fetch_master_jobs)

def get_phone_verification_records():
    def fetch_phone_verification():
        gc = get_gsheets_client()
        sh = gc.open_by_key(SPREADSHEET_ID_PHONE_VERIFICATION)
        wks = sh.sheet1
        return wks.get_all_records()
    return get_cached_data('phone_verification_records', fetch_phone_verification)

def get_new_jobs_records():
    def fetch_new_jobs():
        gc = get_gsheets_client()
        sh = gc.open_by_key(SPREADSHEET_ID_JOBS)
        return {
            'records': sh.sheet1.get_all_records(),
            'url': sh.url
        }
    return get_cached_data('new_jobs_records', fetch_new_jobs)

def get_new_seekers_records():
    def fetch_new_seekers():
        gc = get_gsheets_client()
        sh = gc.open_by_key("1dY7BsSBTt1lyfGYWvCQKdCicpm4Rgcd4fMyEcNlaSr4")
        return {
            'count': len(sh.sheet1.get_all_records()),
            'url': sh.url
        }
    return get_cached_data('new_seekers_records', fetch_new_seekers)

def get_users_records():
    def fetch_users():
        gc = get_gsheets_client()
        try:
            sh = gc.open("GoodJobNet_Users")
            wks = sh.worksheet_by_title("Users")
            return wks.get_all_records()
        except (pygsheets.SpreadsheetNotFound, pygsheets.WorksheetNotFound):
            return []
    return get_cached_data('users_records', fetch_users)


def get_row_field(row, field_name, default=""):
    # Define mapping of logical fields to all possible spreadsheet column headers
    field_mapping = {
        "company_name": ["Name", "Company Name"],
        "company_street": ["Address", "company_street", "Street"],
        "company_city": ["City", "County", "company_city"],
        "company_state": ["State", "company_state"],
        "company_zip": ["Zip", "Zipcode", "Zip Code", "company_zip", "Zip code"],
        "career_website": ["Career Page", "Company Career Website", "Career Website", "Website"],
        "contact_name": ["Hiring Contact", "Hiring Contact Name", "Contact Name", "Contact", "Hiring Contract Name", "contact_name"],
        "contact_phone": ["Hiring Contact Phone", "Contact Phone", "Phone", "contact_phone"],
        "contact_email": ["Hiring Contact email", "Hiring Contact Email", "Contact Email", "Email Address", "contact_email", "email"],
        "available_jobs": ["Available Jobs", "Availible Jobs", "Job Title", "available_jobs"],
        "notes": ["General Notes", "Any additional Notes", "Notes", "notes"],
        "special_considerations": ["Special Considerations", "Special Consideration", "special_considerations", "special_consideration"],
        "currently_hiring": ["Currently Hiring", "TRUE ", "currently_hiring"],
        "date_verified": ["Date last verified", "Date data verified", "Date Entered", "Last Date Contacted", "Date"],
        "validated_by": ["Validated/Entered By (Name)", "validated/entered by (name)", "Validated by", "validated by", "Validated By"],
        "seekers_looking": [
            "Number of Job Seekers looking for this type of employment",
            "Number of Job Seekers",
            "Job Seekers",
            "Interested Seekers",
            "Seekers looking",
            "seekers_looking",
            "Seekers"
        ]
    }
    
    possible_keys = field_mapping.get(field_name, [field_name])
    for k in possible_keys:
        if k in row:
            return row[k]
            
    # Fallback to case-insensitive match
    lower_possible = [k.lower().strip() for k in possible_keys]
    for rk, rv in row.items():
        rk_str = str(rk).lower().strip()
        if rk_str in lower_possible:
            return rv
            
    return default


# Adzuna ToS compliance: job listings sourced from Adzuna must be labeled
def apply_adzuna_label(row, notes_val):
    try:
        validated_by = str(get_row_field(row, "validated_by") or "").strip().lower()
        notes_str = str(notes_val or "")
        if 'adzuna' in validated_by and '[source: adzuna]' not in notes_str.lower():
            label = "[Source: Adzuna]"
            return f"{notes_str} {label}".strip() if notes_str.strip() else label
    except Exception:
        pass
    return notes_val


# Authentication helper
def get_gsheets_client():
    global _gsheets_client
    if _gsheets_client is None:
        if "GOOGLE_CREDENTIALS" in os.environ:
            try:
                _gsheets_client = pygsheets.authorize(service_account_env_var='GOOGLE_CREDENTIALS')
            except Exception as e:
                # Print to server logs for debugging
                print("Failed to authorize using GOOGLE_CREDENTIALS env var:", str(e))
                # Fallback to local file if needed (mostly for local development with both set)
                _gsheets_client = pygsheets.authorize(service_file=SERVICE_ACCOUNT_FILE)
        else:
            _gsheets_client = pygsheets.authorize(service_file=SERVICE_ACCOUNT_FILE)
    return _gsheets_client

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve(path):
    if path.startswith("api/"):
        return jsonify({"success": False, "error": "API route not found"}), 404
        
    if path != "" and os.path.exists(os.path.join(app.static_folder, path)):
        return send_from_directory(app.static_folder, path)
    else:
        return send_from_directory(app.static_folder, 'index.html')

@app.route('/api/submit-job', methods=['POST'])
def submit_job():
    try:
        data = request.json
        if not data:
            return jsonify({"success": False, "error": "No data provided"}), 400

        jobs_raw = data.get("available_jobs", "")
        if jobs_raw:
            jobs_list = [j.strip() for j in jobs_raw.split('\n') if j.strip()]
            available_jobs_str = ", ".join(jobs_list)
        else:
            available_jobs_str = ""

        current_date = datetime.datetime.now().strftime("%Y-%m-%d")
        submitter_name = (data.get("entered_by_name") or data.get("submitter_name") or "").strip()

        # Handle special considerations
        special_cons_raw = data.get("special_considerations", "")
        if isinstance(special_cons_raw, list):
            special_cons_str = ", ".join([str(s).strip() for s in special_cons_raw if str(s).strip()])
        elif isinstance(special_cons_raw, str):
            special_cons_str = special_cons_raw.strip()
        else:
            special_cons_str = ""

        try:
            gc = get_gsheets_client()
            sh = gc.open_by_key(SPREADSHEET_ID_JOBS)
            wks = sh.worksheet_by_title(WORKSHEET_NAME_JOBS)

            # Retrieve headers from sheet to ensure accurate column mapping
            headers = wks.get_row(1)
            while headers and not str(headers[-1]).strip():
                headers.pop()

            field_mapping = {
                "name": data.get("company_name", ""),
                "company name": data.get("company_name", ""),
                "address": data.get("company_street", ""),
                "company_street": data.get("company_street", ""),
                "street": data.get("company_street", ""),
                "city": data.get("company_city", ""),
                "company_city": data.get("company_city", ""),
                "state": data.get("company_state", ""),
                "company_state": data.get("company_state", ""),
                "zip": data.get("company_zip", ""),
                "zipcode": data.get("company_zip", ""),
                "zip code": data.get("company_zip", ""),
                "company_zip": data.get("company_zip", ""),
                "hiring contact": data.get("contact_name", ""),
                "hiring contact name": data.get("contact_name", ""),
                "contact name": data.get("contact_name", ""),
                "hiring contact phone": data.get("contact_phone", ""),
                "contact phone": data.get("contact_phone", ""),
                "hiring contact email": data.get("contact_email", ""),
                "contact email": data.get("contact_email", ""),
                "currently hiring": "TRUE" if data.get("currently_hiring", "Yes") == "Yes" else "FALSE",
                "available jobs": available_jobs_str,
                "company type / industry": data.get("company_type", ""),
                "company type": data.get("company_type", ""),
                "career page": data.get("career_website", ""),
                "career website": data.get("career_website", ""),
                "special considerations": special_cons_str,
                "special consideration": special_cons_str,
                "general notes": data.get("notes", ""),
                "notes": data.get("notes", ""),
                "date last verified": current_date,
                "date entered": current_date,
                "validated/entered by (name)": submitter_name,
                "validated by": submitter_name,
                "entered by": submitter_name,
                "entered by - name": submitter_name,
                "ward": data.get("submitter_ward", ""),
                "stake": data.get("submitter_stake", ""),
                "phone": data.get("submitter_phone") or data.get("contact_phone", ""),
                "email": data.get("submitter_email") or data.get("contact_email", "")
            }

            if headers:
                row_data = [field_mapping.get(str(h).strip().lower(), "") for h in headers]
            else:
                row_data = [
                    data.get("company_name", ""),
                    data.get("company_street", ""),
                    data.get("company_city", ""),
                    data.get("company_state", ""),
                    data.get("company_zip", ""),
                    data.get("contact_name", ""),
                    data.get("contact_phone", ""),
                    data.get("contact_email", ""),
                    "TRUE" if data.get("currently_hiring", "Yes") == "Yes" else "FALSE",
                    available_jobs_str,
                    data.get("company_type", ""),
                    data.get("career_website", ""),
                    special_cons_str,
                    data.get("notes", ""),
                    "",  # Number of Job Seekers looking for this type of employment
                    current_date,  # Date last verified
                    submitter_name,  # Validated/Entered By (Name)
                    "",  # Requries Action
                    "",  # Full Address (do not enter this manually)
                    submitter_name,  # Entered by - Name
                    data.get("submitter_ward", ""),
                    data.get("submitter_stake", ""),
                    data.get("submitter_phone") or data.get("contact_phone", ""),
                    data.get("submitter_email") or data.get("contact_email", "")
                ]

            col1_vals = wks.get_col(1, include_tailing_empty=False)
            next_row = len(col1_vals) + 1
            if next_row > wks.rows:
                wks.add_rows(next_row - wks.rows + 10)
            wks.update_values(crange=f'A{next_row}', values=[row_data])
            invalidate_cache('new_jobs_records')
            invalidate_cache('master_jobs_records')
            return jsonify({"success": True, "message": "Job successfully added to Google Sheets!"})
        except Exception as e:
            print(traceback.format_exc())
            return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()



@app.route('/api/search-jobs', methods=['POST'])
def search_jobs():
    data = request.json
    search_type = data.get("search_type", "type-location")
    company_name = data.get("company_name", "").strip()
    
    if search_type == "company":
        try:
            all_records = get_master_jobs_records()
            recent = []
            older = []
            three_weeks_ago = datetime.datetime.now().date() - datetime.timedelta(days=21)
            for row in all_records:
                company = get_row_field(row, "company_name")
                row_company = str(company).strip().lower()
                if company_name.lower() in row_company:
                    address_val = get_row_field(row, "company_street")
                    city_val = get_row_field(row, "company_city")
                    state_val = get_row_field(row, "company_state", "FL")
                    location = f"{address_val}, {city_val}, {state_val}".strip(", ")
                    
                    is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
                    is_currently_hiring = is_hiring_val in ["TRUE", "YES", "1", "Y"]
                    
                    role_val = get_row_field(row, "available_jobs") or "Various"
                    career_website = get_row_field(row, "career_website")
                    notes_val = apply_adzuna_label(row, get_row_field(row, "notes"))
                    date_verified_str = str(get_row_field(row, "date_verified")).strip()
                    date_obj = parse_date_string(date_verified_str) if date_verified_str else None
                    is_verified_recently = (date_obj is not None and date_obj.date() >= three_weeks_ago)
                    
                    job_entry = {
                        "company": company or "Unknown",
                        "role": role_val,
                        "location": location,
                        "distance": "",
                        "career_website": career_website,
                        "notes": notes_val,
                        "date_verified": date_verified_str,
                        "special_considerations": get_row_field(row, "special_considerations")
                    }
                    if is_currently_hiring and is_verified_recently:
                        recent.append(job_entry)
                    else:
                        older.append(job_entry)
            return jsonify({
                "success": True,
                "results": {
                    "recent": recent,
                    "older": older
                }
            })
        except Exception as e:
            print(traceback.format_exc())
            return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
        finally:
            garbage_collector.collect()

    raw_job_types = data.get("job_types", [])
    if isinstance(raw_job_types, str):
        raw_job_types = [raw_job_types]
    elif not isinstance(raw_job_types, list):
        raw_job_types = []
    job_types = []
    for jt in raw_job_types:
        for part in str(jt).split(","):
            cleaned = part.strip()
            if cleaned:
                job_types.append(cleaned)
    special_considerations = data.get("special_considerations", [])
    if isinstance(special_considerations, str):
        special_considerations = [s.strip() for s in special_considerations.split(",") if s.strip()]
    elif isinstance(special_considerations, list):
        special_considerations = [str(s).strip() for s in special_considerations if str(s).strip()]
    else:
        special_considerations = []

    location_mode = data.get("location_mode", "distance")
    target_zipcode = data.get("zipcode", "").strip()
    address = data.get("address", "")
    radius = data.get("radius", 20)
    
    try:
        radius = float(radius)
    except (ValueError, TypeError):
        radius = 20.0
        
    target_zip_5 = None
    if location_mode == "zipcode" and target_zipcode:
        import re
        zip_match = re.search(r'\b\d{5}\b', target_zipcode)
        if zip_match:
            target_zip_5 = zip_match.group(0)
        else:
            target_zip_5 = target_zipcode[:5]

    origin_zip = None
    if location_mode != "zipcode" and address and address.strip():
        import re
        zip_match = re.search(r'\b\d{5}\b', address)
        if zip_match:
            origin_zip = zip_match.group(0)
            
    try:
        all_records = get_master_jobs_records()
        
        recent = []
        older = []
        
        now_date = datetime.datetime.now().date()
        two_years_ago = now_date - datetime.timedelta(days=730)
        three_weeks_ago = now_date - datetime.timedelta(days=21)
        
        for row in all_records:
            company = get_row_field(row, "company_name")
            role = get_row_field(row, "available_jobs")
            address_val = get_row_field(row, "company_street")
            city_val = get_row_field(row, "company_city")
            state_val = get_row_field(row, "company_state", "FL")
            zip_val = get_row_field(row, "company_zip")
            career_website = get_row_field(row, "career_website")
            notes_val = apply_adzuna_label(row, get_row_field(row, "notes"))
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
            date_verified_str = str(get_row_field(row, "date_verified")).strip()
            
            is_currently_hiring = is_hiring_val in ["TRUE", "YES", "1", "Y"]
            
            # Filter by company name if provided
            if company_name:
                row_company = str(company).strip().lower()
                if company_name.lower() not in row_company:
                    continue
                
            # Filter by job type
            row_job_type = str(role)
            if job_types and row_job_type not in job_types and "Other" not in job_types:
                match = False
                for jt in job_types:
                    if jt.lower() in row_job_type.lower():
                        match = True
                        break
                if not match:
                    continue

            # Filter by special considerations
            if special_considerations:
                row_sc = str(get_row_field(row, "special_considerations") or "").strip().lower()
                sc_match = False
                for sc in special_considerations:
                    sc_lower = sc.lower()
                    if "entry level" in sc_lower and "entry level" in row_sc:
                        sc_match = True
                        break
                    elif "background" in sc_lower and "background" in row_sc:
                        sc_match = True
                        break
                    elif "limited english" in sc_lower and "limited english" in row_sc:
                        sc_match = True
                        break
                    elif sc_lower in row_sc:
                        sc_match = True
                        break
                if not sc_match:
                    continue
            
            # Check location filters
            dist_miles = float('inf')
            formatted_dist = ""

            if location_mode == "zipcode":
                if not target_zip_5:
                    continue
                job_zip_val = str(zip_val).strip()
                if job_zip_val.endswith('.0'):
                    job_zip_val = job_zip_val[:-2]
                import re
                job_zip_match = re.search(r'\b\d{5}\b', job_zip_val)
                if not job_zip_match:
                    continue
                job_zip_5 = job_zip_match.group(0)
                if job_zip_5 != target_zip_5:
                    continue
                dist_miles = 0.0
                formatted_dist = f"0.0 miles ({job_zip_5})"
            elif origin_zip:
                import re
                job_zip_val = str(zip_val).strip()
                if job_zip_val.endswith('.0'):
                    job_zip_val = job_zip_val[:-2]
                job_zip_match = re.search(r'\b\d{5}\b', job_zip_val)
                if not job_zip_match:
                    continue
                job_zip_5 = job_zip_match.group(0)
                
                if job_zip_5 == origin_zip:
                    dist_miles = 0.0
                else:
                    try:
                        coords1 = get_zip_coordinates(origin_zip)
                        coords2 = get_zip_coordinates(job_zip_5)
                        if coords1 and coords2:
                            dist_miles = calculate_distance(coords1[0], coords1[1], coords2[0], coords2[1])
                    except Exception:
                        pass
                
                if dist_miles > radius:
                    continue
                formatted_dist = f"{round(dist_miles, 1)} miles"
            
            location = f"{address_val}, {city_val}, {state_val}".strip(", ")
            
            job_entry = {
                "company": company or "Unknown",
                "role": role or "Various",
                "location": location,
                "distance": formatted_dist,
                "career_website": career_website,
                "notes": notes_val,
                "date_verified": date_verified_str,
                "special_considerations": get_row_field(row, "special_considerations")
            }
            
            # Check verification date
            date_obj = parse_date_string(date_verified_str) if date_verified_str else None
            if date_obj and date_obj.date() < two_years_ago:
                continue
                    
            is_verified_recently = (date_obj is not None and date_obj.date() >= three_weeks_ago)
            if is_currently_hiring and is_verified_recently:
                recent.append(job_entry)
            else:
                older.append(job_entry)
                
        # Sort results by distance if distance filter is active
        if origin_zip:
            def sort_key(x):
                try:
                    return float(x["distance"].split(" ")[0])
                except:
                    return float('inf')
            recent.sort(key=sort_key)
            older.sort(key=sort_key)
                
        return jsonify({
            "success": True, 
            "results": {
                "recent": recent,
                "older": older
            }
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/dashboard-stats', methods=['GET'])
def dashboard_stats():
    try:
        # 1. Get stats from Master JobBank
        all_records = get_master_jobs_records()
        
        now = datetime.datetime.now()
        unverified_jobseekers_count = 0
        unverified_no_career_count = 0
        
        STANDARD_TYPES = [
            "HVAC Repair", "Accountant", "Airport", "Auto Parts", "Car Wash", 
            "Cashier", "Catering", "CDL Driver", "Cement Mason", "Computer / IT", 
            "Programmer", "Construction", "Corrections", "Custodian", "Customer service", 
            "Data Entry", "Day Care", "Delivery Driver", "Drywaller", "Educator", 
            "Electrician", "Engineering", "Event Staff", "Fast food", "Gas Station", 
            "Grocery Store", "Healthcare", "Hospitality", "Housekeeper", 
            "Information Technology", "Landscaping", "Manager", "Mechanic", 
            "Manufacturing", "Nursing", "Painter", "Pest Control", "Plumbing", 
            "Restaurant", "Retail", "Sales", "Security", "Stocking", 
            "Telephone", "Theme Park", "Transportation", "Warehousing", "Logistics"
        ]
        
        job_type_counts = {}
        validated_by_counts = {}
        total_hot_jobs_matched = 0
        
        for row in all_records:
            company = get_row_field(row, "company_name")
            company_name = str(company).strip()
            if not company_name:
                continue
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
            is_currently_hiring = is_hiring_val in ["TRUE", "YES", "1", "Y"]

            date_str = str(get_row_field(row, "date_verified")).strip()
            age_days = 9999
            has_date = False
            if date_str:
                date_obj = parse_date_string(date_str)
                if date_obj:
                    age_days = (now - date_obj).days
                    has_date = True

            # Unverified jobs with interested jobseekers
            seekers_raw = str(get_row_field(row, "seekers_looking") or row.get("Number of Job Seekers looking for this type of employment") or "").strip()
            try:
                seekers_count = float(seekers_raw)
            except (ValueError, TypeError):
                seekers_count = 0.0

            if seekers_count > 0 and not (0 <= age_days <= 21):
                unverified_jobseekers_count += 1

            if is_currently_hiring:
                is_hot = (0 <= age_days <= 21)
                if is_hot:
                    total_hot_jobs_matched += 1
                    job_title = str(get_row_field(row, "available_jobs")).lower()
                    matched_type = "Other"
                    for st in STANDARD_TYPES:
                        if st.lower() in job_title:
                            matched_type = st
                            break
                    job_type_counts[matched_type] = job_type_counts.get(matched_type, 0) + 1

                    validator = str(get_row_field(row, "validated_by", "")).strip()
                    validator = validator if validator else "Unknown"
                    validated_by_counts[validator] = validated_by_counts.get(validator, 0) + 1
                
        # 1b. Get stats from Phone_Verification_List for Phone Verification Queue
        try:
            phone_records = get_phone_verification_records()
            for row in phone_records:
                company = get_row_field(row, "company_name")
                if not str(company).strip():
                    continue
                career_page = get_row_field(row, "career_website")
                if str(career_page).strip():
                    continue
                date_str = str(get_row_field(row, "date_verified")).strip()
                if date_str:
                    date_obj = parse_date_string(date_str)
                    if date_obj and (now - date_obj).days <= 90:
                        continue
                unverified_no_career_count += 1
        except Exception as e:
            print(f"Error fetching phone verification stats: {e}")

        # 2. Get stats from New Job Opportunities sheet
        new_jobs_info = get_new_jobs_records()
        new_jobs_count = len(new_jobs_info['records'])
        new_jobs_url = new_jobs_info['url']
        
        # 3. Get stats from New Job Seekers queue
        seeker_type_counts = {}
        total_seekers_matched = 0
        
        try:
            seekers_records = get_seekers_records()
            total_seekers_matched = len(seekers_records)
            
            for row in seekers_records:
                seeker_types = str(row.get("Desired Job Types", row.get("Type of Job Needed", ""))).lower()
                matched_type = "Other"
                for st in STANDARD_TYPES:
                    if st.lower() in seeker_types:
                        matched_type = st
                        break
                seeker_type_counts[matched_type] = seeker_type_counts.get(matched_type, 0) + 1
        except Exception as e:
            print(f"Error fetching seeker types: {e}")
            
        try:
            new_seekers_info = get_new_seekers_records()
            new_seekers_count = new_seekers_info['count']
            new_seekers_url = new_seekers_info['url']
        except Exception as e:
            print(f"Error fetching new seekers: {e}")
            new_seekers_count = 0
            new_seekers_url = ""
            
        total_hot_jobs = total_hot_jobs_matched
            
        return jsonify({
            "success": True, 
            "expiring_soon": unverified_jobseekers_count,
            "unverified_jobseekers_count": unverified_jobseekers_count,
            "new_jobs_count": new_jobs_count,
            "new_jobs_url": new_jobs_url,
            "new_seekers_count": new_seekers_count,
            "new_seekers_url": new_seekers_url,
            "total_hot_jobs": total_hot_jobs,
            "total_job_seekers": total_seekers_matched,
            "job_types": job_type_counts,
            "validated_by_counts": validated_by_counts,
            "seeker_types": seeker_type_counts,
            "unverified_no_career_count": unverified_no_career_count
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/hot-jobs-review', methods=['GET'])
def hot_jobs_review():
    category = request.args.get("category")
    job_type = request.args.get("type", "").lower()
    zipcode_param = request.args.get("zipcode", "").strip()
    special_considerations_param = request.args.get("special_considerations", "").strip()
    special_considerations = [s.strip() for s in special_considerations_param.split(",") if s.strip()]

    try:
        now = datetime.datetime.now()
        jobs_to_review = []

        if category == "unverified_no_career":
            all_records = get_phone_verification_records()
            source = "phone_verification"

            for idx, row in enumerate(all_records):
                company_name_val = str(get_row_field(row, "company_name")).strip()
                if not company_name_val:
                    continue

                career_page = str(get_row_field(row, "career_website")).strip()
                if career_page:
                    continue

                date_str = str(get_row_field(row, "date_verified")).strip()
                age_days = 9999
                if date_str:
                    date_obj = parse_date_string(date_str)
                    if date_obj:
                        age_days = (now - date_obj).days
                        if age_days <= 90:
                            continue

                is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()

                seekers_raw = str(get_row_field(row, "seekers_looking") or row.get("Number of Job Seekers looking for this type of employment") or "").strip()
                try:
                    seekers_count = float(seekers_raw)
                except (ValueError, TypeError):
                    seekers_count = 0.0

                seekers_display = str(int(seekers_count)) if seekers_count == int(seekers_count) else str(seekers_count)

                job = {
                    "row_index": idx + 2,
                    "source": source,
                    "company_name": company_name_val,
                    "company_type": row.get("Company Type") or row.get("Company Type / Industry") or "",
                    "company_street": get_row_field(row, "company_street"),
                    "company_city": get_row_field(row, "company_city"),
                    "company_state": get_row_field(row, "company_state", "FL"),
                    "company_zip": get_row_field(row, "company_zip"),
                    "career_website": career_page,
                    "contact_name": get_row_field(row, "contact_name"),
                    "contact_phone": str(get_row_field(row, "contact_phone")),
                    "contact_email": get_row_field(row, "contact_email"),
                    "currently_hiring": "Yes" if is_hiring_val in ["TRUE", "YES", "1", "Y"] else "No",
                    "available_jobs": get_row_field(row, "available_jobs"),
                    "special_considerations": get_row_field(row, "special_considerations"),
                    "notes": get_row_field(row, "notes"),
                    "date_last_verified": date_str,
                    "age_days": age_days,
                    "seekers_looking": seekers_display,
                    "_seekers_sort": seekers_count
                }
                jobs_to_review.append(job)

            # Sort descending by Number of Job Seekers looking for this type of employment
            jobs_to_review.sort(key=lambda j: j["_seekers_sort"], reverse=True)
            for j in jobs_to_review:
                del j["_seekers_sort"]

            return jsonify({"success": True, "jobs": jobs_to_review})

        if category in ["my_assigned_seekers", "assigned_seekers"]:
            coach = request.args.get("coach", "").strip()
            if not coach:
                return jsonify({"success": False, "error": "Coach name is required for assigned seekers verification."}), 400

            seekers_records = get_seekers_records()
            assigned_seekers = []
            for seeker in seekers_records:
                advisor_val = str(seeker.get("Employment Advisor", seeker.get("Employment Coach", ""))).strip()
                if not advisor_val:
                    continue
                if matches_coach_loose(advisor_val, coach):
                    desired_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
                    types_list = [t.strip() for t in desired_types.split(",") if t.strip()]
                    if types_list:
                        assigned_seekers.append({
                            "name": seeker.get("Full Name", seeker.get(" Name", seeker.get("Name", "Unknown"))).strip(),
                            "phone": str(seeker.get("Phone", seeker.get("Phone ", seeker.get("phone", "")))).strip(),
                            "email": str(seeker.get("email") or seeker.get("Email") or seeker.get("Email Address", "")).strip(),
                            "job_types": types_list,
                            "desired_types_str": desired_types
                        })

            all_records = get_master_jobs_records()
            source = "jobbank"

            for idx, row in enumerate(all_records):
                company_name_val = str(get_row_field(row, "company_name")).strip()
                if not company_name_val:
                    continue

                available_jobs = str(get_row_field(row, "available_jobs")).strip()
                if not available_jobs:
                    continue

                row_types = [j.strip() for j in available_jobs.split(",") if j.strip()]

                matched_seekers = []
                for s in assigned_seekers:
                    if any(is_loose_match(st, rt) for st in s["job_types"] for rt in row_types):
                        matched_seekers.append({
                            "name": s["name"],
                            "phone": s["phone"],
                            "email": s["email"],
                            "desired_jobs": s["desired_types_str"]
                        })

                if not matched_seekers:
                    continue

                career_page = get_row_field(row, "career_website")
                is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
                date_str = str(get_row_field(row, "date_verified")).strip()
                age_days = 9999
                if date_str:
                    date_obj = parse_date_string(date_str)
                    if date_obj:
                        age_days = (now - date_obj).days

                total_seekers_raw = str(get_row_field(row, "seekers_looking") or row.get("Number of Job Seekers looking for this type of employment") or "0").strip()

                job = {
                    "row_index": idx + 2,
                    "source": source,
                    "company_name": company_name_val,
                    "company_type": row.get("Company Type") or row.get("Company Type / Industry") or "",
                    "company_street": get_row_field(row, "company_street"),
                    "company_city": get_row_field(row, "company_city"),
                    "company_state": get_row_field(row, "company_state", "FL"),
                    "company_zip": get_row_field(row, "company_zip"),
                    "career_website": career_page,
                    "contact_name": get_row_field(row, "contact_name"),
                    "contact_phone": str(get_row_field(row, "contact_phone")),
                    "contact_email": get_row_field(row, "contact_email"),
                    "currently_hiring": "Yes" if is_hiring_val in ["TRUE", "YES", "1", "Y"] else "No",
                    "available_jobs": available_jobs,
                    "special_considerations": get_row_field(row, "special_considerations"),
                    "notes": get_row_field(row, "notes"),
                    "date_last_verified": date_str,
                    "age_days": age_days,
                    "seekers_looking": str(len(matched_seekers)),
                    "my_assigned_count": len(matched_seekers),
                    "my_assigned_seekers": matched_seekers,
                    "total_seekers_looking": total_seekers_raw,
                    "_seekers_sort": len(matched_seekers)
                }
                jobs_to_review.append(job)

            # Sort descending by Number of My Assigned Job Seekers
            jobs_to_review.sort(key=lambda j: j["_seekers_sort"], reverse=True)
            for j in jobs_to_review:
                del j["_seekers_sort"]

            return jsonify({
                "success": True,
                "jobs": jobs_to_review,
                "total_assigned_seekers": len(assigned_seekers)
            })

        if category in ["jobseekers", "job_seekers", "seekers", "5days", "unverified_jobseekers"]:
            all_records = get_master_jobs_records()
            seekers_records = get_seekers_records()
            parsed_seekers_geo = []
            for seeker in seekers_records:
                seeker_job_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
                s_types = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
                if not s_types:
                    continue
                seeker_zip = str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))).strip()
                if seeker_zip.endswith('.0'):
                    seeker_zip = seeker_zip[:-2]
                s_city = str(seeker.get("City", "")).strip()
                s_zip_5 = resolve_zip(seeker_zip, s_city)
                s_coords = get_zip_coordinates(s_zip_5) if s_zip_5 else None
                parsed_seekers_geo.append((s_types, s_zip_5, s_coords))

            source = "jobbank"

            for idx, row in enumerate(all_records):
                company_name_val = str(get_row_field(row, "company_name")).strip()
                if not company_name_val:
                    continue

                seekers_raw = str(get_row_field(row, "seekers_looking") or row.get("Number of Job Seekers looking for this type of employment") or "").strip()
                try:
                    seekers_count = float(seekers_raw)
                except (ValueError, TypeError):
                    seekers_count = 0.0

                if seekers_count <= 0:
                    continue

                career_page = get_row_field(row, "career_website")
                is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
                date_str = str(get_row_field(row, "date_verified")).strip()
                age_days = 9999
                if date_str:
                    date_obj = parse_date_string(date_str)
                    if date_obj:
                        age_days = (now - date_obj).days

                if 0 <= age_days <= 21:
                    continue

                job_city_val = get_row_field(row, "company_city")
                job_zip_raw = str(get_row_field(row, "company_zip")).strip()
                if job_zip_raw.endswith('.0'):
                    job_zip_raw = job_zip_raw[:-2]
                job_zip_5 = resolve_zip(job_zip_raw, job_city_val)
                job_coords = get_zip_coordinates(job_zip_5) if job_zip_5 else None

                available_jobs_val = get_row_field(row, "available_jobs")
                row_types = [t.strip() for t in str(available_jobs_val).split(",") if t.strip()]

                nearby_seekers_count = 0
                if job_zip_5 and row_types:
                    for s_types, s_zip_5, s_coords in parsed_seekers_geo:
                        if not s_zip_5:
                            continue
                        if s_zip_5 == job_zip_5:
                            dist_miles = 0.0
                        elif job_coords and s_coords:
                            dist_miles = calculate_distance(job_coords[0], job_coords[1], s_coords[0], s_coords[1])
                        else:
                            continue
                        if dist_miles <= 20.0 and any(is_loose_match(st, rt) for st in s_types for rt in row_types):
                            nearby_seekers_count += 1

                job = {
                    "row_index": idx + 2,
                    "source": source,
                    "company_name": company_name_val,
                    "company_type": row.get("Company Type") or row.get("Company Type / Industry") or "",
                    "company_street": get_row_field(row, "company_street"),
                    "company_city": job_city_val,
                    "company_state": get_row_field(row, "company_state", "FL"),
                    "company_zip": get_row_field(row, "company_zip"),
                    "career_website": career_page,
                    "contact_name": get_row_field(row, "contact_name"),
                    "contact_phone": str(get_row_field(row, "contact_phone")),
                    "contact_email": get_row_field(row, "contact_email"),
                    "currently_hiring": "Yes" if is_hiring_val in ["TRUE", "YES", "1", "Y"] else "No",
                    "available_jobs": available_jobs_val,
                    "special_considerations": get_row_field(row, "special_considerations"),
                    "notes": get_row_field(row, "notes"),
                    "date_last_verified": date_str,
                    "age_days": age_days,
                    "seekers_looking": str(nearby_seekers_count),
                    "_seekers_sort": nearby_seekers_count
                }
                jobs_to_review.append(job)

            # Sort descending by Number of Job Seekers looking for this type of employment
            jobs_to_review.sort(key=lambda j: j["_seekers_sort"], reverse=True)
            for j in jobs_to_review:
                del j["_seekers_sort"]

            return jsonify({"success": True, "jobs": jobs_to_review})

        # All other categories (type, zipcode, company) use Master JobBank
        all_records = get_master_jobs_records()
        source = "jobbank"

        target_zip_5 = ""
        if category == "zipcode" and zipcode_param:
            zip_match = re.search(r'\b\d{5}\b', zipcode_param)
            target_zip_5 = zip_match.group(0) if zip_match else zipcode_param[:5]

        for idx, row in enumerate(all_records):
            company_name_val = str(get_row_field(row, "company_name")).strip()
            if not company_name_val:
                continue

            career_page = get_row_field(row, "career_website")
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()

            date_str = str(get_row_field(row, "date_verified")).strip()
            age_days = 0
            has_valid_date = False

            if date_str:
                date_obj = parse_date_string(date_str)
                if date_obj:
                    age_days = (now - date_obj).days
                    has_valid_date = True

            if category == "type":
                row_type = str(get_row_field(row, "available_jobs")).lower()
                job_types_list = [t.strip().lower() for t in job_type.split(",") if t.strip()]
                if not job_types_list or not any(t in row_type for t in job_types_list):
                    continue
            elif category == "zipcode":
                if not target_zip_5:
                    continue
                job_zip_val = str(get_row_field(row, "company_zip") or "").strip()
                if job_zip_val.endswith('.0'):
                    job_zip_val = job_zip_val[:-2]
                job_zip_match = re.search(r'\b\d{5}\b', job_zip_val)
                if not job_zip_match or job_zip_match.group(0) != target_zip_5:
                    continue
                if has_valid_date and 0 <= age_days <= 21:
                    continue
                if not has_valid_date:
                    age_days = 9999
                job_types_list = [t.strip().lower() for t in job_type.split(",") if t.strip()]
                if job_types_list:
                    row_type = str(get_row_field(row, "available_jobs")).lower()
                    if not any(t in row_type for t in job_types_list):
                        continue
                if special_considerations:
                    row_sc = str(get_row_field(row, "special_considerations") or "").strip().lower()
                    sc_match = False
                    for sc in special_considerations:
                        sc_lower = sc.lower()
                        if "entry level" in sc_lower and "entry level" in row_sc:
                            sc_match = True
                            break
                        elif "background" in sc_lower and "background" in row_sc:
                            sc_match = True
                            break
                        elif "limited english" in sc_lower and "limited english" in row_sc:
                            sc_match = True
                            break
                        elif sc_lower in row_sc:
                            sc_match = True
                            break
                    if not sc_match:
                        continue
            elif category == "company":
                import difflib
                company_query = request.args.get("company", "").strip().lower()
                if not company_query:
                    continue
                row_company = company_name_val.lower()

                match = False
                if company_query in row_company:
                    match = True
                else:
                    q_clean = "".join(c for c in company_query if c.isalnum())
                    t_clean = "".join(c for c in row_company if c.isalnum())
                    if q_clean and q_clean in t_clean:
                        match = True
                    else:
                        if q_clean and len(q_clean) >= 3 and difflib.SequenceMatcher(None, q_clean, t_clean).ratio() > 0.8:
                            match = True
                        else:
                            q_words_raw = [w for w in company_query.split() if w]
                            q_words_clean = ["".join(c for c in w if c.isalnum()) for w in q_words_raw]
                            q_words_clean = [w for w in q_words_clean if w]

                            t_words_raw = [w for w in row_company.split() if w]
                            t_words_clean = ["".join(c for c in w if c.isalnum()) for w in t_words_raw]
                            t_words_clean = [w for w in t_words_clean if w]

                            if q_words_clean:
                                all_query_words_matched = True
                                for qw in q_words_clean:
                                    word_matched = False
                                    for tw in t_words_clean:
                                        if len(qw) <= 2:
                                            if qw == tw:
                                                word_matched = True
                                                break
                                        else:
                                            if qw in tw:
                                                word_matched = True
                                                break
                                            if len(tw) >= 3:
                                                if difflib.SequenceMatcher(None, qw, tw).ratio() > 0.8:
                                                    word_matched = True
                                                    break
                                    if not word_matched:
                                        all_query_words_matched = False
                                        break
                                if all_query_words_matched:
                                    match = True
                if not match:
                    continue
            else:
                continue

            job = {
                "row_index": idx + 2,
                "source": source,
                "company_name": company_name_val,
                "company_type": row.get("Company Type") or row.get("Company Type / Industry") or "",
                "company_street": get_row_field(row, "company_street"),
                "company_city": get_row_field(row, "company_city"),
                "company_state": get_row_field(row, "company_state", "FL"),
                "company_zip": get_row_field(row, "company_zip"),
                "career_website": career_page,
                "contact_name": get_row_field(row, "contact_name"),
                "contact_phone": str(get_row_field(row, "contact_phone")),
                "contact_email": get_row_field(row, "contact_email"),
                "currently_hiring": "Yes" if is_hiring_val in ["TRUE", "YES", "1", "Y"] else "No",
                "available_jobs": get_row_field(row, "available_jobs"),
                "special_considerations": get_row_field(row, "special_considerations"),
                "notes": get_row_field(row, "notes"),
                "date_last_verified": date_str,
                "age_days": age_days,
                "seekers_looking": str(row.get("Number of Job Seekers looking for this type of employment") or "0")
            }
            jobs_to_review.append(job)

        return jsonify({"success": True, "jobs": jobs_to_review})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/update-hot-job', methods=['POST'])
def update_hot_job():
    data = request.json
    if not data or not data.get("row_index"):
        return jsonify({"success": False, "error": "No data or row_index provided"}), 400

    try:
        gc = get_gsheets_client()
        source = data.get("source", "jobbank")

        if source == "phone_verification":
            sh = gc.open_by_key(SPREADSHEET_ID_PHONE_VERIFICATION)
            wks = sh.sheet1
        else:
            try:
                sh = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
            except Exception:
                sh = gc.open_by_key(SPREADSHEET_ID_JOBS)
            try:
                wks = sh.worksheet_by_title("Destinations")
            except Exception:
                wks = sh.sheet1

        headers = wks.get_row(1)
        row_index = int(data.get("row_index"))

        # Mapping frontend fields to spreadsheet headers
        field_mapping = {
            "company_name": ["Name", "Company Name"],
            "company_type": ["Company Type", "Company Type / Industry"],
            "company_street": ["Address", "company_street", "Street"],
            "company_city": ["City", "County", "company_city"],
            "company_state": ["State", "company_state"],
            "company_zip": ["Zip", "Zipcode", "Zip Code", "company_zip", "Zip code"],
            "career_website": ["Career Page", "Company Career Website", "Career Website", "Website"],
            "contact_name": ["Hiring Contact", "Hiring Contact Name", "Contact Name", "Contact", "Hiring Contract Name", "contact_name"],
            "contact_phone": ["Hiring Contact Phone", "Contact Phone", "Phone", "contact_phone"],
            "contact_email": ["Hiring Contact email", "Hiring Contact Email", "Contact Email", "Email Address", "contact_email", "email"],
            "available_jobs": ["Available Jobs", "Availible Jobs", "Job Title", "available_jobs"],
            "special_considerations": ["Special Considerations", "Special Consideration", "special_considerations", "special_consideration"],
            "notes": ["General Notes", "Any additional Notes", "Notes", "notes"],
            "currently_hiring": ["Currently Hiring", "TRUE ", "currently_hiring"]
        }

        # Build update list
        for key, possible_headers in field_mapping.items():
            if key in data:
                val = data[key]
                if key == "currently_hiring":
                    val = "TRUE" if val == "Yes" else "FALSE"
                elif key == "special_considerations":
                    if isinstance(val, list):
                        val = ", ".join([str(s).strip() for s in val if str(s).strip()])
                    elif isinstance(val, str):
                        val = val.strip()
                    else:
                        val = ""

                # Find matching header
                col_idx = -1
                for h in possible_headers:
                    if h in headers:
                        col_idx = headers.index(h) + 1
                        break

                if col_idx != -1:
                    wks.update_value((row_index, col_idx), str(val))

        # Update "Date last verified" or "Date Entered"
        current_date = datetime.datetime.now().strftime("%Y-%m-%d")
        date_col = -1
        for h in ["Date last verified", "Date Last Verified", "Date Entered", "date_last_verified"]:
            if h in headers:
                date_col = headers.index(h) + 1
                break

        if date_col != -1:
            wks.update_value((row_index, date_col), current_date)

        # Update "Validated/Entered By (Name)"
        submitter_col = -1
        for h in ["Validated/Entered By (Name)", "Validated By", "Entered By", "Validated/Entered By"]:
            if h in headers:
                submitter_col = headers.index(h) + 1
                break

        submitter_name = data.get("submitter_name", "")
        if submitter_col != -1 and submitter_name:
            wks.update_value((row_index, submitter_col), submitter_name)

        if source == "phone_verification":
            invalidate_cache('phone_verification_records')
        else:
            invalidate_cache('master_jobs_records')

        return jsonify({"success": True, "message": "Job successfully updated!"})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/delete-hot-job', methods=['POST'])
def delete_hot_job():
    data = request.json
    if not data or not data.get("row_index"):
        return jsonify({"success": False, "error": "No row_index provided"}), 400

    try:
        gc = get_gsheets_client()
        source = data.get("source", "jobbank")

        if source == "phone_verification":
            sh = gc.open_by_key(SPREADSHEET_ID_PHONE_VERIFICATION)
            wks = sh.sheet1
        else:
            try:
                sh = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
            except Exception:
                sh = gc.open_by_key(SPREADSHEET_ID_JOBS)
            try:
                wks = sh.worksheet_by_title("Destinations")
            except Exception:
                wks = sh.sheet1

        row_index = int(data.get("row_index"))
        wks.delete_rows(row_index)

        if source == "phone_verification":
            invalidate_cache('phone_verification_records')
        else:
            invalidate_cache('master_jobs_records')

        return jsonify({"success": True, "message": "Job successfully deleted from spreadsheet!"})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()





# Win32 Global Keyboard Hook & Window Closure for Accessibility
import ctypes
import threading
import sys

is_windows = sys.platform.startswith("win")

call_active = False
_hook_id = None
_hook_thread = None
_hook_thread_id = None
_hook_lock = threading.Lock()

if is_windows:
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    # Setup ctypes signatures to prevent 64-bit handle truncation
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int

    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL

    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL

    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL

    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL

    HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_longlong

    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HMODULE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HHOOK

    user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL

    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL

    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL

    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL

    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = wintypes.LPARAM

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    WH_KEYBOARD_LL = 13
    WM_KEYDOWN = 0x0100
    WM_SYSKEYDOWN = 0x0104

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG))
        ]

    def close_google_voice_window():
        try:
            found_hwnd = []
            
            def enum_windows_callback(hwnd, lParam):
                if user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buf = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buf, length + 1)
                        title = buf.value
                        if "Google Voice" in title or title.startswith("Voice - "):
                            found_hwnd.append(hwnd)
                return True
                
            user32.EnumWindows(WNDENUMPROC(enum_windows_callback), 0)
            
            for hwnd in found_hwnd:
                print(f"[Backend Hangup] Setting foreground window and sending WM_CLOSE to handle {hwnd}")
                user32.SetForegroundWindow(hwnd)
                import time
                time.sleep(0.2)
                user32.PostMessageW(hwnd, 0x0010, 0, 0) # WM_CLOSE = 0x0010
                
                # Wait for 0.4 seconds to see if window is closed or blocked by "Leave site?" prompt
                time.sleep(0.4)
                if user32.IsWindow(hwnd):
                    print(f"[Backend Hangup] Window {hwnd} is still open (likely blocked by prompt). Sending ENTER key...")
                    # VK_RETURN = 0x0D
                    user32.keybd_event(0x0D, 0, 0, 0) # Key press
                    time.sleep(0.05)
                    user32.keybd_event(0x0D, 0, 2, 0) # Key release (KEYEVENTF_KEYUP = 2)
                else:
                    print(f"[Backend Hangup] Window {hwnd} closed successfully without prompt.")
                
            return len(found_hwnd) > 0
        except Exception as ex:
            print("[Backend Hangup] Error closing Google Voice window:", str(ex))
            return False

    def do_global_hangup():
        global call_active
        print("[Global Hook] Hanging up call via global hook...")
        call_active = False
        stop_global_key_listener()
        
        # Close Google Voice window
        close_google_voice_window()
        
        # Fallback: Find Phone Link window and close it
        try:
            import subprocess
            ps_script = """
            $proc = Get-Process | Where-Object { $_.MainWindowTitle -like "*Phone Link*" } | Select-Object -First 1
            if ($proc) {
                $proc.CloseMainWindow()
            }
            """
            subprocess.run(["powershell", "-Command", ps_script], capture_output=True)
        except Exception as ex:
            print("[Global Hook] Error executing Phone Link close fallback:", str(ex))

    def _keyboard_hook_proc(nCode, wParam, lParam):
        global _hook_id
        if nCode >= 0 and (wParam == WM_KEYDOWN or wParam == WM_SYSKEYDOWN):
            kbd = KBDLLHOOKSTRUCT.from_address(lParam)
            # Ignore simulated keypresses (flags bit 4 / 0x10 is LLKHF_INJECTED)
            is_injected = bool(kbd.flags & 0x10)
            if not is_injected:
                vk = kbd.vkCode
                # VK_ESCAPE = 0x1B, VK_RETURN = 0x0D, H/h = 0x48
                if vk in (0x1B, 0x0D, 0x48):
                    print(f"[Global Hook] Intercepted user hangup key: {hex(vk)}")
                    threading.Thread(target=do_global_hangup, daemon=True).start()
                
        return user32.CallNextHookEx(_hook_id, nCode, wParam, lParam)

    _hook_callback_ptr = HOOKPROC(_keyboard_hook_proc)

    def hook_message_loop():
        global _hook_id, _hook_thread_id
        _hook_thread_id = kernel32.GetCurrentThreadId()
        hmod = kernel32.GetModuleHandleW(None)
        _hook_id = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL,
            _hook_callback_ptr,
            hmod,
            0
        )
        if not _hook_id:
            print(f"[Global Hook] Failed to set hook! Error code: {ctypes.GetLastError()}")
            return
            
        print("[Global Hook] Keyboard hook set successfully. Message loop starting...")
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) != 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
            
        print("[Global Hook] Message loop exited.")

    def start_global_key_listener():
        global _hook_thread, _hook_id
        with _hook_lock:
            if _hook_thread is not None:
                return
                
            _hook_thread = threading.Thread(target=hook_message_loop, daemon=True)
            _hook_thread.start()

    def stop_global_key_listener():
        global _hook_thread, _hook_id, _hook_thread_id
        with _hook_lock:
            if _hook_id:
                user32.UnhookWindowsHookEx(_hook_id)
                _hook_id = None
                if _hook_thread_id:
                    user32.PostThreadMessageW(_hook_thread_id, 0x0012, 0, 0) # WM_QUIT = 0x0012
            _hook_thread = None
            _hook_thread_id = None
            print("[Global Hook] Keyboard hook stopped.")
else:
    # Safe fallback placeholders for non-Windows platforms
    def close_google_voice_window():
        return False

    def do_global_hangup():
        pass

    def start_global_key_listener():
        pass

    def stop_global_key_listener():
        pass

@app.route('/api/dial', methods=['POST'])
def dial_number():
    data = request.json
    if not data or not data.get("phone"):
        return jsonify({"success": False, "error": "No phone number provided"}), 400
        
    phone = data.get("phone")
    method = data.get("method", "google-voice")
    
    # Clean phone number (digits only)
    clean_phone = "".join(c for c in phone if c.isdigit())
    if len(clean_phone) == 10:
        clean_phone = "1" + clean_phone
        
    if not clean_phone:
        return jsonify({"success": False, "error": "Invalid phone number"}), 400
        
    try:
        global call_active
        call_active = True
        
        is_local_client = request.remote_addr in ('127.0.0.1', 'localhost', '::1')
        
        if not is_windows:
            return jsonify({"success": True, "hook_active": False, "message": "Dial simulated on non-Windows platform (no actions taken)"})
            
        if not is_local_client:
            return jsonify({"success": True, "hook_active": False, "message": "Dial simulated for remote client (no keyboard/window actions taken)"})
            
        import subprocess
        import time
        
        if method == "google-voice" or method == "google-voice-keypress-only":
            if method == "google-voice":
                # Form Google Voice URL with nc (new call) parameter and the phone number (with country code)
                # We omit the '/u/0/' account index to automatically use the default logged-in account
                url = f"https://voice.google.com/calls?a=nc,%2B{clean_phone}"
                import webbrowser
                webbrowser.open(url)
            
            # Wait for browser to open and load the tab
            time.sleep(2.5)
            
            # Send Enter key using PowerShell (with System.Windows.Forms.SendKeys)
            # Since Chrome/Edge is now in focus and the input field contains the number,
            # pressing Enter starts the call automatically.
            ps_cmd = '[System.Windows.Forms.SendKeys]::SendWait("{ENTER}")'
            subprocess.run(["powershell", "-Command", f"Add-Type -AssemblyName System.Windows.Forms; {ps_cmd}"], capture_output=True)
            
        elif method == "phone-link":
            # Launch Phone Link using tel protocol
            subprocess.run(["cmd.exe", "/c", f"start tel:{clean_phone}"], shell=True)
            
            # Wait for Phone Link to launch and focus
            time.sleep(2.0)
            
            # PowerShell script using UI Automation to find the 'Call' or 'Dial' button
            # in Phone Link and invoke it to start the call programmatically.
            ps_script = """
            Add-Type -AssemblyName UIAutomationClient
            Add-Type -AssemblyName UIAutomationTypes
            
            $root = [Windows.Automation.AutomationElement]::RootElement
            
            # Search for Phone Link window
            $condition = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::NameProperty, "Phone Link")
            $window = $root.FindFirst([Windows.Automation.TreeScope]::Children, $condition)
            
            if (-not $window) {
                # Fallback to process name PhoneExperienceHost
                $procs = Get-Process -Name "PhoneExperienceHost" -ErrorAction SilentlyContinue
                if ($procs) {
                    $condition = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ProcessIdProperty, $procs[0].Id)
                    $window = $root.FindFirst([Windows.Automation.TreeScope]::Children, $condition)
                }
            }
            
            if ($window) {
                # Find Call button dynamically with retry loop (waiting for UI render)
                $button = $null
                for ($retry = 0; $retry -lt 8; $retry++) {
                    $elements = $window.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
                    foreach ($el in $elements) {
                        if ($el.Current.ClassName -eq "Button") {
                            $name = $el.Current.Name
                            $autoId = $el.Current.AutomationId
                            if (($name -like "*Call*") -or ($name -like "*Dial*") -or ($autoId -like "*Call*") -or ($autoId -like "*Dial*")) {
                                $button = $el
                                break
                            }
                        }
                    }
                    if ($button) { break }
                    Start-Sleep -Milliseconds 500
                }
                
                if ($button) {
                    # Click call button
                    $button.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
                    Write-Host "Success clicking button: $($button.Current.Name)"
                } else {
                    # Fallback to sending Enter key
                    Add-Type -AssemblyName System.Windows.Forms
                    [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
                    Write-Host "Fallback Enter sent"
                }
            } else {
                # General fallback: send Enter key to active window
                Add-Type -AssemblyName System.Windows.Forms
                [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
                Write-Host "Window not found, fallback Enter sent"
            }
            """
            subprocess.run(["powershell", "-Command", ps_script], capture_output=True)
            
        # Start global key listener with a 0.5s delay to ensure the simulated dial Enter key clears from system
        threading.Timer(0.5, start_global_key_listener).start()
        
        return jsonify({"success": True, "hook_active": True, "message": f"Dialed {clean_phone} using {method}"})
        
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Failed to dial", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/hangup', methods=['POST'])
def hangup_call():
    try:
        global call_active
        call_active = False
        
        is_local_client = request.remote_addr in ('127.0.0.1', 'localhost', '::1')
        
        if not is_windows:
            return jsonify({"success": True, "message": "Hangup command executed (non-Windows platform, no actions taken)", "closed_gv": False})
            
        if not is_local_client:
            return jsonify({"success": True, "message": "Hangup command executed for remote client (no windows closed on server)", "closed_gv": False})
            
        stop_global_key_listener()
        
        # Close Google Voice window directly
        closed_gv = close_google_voice_window()
        
        # Fallback: Find Phone Link window and close it
        import subprocess
        ps_script = """
        $proc = Get-Process | Where-Object { $_.MainWindowTitle -like "*Phone Link*" } | Select-Object -First 1
        if ($proc) {
            $proc.CloseMainWindow()
        }
        """
        subprocess.run(["powershell", "-Command", ps_script], capture_output=True)
        
        return jsonify({"success": True, "message": "Hangup command executed", "closed_gv": closed_gv})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Failed to hang up", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/call-status', methods=['GET'])
def call_status():
    global call_active
    return jsonify({"active": call_active})


@app.route('/api/login', methods=['POST'])
def login():
    data = request.json
    if not data:
        return jsonify({"success": False, "error": "No data provided"}), 400
        
    username = data.get("username", "")
    password = data.get("password", "")
    
    try:
        records = get_users_records()
        for idx, row in enumerate(records):
            if row.get("Username") == username:
                if check_password_hash(row.get("PasswordHash", ""), password):
                    # Check if account is approved
                    approved_val = str(row.get("Approved", "TRUE")).strip().upper()
                    if approved_val not in ["TRUE", "YES", "1", "Y"]:
                        return jsonify({"success": False, "error": "Your account is pending approval. Please check back later or contact an administrator."}), 401

                    # Update Date Last Logged In
                    try:
                        gc = get_gsheets_client()
                        sh = gc.open("GoodJobNet_Users")
                        wks = sh.worksheet_by_title("Users")
                        headers = wks.get_row(1)
                        if "Date Last Logged In" in headers:
                            col_idx = headers.index("Date Last Logged In") + 1
                            wks.update_value((idx + 2, col_idx), datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                            invalidate_cache('users_records')
                    except Exception as ex:
                        print("Failed to update last login date:", str(ex))
                        
                    return jsonify({
                        "success": True, 
                        "token": "dummy_token", 
                        "username": row.get("Username", ""),
                        "role": row.get("Role", "user"),
                        "name": row.get("Name", ""),
                        "ward": row.get("Ward", ""),
                        "stake": row.get("Stake", ""),
                        "email": row.get("Email", ""),
                        "phone": row.get("Phone", "")
                    })
                else:
                    return jsonify({"success": False, "error": "Invalid credentials"}), 401
                    
        return jsonify({"success": False, "error": "Invalid credentials"}), 401
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()

@app.route('/api/register', methods=['POST'])
def register():
    data = request.json
    if not data:
        return jsonify({"success": False, "error": "No data provided"}), 400
        
    try:
        # Check if username already exists
        try:
            records = get_users_records()
            for r in records:
                if str(r.get("Username", "")).strip().lower() == str(data.get("username", "")).strip().lower():
                    return jsonify({"success": False, "error": "Username already exists. Please choose a unique username."}), 400
        except Exception as ex:
            print("Failed to check duplicate username:", str(ex))
            
        gc = get_gsheets_client()
        try:
            sh = gc.open("GoodJobNet_Users")
        except pygsheets.SpreadsheetNotFound:
            sh = gc.create("GoodJobNet_Users")
            wks = sh.sheet1
            wks.title = "Users"
            wks.update_row(1, ["Name", "Ward", "Stake", "Calling", "Email", "Phone", "Username", "Role", "Date Registered", "Date Last Logged In", "Approved", "PasswordHash"])
            
        wks = sh.worksheet_by_title("Users")
        
        calling = data.get("calling", "")
        role = "admin"
        
        # Get headers and add "Approved" column if not present
        headers = wks.get_row(1)
        if "Approved" not in headers:
            if "PasswordHash" in headers:
                pwd_idx = headers.index("PasswordHash")
                headers.insert(pwd_idx, "Approved")
            else:
                headers.append("Approved")
            wks.update_row(1, headers)
            
        # Dynamically build row_data based on headers to ensure robustness
        row_dict = {
            "Name": data.get("name", ""),
            "Ward": data.get("ward", ""),
            "Stake": data.get("stake", ""),
            "Calling": calling,
            "Email": data.get("email", ""),
            "Phone": data.get("phone", ""),
            "Username": data.get("username", ""),
            "Role": role,
            "Date Registered": datetime.datetime.now().strftime("%Y-%m-%d"),
            "Date Last Logged In": "",
            "Approved": "TRUE",
            "PasswordHash": generate_password_hash(data.get("password", ""))
        }
        row_data = [row_dict.get(h, "") for h in headers]
        col1_vals = wks.get_col(1, include_tailing_empty=False)
        next_row = len(col1_vals) + 1
        wks.update_values(crange=f'A{next_row}', values=[row_data])
        invalidate_cache('users_records')
        return jsonify({"success": True, "role": role})
    except Exception as e:
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/update-snapshot', methods=['POST'])
def update_snapshot():
    try:
        gc = get_gsheets_client()
        
        try:
            sh_master = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
        except Exception:
            sh_master = gc.open_by_key("1YIGS6DRmnEH3be9TG59nFVhGee2DVcc4MaaXFhKgSic")
            
        try:
            wks_master = sh_master.worksheet_by_title("Destinations")
        except Exception:
            wks_master = sh_master.sheet1
        all_values = wks_master.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
        
        if not all_values or len(all_values) < 1:
            return jsonify({"success": False, "error": "Master spreadsheet is empty."}), 400
            
        headers = all_values[0]
        
        date_col_idx = -1
        hiring_col_idx = -1
        for i, h in enumerate(headers):
            h_str = str(h).lower().strip()
            if h_str in ['date last verified', 'date entered', 'date', 'date data verified']:
                if date_col_idx == -1:
                    date_col_idx = i
            if h_str in ['currently hiring', 'hiring', 'true']:
                hiring_col_idx = i
                
        if date_col_idx == -1:
            return jsonify({"success": False, "error": "Could not find 'Date last verified' column."}), 400
            
        three_weeks_ago = datetime.datetime.now() - datetime.timedelta(days=21)
        
        target_columns = [
            "Name", "Address", "City", "Zip", "Contact", "Hiring Contact phone", 
            "Available Jobs", "Company Type", "Career Page", "General Notes", "Full Address"
        ]
        
        idx_map = {}
        for i, h in enumerate(headers):
            h_str = str(h).lower().strip()
            if 'Name' not in idx_map and h_str in ['name', 'company name']: idx_map['Name'] = i
            elif 'Address' not in idx_map and h_str in ['street', 'address', 'company street']: idx_map['Address'] = i
            elif 'City' not in idx_map and h_str in ['city', 'company city', 'county']: idx_map['City'] = i
            elif 'State' not in idx_map and h_str in ['state', 'company state']: idx_map['State'] = i
            elif 'Zip' not in idx_map and h_str in ['zip', 'zipcode', 'company zip', 'zip code']: idx_map['Zip'] = i
            elif 'Contact' not in idx_map and h_str in ['hiring contact', 'hiring contact name', 'contact', 'contact name']: idx_map['Contact'] = i
            elif 'Hiring Contact phone' not in idx_map and h_str in ['hiring contact phone', 'contact phone', 'phone']: idx_map['Hiring Contact phone'] = i
            elif 'Available Jobs' not in idx_map and h_str in ['available jobs', 'job title', 'availible jobs']: idx_map['Available Jobs'] = i
            elif 'Company Type' not in idx_map and h_str in ['company type / industry', 'company type', 'industry']: idx_map['Company Type'] = i
            elif 'Career Page' not in idx_map and h_str in ['career page', 'career website', 'company career website', 'website']: idx_map['Career Page'] = i
            elif 'General Notes' not in idx_map and h_str in ['notes', 'general notes', 'additional notes']: idx_map['General Notes'] = i
            
        snapshot_data = [target_columns]
        
        for row in all_values[1:]:
            if hiring_col_idx != -1 and len(row) > hiring_col_idx:
                is_hiring_val = str(row[hiring_col_idx]).strip().upper()
                if is_hiring_val not in ["TRUE", "YES", "1", "Y"]:
                    continue
            
            is_recent = False
            if len(row) > date_col_idx:
                date_str = str(row[date_col_idx]).strip()
                if date_str:
                    date_obj = parse_date_string(date_str)
                    if date_obj and date_obj >= three_weeks_ago:
                        is_recent = True
            
            if is_recent:
                def get_val(key):
                    if key in idx_map and idx_map[key] < len(row):
                        return str(row[idx_map[key]]).strip()
                    return ""
                
                new_row = []
                for col in target_columns:
                    if col == "Full Address":
                        addr = get_val("Address")
                        city = get_val("City")
                        state = get_val("State")
                        zip_val = get_val("Zip")
                        parts = [p for p in [addr, city, state, zip_val] if p]
                        new_row.append(", ".join(parts))
                    else:
                        new_row.append(get_val(col))
                        
                snapshot_data.append(new_row)
                
        sh_snapshot = gc.open_by_key("1T42pCZhRcZcAtlTSSOac5GzR4eI0OcBS47IAbA8h3Hg")
        wks_snapshot = sh_snapshot.sheet1
        wks_snapshot.clear()
        wks_snapshot.update_values('A1', snapshot_data)
        
        invalidate_cache('master_jobs_records')
        return jsonify({"success": True, "message": f"Snapshot updated successfully with {len(snapshot_data)-1} jobs!"})
        
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/job-seeker-matches-report', methods=['GET'])
def job_seeker_matches_report():
    try:
        gc = get_gsheets_client()
        # 1. Get all seekers from the Unemployed List spreadsheet
        try:
            seekers_records = get_seekers_records()
        except Exception as e:
            print(f"Error fetching seekers: {e}")
            seekers_records = []
            
        # 2. Get all jobs
        jobs_records = get_master_jobs_records()
        
        # 3. Filter Hot Jobs (Verified in last 3 weeks and Currently Hiring = TRUE)
        now = datetime.datetime.now()
        three_weeks_ago = now - datetime.timedelta(days=21)
        hot_jobs = []
        
        for row in jobs_records:
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
            if is_hiring_val not in ["TRUE", "YES", "1", "Y"]:
                continue
                
            date_str = str(get_row_field(row, "date_verified")).strip()
            if not date_str:
                continue
                
            date_obj = parse_date_string(date_str)
            if date_obj and date_obj >= three_weeks_ago:
                hot_jobs.append(row)
                
        # 4. Generate report
        report = []
        for seeker in seekers_records:
            name = seeker.get("Full Name", seeker.get(" Name", seeker.get("Name", "Unknown")))
            street = seeker.get("Street Address", seeker.get("Street", ""))
            city = seeker.get("City", "")
            zip_val = seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))
            
            if str(zip_val).endswith('.0'):
                zip_val = str(zip_val)[:-2]
            zipcode = str(zip_val).strip()
                
            address = f"{street} {city} {zipcode}".strip()
            skills = str(seeker.get("Skills/Education", ""))
            desired_types_raw = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", ""))))
            
            if not desired_types_raw or desired_types_raw == "nan":
                report.append({
                    "name": name,
                    "address": address,
                    "skills": skills,
                    "desired_types": "",
                    "hot_jobs_count": "More information needed (Missing Job Types)"
                })
                continue
                
            if not address or not zipcode or zipcode == "nan":
                report.append({
                    "name": name,
                    "address": address,
                    "skills": skills,
                    "desired_types": desired_types_raw,
                    "hot_jobs_count": "More information needed (Missing Address/Zipcode)"
                })
                continue
                
            # Split by comma, filter empty, and normalize common typos and spacing variations
            desired_types_list = []
            for t in desired_types_raw.split(","):
                t = t.strip().lower()
                if not t:
                    continue
                t = t.replace("warehouseing", "warehousing").replace(" / ", "/")
                desired_types_list.append(t)
            
            # Find matching hot jobs within 20 miles
            matched_jobs_count = 0
            for job in hot_jobs:
                job_type = str(get_row_field(job, "available_jobs")).lower()
                job_type = job_type.replace(" / ", "/")
                
                # Check type match
                match = False
                for dt in desired_types_list:
                    if dt in job_type:
                        match = True
                        break
                
                if not match:
                    continue
                    
                # Check distance
                job_zip = str(get_row_field(job, "company_zip")).strip()
                if job_zip:
                    try:
                        # Extract 5 digit zip just in case
                        job_zip_5 = job_zip[:5]
                        seeker_zip_5 = zipcode[:5]
                        
                        if job_zip_5 == seeker_zip_5:
                            dist_miles = 0.0
                        else:
                            coords1 = get_zip_coordinates(seeker_zip_5)
                            coords2 = get_zip_coordinates(job_zip_5)
                            if coords1 and coords2:
                                dist_miles = calculate_distance(coords1[0], coords1[1], coords2[0], coords2[1])
                            else:
                                dist_miles = float('inf')
                                
                        if dist_miles <= 20:
                            matched_jobs_count += 1
                    except Exception:
                        pass
                        
            report.append({
                "name": name,
                "address": address,
                "skills": skills,
                "desired_types": desired_types_raw,
                "hot_jobs_count": matched_jobs_count
            })
            
        # 5. Export to Google Sheets
        try:
            sh_report = gc.open_by_key("1nI1GA-ajJmZncYzYPSsTY10LXKgyd43dBIYLFsUec2w")
            wks_report = sh_report.sheet1
            
            sheet_data = [["Name", "Address", "Skills / Education", "Desired Job Types", "Hot Jobs within 20 miles"]]
            for r in report:
                sheet_data.append([
                    r["name"], 
                    r["address"], 
                    r["skills"], 
                    r["desired_types"], 
                    str(r["hot_jobs_count"])
                ])
                
            wks_report.clear()
            wks_report.update_values('A1', sheet_data)
        except Exception as e:
            print(f"Error exporting report to Google Sheets: {e}")
            
        return jsonify({"success": True, "report": report})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/search-seekers', methods=['POST'])
def search_seekers():
    data = request.json
    if not data:
        return jsonify({"success": False, "error": "No data provided"}), 400
        
    job_types = data.get("job_types", [])
    address = str(data.get("address", "")).strip()
    radius = data.get("radius", 20)
    name_query = str(data.get("name", "")).strip()
    
    try:
        radius = float(radius)
    except (ValueError, TypeError):
        radius = 20.0
        
    origin_zip = None
    if address:
        # Extract 5-digit zip code from address
        import re
        zip_match = re.search(r'\b\d{5}\b', address)
        if zip_match:
            origin_zip = zip_match.group(0)
        else:
            addr_lower = address.lower()
            for c_name, c_zip in FL_CITY_ZIPS.items():
                if c_name in addr_lower:
                    origin_zip = c_zip
                    break
    
    try:
        # Load seekers from Unemployed List spreadsheet
        seekers_records = get_seekers_records()
        all_jobs = get_master_jobs_records()
        
        nearby = []
        other = []
        has_other = any(jt.lower() == "other" for jt in job_types)
        
        # Normalize helper
        def normalize(t):
            return t.strip().lower().replace(" / ", "/").replace("warehouseing", "warehousing")
            
        normalized_req_types = [normalize(jt) for jt in job_types if jt.strip()]
        
        for idx, seeker in enumerate(seekers_records):
            name = seeker.get("Full Name", seeker.get(" Name", seeker.get("Name", "Unknown"))).strip()
            
            # 1. Filter by Name if provided (semi-loose check)
            if name_query:
                if not matches_name_loose(name_query, name):
                    continue
            
            # 2. Filter by Job Type if name is not provided
            else:
                street = str(seeker.get("Street Address", seeker.get("Street", ""))).strip()
                city = str(seeker.get("City", "")).strip()
                zip_val = str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))).strip()
                
                if zip_val.endswith('.0'):
                    zip_val = zip_val[:-2]
                seeker_zip = zip_val.strip()
                
                # Get and parse desired job types
                seeker_job_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
                
                if job_types and not has_other:
                    seeker_types_list = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
                    match = False
                    for req_type in job_types:
                        if not req_type.strip():
                            continue
                        for st in seeker_types_list:
                            if is_loose_match(st, req_type):
                                match = True
                                break
                        if match:
                            break
                    if not match:
                        continue
            
            # Extract seeker location details
            street = str(seeker.get("Street Address", seeker.get("Street", ""))).strip()
            city = str(seeker.get("City", "")).strip()
            zip_val = str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))).strip()
            
            if zip_val.endswith('.0'):
                zip_val = zip_val[:-2]
            seeker_zip = zip_val.strip()
            
            # Format seeker address
            addr_parts = [p for p in [street, city, seeker_zip] if p]
            seeker_address = ", ".join(addr_parts)
            
            # Get phone and email
            phone = str(seeker.get("Phone", seeker.get("Phone ") or seeker.get("phone", ""))).strip()
            email = str(seeker.get("email") or seeker.get("Email") or seeker.get("Email Address", "")).strip()
            
            # Get and parse desired job types
            seeker_job_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
            
            # Calculate distance
            seeker_zip_5 = resolve_zip(seeker_zip, city)
            dist_miles = float('inf')
            
            if origin_zip and seeker_zip_5:
                origin_zip_5 = origin_zip[:5]
                if seeker_zip_5 == origin_zip_5:
                    dist_miles = 0.0
                else:
                    try:
                        coords1 = get_zip_coordinates(origin_zip_5)
                        coords2 = get_zip_coordinates(seeker_zip_5)
                        if coords1 and coords2:
                            dist_miles = calculate_distance(coords1[0], coords1[1], coords2[0], coords2[1])
                    except Exception:
                        pass
            
            # Count matching jobs
            seeker_types_list = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
            match_count = 0
            for row in all_jobs:
                role = get_row_field(row, "available_jobs")
                job_types_list = [t.strip() for t in str(role).split(",") if t.strip()]
                match = False
                for s_job in seeker_types_list:
                    for jb_job in job_types_list:
                        if is_loose_match(s_job, jb_job):
                            match = True
                            break
                    if match:
                        break
                if match:
                    match_count += 1

            seeker_entry = {
                "row_index": idx + 2,
                "name": name,
                "street": street,
                "city": city,
                "zipcode": seeker_zip,
                "ward": str(seeker.get("Ward", "")).strip(),
                "stake": str(seeker.get("Stake", "")).strip(),
                "phone": phone,
                "email": email,
                "skills_education": str(seeker.get("Skills/Education", "")).strip(),
                "job_needed": str(seeker.get("Company Type", seeker.get("Job Needed", ""))).strip(),
                "desired_job_types": seeker_job_types,
                "job_types": seeker_job_types,
                "general_notes": str(seeker.get("Notes", seeker.get("General Notes", ""))).strip(),
                "resume_assistance": str(seeker.get("Resume Asst Needed", seeker.get("Resume Asst", seeker.get("Resume assistance", "")))).strip().lower() in ["yes", "true", "on"],
                "interview_coaching": str(seeker.get("Interview Coach Needed", seeker.get("Interview Coach", seeker.get("Interview coaching", "")))).strip().lower() in ["yes", "true", "on"],
                "job_search_assistance": str(seeker.get("Job Search Asst Needed", seeker.get("Job Search Asst", seeker.get("Job Search assistance", "")))).strip().lower() in ["yes", "true", "on"],
                "address": seeker_address,
                "distance": round(dist_miles, 1) if dist_miles != float('inf') else "N/A",
                "matching_jobs_count": match_count
            }
            
            if origin_zip and dist_miles <= radius:
                nearby.append(seeker_entry)
            else:
                if name_query and not origin_zip:
                    nearby.append(seeker_entry)
                else:
                    other.append(seeker_entry)
                
        # Sort results by distance
        nearby.sort(key=lambda x: x["distance"] if isinstance(x["distance"], (int, float)) else float('inf'))
        other.sort(key=lambda x: x["distance"] if isinstance(x["distance"], (int, float)) else float('inf'))
        
        return jsonify({
            "success": True,
            "results": {
                "nearby": nearby,
                "other": other
            }
        })
        
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/update-jobseeker-info', methods=['POST'])
def update_jobseeker_info():
    try:
        gc = get_gsheets_client()

        # Get seekers from Unemployed List spreadsheet
        try:
            seekers_records = get_seekers_records()
        except Exception as e:
            return jsonify({"success": False, "error": f"Error fetching seekers: {str(e)}"}), 500

        # Pre-parse seeker desired job types
        parsed_seekers = []
        for seeker in seekers_records:
            seeker_job_type_str = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", ""))))
            if seeker_job_type_str:
                seeker_jobs = [s.strip() for s in seeker_job_type_str.split(",") if s.strip()]
                if seeker_jobs:
                    parsed_seekers.append(seeker_jobs)

        memo = {}
        def get_match_count(avail_str):
            if not avail_str:
                return 0
            if avail_str in memo:
                return memo[avail_str]
            job_types = [j.strip() for j in avail_str.split(",") if j.strip()]
            count = 0
            for s_jobs in parsed_seekers:
                matched = False
                for s_job in s_jobs:
                    for jb_job in job_types:
                        if is_loose_match(s_job, jb_job):
                            matched = True
                            break
                    if matched:
                        break
                if matched:
                    count += 1
            memo[avail_str] = count
            return count

        def update_worksheet_counts(wks, sheet_label):
            all_values = wks.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
            if not all_values or len(all_values) < 1:
                return 0

            headers = all_values[0]

            # Locate or add 'Number of Job Seekers looking for this type of employment' column
            target_header = "Number of Job Seekers looking for this type of employment"
            col_idx = -1
            for i, h in enumerate(headers):
                if str(h).strip().lower() == target_header.lower():
                    col_idx = i + 1
                    break

            if col_idx == -1:
                headers.append(target_header)
                wks.update_row(1, headers)
                col_idx = len(headers)

            # Locate 'Available Jobs' column
            available_jobs_col_idx = -1
            possible_job_headers = ["available jobs", "availible jobs", "job title", "jobs", "title"]
            for i, h in enumerate(headers):
                if str(h).strip().lower() in possible_job_headers:
                    available_jobs_col_idx = i
                    break

            if available_jobs_col_idx == -1:
                raise ValueError(f"Could not find 'Available Jobs' column in {sheet_label} spreadsheet.")

            update_payload = []
            for row in all_values[1:]:
                available_jobs_str = ""
                if available_jobs_col_idx < len(row):
                    available_jobs_str = str(row[available_jobs_col_idx]).strip()
                update_payload.append([str(get_match_count(available_jobs_str))])

            if update_payload:
                def col_idx_to_letter(col):
                    letter = ''
                    while col > 0:
                        col, remainder = divmod(col - 1, 26)
                        letter = chr(65 + remainder) + letter
                    return letter

                col_letter = col_idx_to_letter(col_idx)
                range_str = f"{col_letter}2"
                wks.update_values(crange=range_str, values=update_payload)

            return len(update_payload)

        # 1. Update JobBank spreadsheet
        try:
            sh_jobbank = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
        except Exception:
            sh_jobbank = gc.open_by_key(SPREADSHEET_ID_JOBS)

        try:
            wks_jobbank = sh_jobbank.worksheet_by_title("Destinations")
        except Exception:
            wks_jobbank = sh_jobbank.sheet1

        jobbank_count = update_worksheet_counts(wks_jobbank, "JobBank")

        # 2. Update Phone_Verification_List spreadsheet
        sh_phone = gc.open_by_key(SPREADSHEET_ID_PHONE_VERIFICATION)
        wks_phone = sh_phone.sheet1
        phone_count = update_worksheet_counts(wks_phone, "Phone_Verification_List")

        # Invalidate caches to ensure dashboard and queues show fresh data
        invalidate_cache('master_jobs_records')
        invalidate_cache('new_jobs_records')
        invalidate_cache('phone_verification_records')

        return jsonify({
            "success": True,
            "message": f"Successfully updated jobSeeker counts for {jobbank_count} JobBank rows and {phone_count} Phone Verification rows!"
        })

    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": f"Error updating jobseeker counts: {str(e)}"}), 500
    finally:
        garbage_collector.collect()


def matches_coach_loose(coach_name, user_name):
    if not coach_name or not user_name:
        return False
        
    import re
    # Clean strings: lowercase, remove non-alphanumeric, strip
    c_clean = re.sub(r'[^a-z0-9\s]', ' ', str(coach_name).lower())
    u_clean = re.sub(r'[^a-z0-9\s]', ' ', str(user_name).lower())
    
    c_words = [w.strip() for w in c_clean.split() if w.strip()]
    u_words = [w.strip() for w in u_clean.split() if w.strip()]
    
    if not c_words or not u_words:
        return False
        
    titles = {"e", "elder", "sis", "sister", "s", "br", "brother", "pres", "president"}
    
    # Strip leading title/initial from coach
    if c_words[0] in titles:
        c_words_stripped = c_words[1:]
    else:
        c_words_stripped = c_words
        
    # Strip leading title/initial from user
    if u_words[0] in titles:
        u_words_stripped = u_words[1:]
    else:
        u_words_stripped = u_words
        
    if not c_words_stripped or not u_words_stripped:
        return False
        
    c_remaining = " ".join(c_words_stripped)
    u_remaining = " ".join(u_words_stripped)
    
    # Extract user last name (last word after stripping title)
    u_lastname = u_words_stripped[-1]
    
    # 1. Exact match of remaining names
    if c_remaining == u_remaining:
        return True
        
    # 2. Coach name matches user's last name
    if c_remaining == u_lastname:
        return True
        
    # 3. User's last name is in coach's remaining name (handles compound last names or full names in coach column)
    if u_lastname in c_remaining.split():
        return True
        
    # 4. Fallback: check if the word sets overlap
    c_set = set(c_words_stripped)
    u_set = set(u_words_stripped)
    if u_set.issubset(c_set) or c_set.issubset(u_set):
        return True
        
    return False



@app.route('/api/assigned-seekers', methods=['GET'])
def assigned_seekers():
    coach = request.args.get("coach", "").strip()
    if not coach:
        return jsonify({"success": False, "error": "Coach name is required"}), 400
        
    try:
        seekers_records = get_seekers_records()
        all_jobs = get_master_jobs_records()
        three_weeks_ago = datetime.datetime.now().date() - datetime.timedelta(days=21)
        assigned = []
        
        for idx, seeker in enumerate(seekers_records):
            coach_val = str(seeker.get("Employment Advisor", seeker.get("Employment Coach", ""))).strip()
            if not coach_val:
                continue
                
            if matches_coach_loose(coach_val, coach):
                name = seeker.get("Full Name", seeker.get(" Name", seeker.get("Name", "Unknown"))).strip()
                street = str(seeker.get("Street Address", seeker.get("Street", ""))).strip()
                city = str(seeker.get("City", "")).strip()
                zip_val = str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))).strip()
                
                if zip_val.endswith('.0'):
                    zip_val = zip_val[:-2]
                seeker_zip = zip_val.strip()
                
                addr_parts = [p for p in [street, city, seeker_zip] if p]
                seeker_address = ", ".join(addr_parts)
                
                phone = str(seeker.get("Phone", seeker.get("Phone ") or seeker.get("phone", ""))).strip()
                email = str(seeker.get("email") or seeker.get("Email") or seeker.get("Email Address", "")).strip()
                seeker_job_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
                
                # Count matching jobs (only Currently Hiring Jobs, i.e., currently_hiring & verified within 21 days)
                seeker_types_list = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
                match_count = 0
                for row in all_jobs:
                    is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
                    if is_hiring_val not in ["TRUE", "YES", "1", "Y"]:
                        continue
                    date_verified_str = str(get_row_field(row, "date_verified")).strip()
                    date_obj = parse_date_string(date_verified_str) if date_verified_str else None
                    if not (date_obj is not None and date_obj.date() >= three_weeks_ago):
                        continue

                    role = get_row_field(row, "available_jobs")
                    job_types_list = [t.strip() for t in str(role).split(",") if t.strip()]
                    match = False
                    for s_job in seeker_types_list:
                        for jb_job in job_types_list:
                            if is_loose_match(s_job, jb_job):
                                match = True
                                break
                        if match:
                            break
                    if match:
                        match_count += 1

                seeker_entry = {
                    "row_index": idx + 2,
                    "name": name,
                    "street": street,
                    "city": city,
                    "zipcode": seeker_zip,
                    "ward": str(seeker.get("Ward", "")).strip(),
                    "stake": str(seeker.get("Stake", "")).strip(),
                    "phone": phone,
                    "email": email,
                    "skills_education": str(seeker.get("Skills/Education", "")).strip(),
                    "job_needed": str(seeker.get("Company Type", seeker.get("Job Needed", ""))).strip(),
                    "desired_job_types": seeker_job_types,
                    "job_types": seeker_job_types,
                    "general_notes": str(seeker.get("Notes", seeker.get("General Notes", ""))).strip(),
                    "resume_assistance": str(seeker.get("Resume Asst Needed", seeker.get("Resume Asst", seeker.get("Resume assistance", "")))).strip().lower() in ["yes", "true", "on"],
                    "interview_coaching": str(seeker.get("Interview Coach Needed", seeker.get("Interview Coach", seeker.get("Interview coaching", "")))).strip().lower() in ["yes", "true", "on"],
                    "job_search_assistance": str(seeker.get("Job Search Asst Needed", seeker.get("Job Search Asst", seeker.get("Job Search assistance", "")))).strip().lower() in ["yes", "true", "on"],
                    "address": seeker_address,
                    "matching_jobs_count": match_count
                }
                assigned.append(seeker_entry)
                
        return jsonify({"success": True, "results": assigned})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/seeker-matching-jobs', methods=['GET'])
def seeker_matching_jobs():
    row_index = request.args.get("row_index")
    seeker_job_types = request.args.get("job_types", "")
    seeker_zip = request.args.get("zipcode", "").strip()
    
    try:
        # If row_index is provided, try to fetch the seeker from sheet records first
        if row_index:
            try:
                idx = int(row_index) - 2
                seekers = get_seekers_records()
                if 0 <= idx < len(seekers):
                    seeker = seekers[idx]
                    if not seeker_job_types:
                        seeker_job_types = seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))
                    if not seeker_zip:
                        seeker_zip = resolve_zip(
                            str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))),
                            seeker.get("City", "")
                        )
            except Exception as e:
                print(f"Error fetching seeker by row_index: {e}")
                
        seeker_types_list = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
        
        all_jobs = get_master_jobs_records()
        
        recent = []
        older = []
        
        seeker_zip_5 = resolve_zip(seeker_zip)
        three_weeks_ago = datetime.datetime.now().date() - datetime.timedelta(days=21)
        
        for row in all_jobs:
            company = get_row_field(row, "company_name")
            role = get_row_field(row, "available_jobs")
            
            # Check job type match
            match = False
            job_types_list = [t.strip() for t in str(role).split(",") if t.strip()]
            for s_job in seeker_types_list:
                for jb_job in job_types_list:
                    if is_loose_match(s_job, jb_job):
                        match = True
                        break
                if match:
                    break
                    
            if not match:
                continue
                
            address_val = get_row_field(row, "company_street")
            city_val = get_row_field(row, "company_city")
            state_val = get_row_field(row, "company_state", "FL")
            location = f"{address_val}, {city_val}, {state_val}".strip(", ")
            
            job_zip_val = str(get_row_field(row, "company_zip")).strip()
            job_zip_5 = resolve_zip(job_zip_val, city_val)
            
            dist_miles = float('inf')
            if seeker_zip_5 and job_zip_5:
                if seeker_zip_5 == job_zip_5:
                    dist_miles = 0.0
                else:
                    try:
                        coords1 = get_zip_coordinates(seeker_zip_5)
                        coords2 = get_zip_coordinates(job_zip_5)
                        if coords1 and coords2:
                            dist_miles = calculate_distance(coords1[0], coords1[1], coords2[0], coords2[1])
                    except Exception:
                        pass
                        
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
            is_currently_hiring = is_hiring_val in ["TRUE", "YES", "1", "Y"]
            
            career_website = get_row_field(row, "career_website")
            notes_val = apply_adzuna_label(row, get_row_field(row, "notes"))
            date_verified_str = str(get_row_field(row, "date_verified")).strip()
            date_obj = parse_date_string(date_verified_str) if date_verified_str else None
            is_verified_recently = (date_obj is not None and date_obj.date() >= three_weeks_ago)
            
            job_entry = {
                "company": company or "Unknown",
                "role": role or "Various",
                "location": location,
                "distance": f"{round(dist_miles, 1)} miles" if dist_miles != float('inf') else "N/A",
                "career_website": career_website,
                "notes": notes_val,
                "date_verified": date_verified_str
            }
            
            if is_currently_hiring and is_verified_recently:
                recent.append(job_entry)
            else:
                older.append(job_entry)
                
        # Sort by distance
        recent.sort(key=lambda x: float(x["distance"].split()[0]) if x["distance"] != "N/A" else float('inf'))
        older.sort(key=lambda x: float(x["distance"].split()[0]) if x["distance"] != "N/A" else float('inf'))
        
        return jsonify({
            "success": True,
            "results": {
                "recent": recent,
                "older": older
            }
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/assigned-seekers-matching-jobs', methods=['GET'])
def assigned_seekers_matching_jobs():
    coach = request.args.get("coach", "").strip()
    if not coach:
        return jsonify({"success": False, "error": "Coach name is required"}), 400

    try:
        seekers_records = get_seekers_records()
        all_jobs = get_master_jobs_records()
        three_weeks_ago = datetime.datetime.now().date() - datetime.timedelta(days=21)

        # Pre-filter to only Currently Hiring Jobs (currently_hiring & verified within 21 days)
        hiring_jobs = []
        for row in all_jobs:
            is_hiring_val = str(get_row_field(row, "currently_hiring", "TRUE")).strip().upper()
            if is_hiring_val not in ["TRUE", "YES", "1", "Y"]:
                continue
            date_verified_str = str(get_row_field(row, "date_verified")).strip()
            date_obj = parse_date_string(date_verified_str) if date_verified_str else None
            if not (date_obj is not None and date_obj.date() >= three_weeks_ago):
                continue

            company = get_row_field(row, "company_name") or "Unknown"
            role = get_row_field(row, "available_jobs") or "Various"
            address_val = get_row_field(row, "company_street")
            city_val = get_row_field(row, "company_city")
            state_val = get_row_field(row, "company_state", "FL")
            job_zip_val = str(get_row_field(row, "company_zip")).strip()
            if job_zip_val.endswith('.0'):
                job_zip_val = job_zip_val[:-2]
            addr_parts = [part for part in [address_val, city_val, f"{state_val} {job_zip_val}".strip()] if part]
            address = ", ".join(addr_parts)

            hiring_jobs.append({
                "company": company,
                "address": address,
                "available_jobs": role,
                "career_website": get_row_field(row, "career_website"),
                "job_types_list": [t.strip() for t in str(role).split(",") if t.strip()],
                "job_zip_5": resolve_zip(job_zip_val, city_val),
            })

        grouped = []
        for seeker in seekers_records:
            coach_val = str(seeker.get("Employment Advisor", seeker.get("Employment Coach", ""))).strip()
            if not coach_val or not matches_coach_loose(coach_val, coach):
                continue

            name = seeker.get("Full Name", seeker.get(" Name", seeker.get("Name", "Unknown"))).strip()
            seeker_job_types = str(seeker.get("Desired Job Types", seeker.get("Type of Job Needed", seeker.get("Desired Types", "")))).strip()
            seeker_types_list = [t.strip() for t in seeker_job_types.split(",") if t.strip()]
            seeker_zip_5 = resolve_zip(
                str(seeker.get("ZipCode", seeker.get("Zip", seeker.get("Zipcode", "")))),
                seeker.get("City", "")
            )

            matched_jobs = []
            for job in hiring_jobs:
                match = False
                for s_job in seeker_types_list:
                    for jb_job in job["job_types_list"]:
                        if is_loose_match(s_job, jb_job):
                            match = True
                            break
                    if match:
                        break
                if not match:
                    continue

                dist_miles = float('inf')
                if seeker_zip_5 and job["job_zip_5"]:
                    if seeker_zip_5 == job["job_zip_5"]:
                        dist_miles = 0.0
                    else:
                        try:
                            coords1 = get_zip_coordinates(seeker_zip_5)
                            coords2 = get_zip_coordinates(job["job_zip_5"])
                            if coords1 and coords2:
                                dist_miles = calculate_distance(coords1[0], coords1[1], coords2[0], coords2[1])
                        except Exception:
                            pass

                matched_jobs.append({
                    "company": job["company"],
                    "address": job["address"],
                    "available_jobs": job["available_jobs"],
                    "career_website": job["career_website"],
                    "_dist": dist_miles,
                })

            matched_jobs.sort(key=lambda x: x["_dist"])
            for j in matched_jobs:
                del j["_dist"]

            grouped.append({
                "name": name,
                "job_types": seeker_job_types,
                "jobs": matched_jobs,
            })

        return jsonify({"success": True, "results": grouped})
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/import-jobseekers', methods=['POST'])
def import_jobseekers():
    import zipfile
    import xml.etree.ElementTree as ET
    
    if 'file' not in request.files:
        return jsonify({"success": False, "error": "No file uploaded"}), 400
        
    file = request.files['file']
    if not file.filename:
        return jsonify({"success": False, "error": "Empty filename"}), 400
        
    try:
        # 1. Parse xlsx file from memory
        file_bytes = io.BytesIO(file.read())
        
        with zipfile.ZipFile(file_bytes) as z:
            sheet_names = z.namelist()
            sheet_file = None
            for s in ['xl/worksheets/sheet2.xml', 'xl/worksheets/sheet1.xml', 'xl/worksheets/sheet.xml']:
                if s in sheet_names:
                    sheet_file = s
                    break
            if not sheet_file:
                for name in sheet_names:
                    if name.startswith('xl/worksheets/sheet') and name.endswith('.xml'):
                        sheet_file = name
                        break
            if not sheet_file:
                return jsonify({"success": False, "error": "Could not find any worksheet in the uploaded Excel file."}), 400
                
            # Read shared strings if it exists
            shared_strings = []
            try:
                with z.open('xl/sharedStrings.xml') as sf:
                    tree = ET.parse(sf)
                    root = tree.getroot()
                    ns = {'ns': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                    for si in root.findall('.//ns:si', ns):
                        t_text = []
                        for t_el in si.findall('.//ns:t', ns):
                            t_text.append(t_el.text or '')
                        shared_strings.append(''.join(t_text))
            except KeyError:
                pass
                
            with z.open(sheet_file) as sf:
                tree = ET.parse(sf)
                root = tree.getroot()
                ns = {'ns': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                
                rows = {}
                for row in root.findall('.//ns:row', ns):
                    r_idx = int(row.attrib.get('r', len(rows) + 1))
                    row_data = {}
                    for c in row.findall('ns:c', ns):
                        r_ref = c.attrib.get('r', '')
                        col_letter = ''.join([x for x in r_ref if x.isalpha()])
                        t = c.attrib.get('t', '')
                        v_el = c.find('ns:v', ns)
                        is_el = c.find('ns:is', ns)
                        
                        val = ''
                        if t == 'inlineStr' and is_el is not None:
                            t_el = is_el.find('ns:t', ns)
                            if t_el is not None:
                                val = t_el.text or ''
                        elif v_el is not None:
                            val = v_el.text or ''
                            if t == 's' and shared_strings:
                                try:
                                    val = shared_strings[int(val)]
                                except (ValueError, IndexError):
                                    pass
                        row_data[col_letter] = val
                    rows[r_idx] = row_data

        if not rows:
            return jsonify({"success": False, "error": "Uploaded Excel sheet is empty."}), 400
            
        col_letters = sorted(list(set(col for r in rows.values() for col in r.keys())), key=lambda x: (len(x), x))
        max_row = max(rows.keys())
        
        raw_rows = []
        for r in range(1, max_row + 1):
            if r in rows:
                raw_rows.append([rows[r].get(col, '') for col in col_letters])
            else:
                raw_rows.append(['' for col in col_letters])
                
        excel_headers = [str(h).strip() for h in raw_rows[0]]
        
        imported_seekers = []
        for r in raw_rows[1:]:
            if not any(r):
                continue
            record = {}
            for h, val in zip(excel_headers, r):
                if h:
                    record[h] = val
            imported_seekers.append(record)
            
        # Helper to convert Excel serial dates to string
        def excel_date_to_string(excel_val):
            if not excel_val:
                return ""
            try:
                val_float = float(excel_val)
                base_date = datetime.datetime(1899, 12, 30)
                dt = base_date + datetime.timedelta(days=val_float)
                return dt.strftime("%m/%d/%Y")
            except Exception:
                return str(excel_val).strip()

        # Helper to format 10-digit phone numbers
        def format_phone(phone_val):
            phone_str = str(phone_val).strip()
            digits = ''.join([c for c in phone_str if c.isdigit()])
            if len(digits) == 10:
                return f"{digits[:3]}-{digits[3:6]}-{digits[6:]}"
            elif len(digits) == 11 and digits[0] == '1':
                return f"{digits[1:4]}-{digits[4:7]}-{digits[7:]}"
            return phone_str

        # Helper to clean names for matching
        def clean_name(name_val):
            return ' '.join(str(name_val).strip().lower().replace(',', '').split())

        def clean_phone_10(phone_val):
            if not phone_val:
                return ""
            digits = "".join(c for c in str(phone_val) if c.isdigit())
            if digits.startswith("1") and len(digits) > 10:
                digits = digits[1:]
            return digits[:10]

        def get_name_tokens(name_str):
            import re
            n = str(name_str).lower()
            n = re.sub(r'\(.*?\)', ' ', n)
            n = re.sub(r'[^a-z0-9\s]', ' ', n)
            return [w.strip() for w in n.split() if w.strip()]

        def get_significant_tokens(words):
            sig_words = [w for w in words if len(w) >= 2]
            if not sig_words:
                return words
            return sig_words

        def words_match_loose(w1, w2):
            if w1 == w2:
                return True
            if len(w1) >= 4 and len(w2) >= 4:
                if w1 in w2 or w2 in w1:
                    return True
            import difflib
            if difflib.SequenceMatcher(None, w1, w2).ratio() >= 0.81:
                return True
            return False

        def names_match_loose(name1, name2):
            tokens1 = get_significant_tokens(get_name_tokens(name1))
            tokens2 = get_significant_tokens(get_name_tokens(name2))
            
            if not tokens1 or not tokens2:
                return False
                
            matched_in_1 = set()
            matched_in_2 = set()
            
            for idx1, t1 in enumerate(tokens1):
                for idx2, t2 in enumerate(tokens2):
                    if words_match_loose(t1, t2):
                        matched_in_1.add(idx1)
                        matched_in_2.add(idx2)
                        
            unmatched1 = set(range(len(tokens1))) - matched_in_1
            unmatched2 = set(range(len(tokens2))) - matched_in_2
            
            if unmatched1 and unmatched2:
                return False
                
            min_tokens = min(len(tokens1), len(tokens2))
            match_count = min(len(matched_in_1), len(matched_in_2))
            
            if min_tokens == 1:
                return match_count >= 1
            else:
                return match_count >= 2 and (match_count / min_tokens) >= 0.65

        # 2. Get current seekers from Google Sheets
        gc_client = get_gsheets_client()
        sh_orig = gc_client.open_by_key(SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT)
        wks_orig = sh_orig.sheet1
        all_values = wks_orig.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
        
        # Target Spreadsheet ID: Pointed back to the backup/testing sheet for manual review
        IMPORT_SPREADSHEET_ID = "10oSm0DQmqg6GgZKsUxwmmuMzqOnFZihfOIuqcpgkW6M"
        
        if not all_values:
            return jsonify({"success": False, "error": "Target Job Seekers sheet is empty or has no headers."}), 400
            
        headers = all_values[0]
        
        # Locate indices of target fields in Google Sheet
        name_col_idx = -1
        phone_col_idx = -1
        last_contact_col_idx = -1
        coach_col_idx = -1
        date_entered_idx = -1
        
        for idx, h in enumerate(headers):
            h_clean = str(h).strip().lower()
            if h_clean == "name":
                name_col_idx = idx
            elif h_clean.startswith("phone") and phone_col_idx == -1:
                # Store first phone column
                phone_col_idx = idx
            elif h_clean == "last date contacted":
                last_contact_col_idx = idx
            elif h_clean in ["employment coach", "employment advisor"]:
                coach_col_idx = idx
            elif h_clean == "date entered":
                date_entered_idx = idx
                
        if name_col_idx == -1:
            return jsonify({"success": False, "error": "Could not find 'Name' column in Unemployed List spreadsheet headers."}), 400

        # Build list of existing records with details for robust matching
        existing_seekers = []
        for row_data in all_values[1:]:
            if len(row_data) > name_col_idx:
                n_val = row_data[name_col_idx]
                if n_val:
                    p_val = ""
                    if phone_col_idx != -1 and phone_col_idx < len(row_data):
                        p_val = row_data[phone_col_idx]
                    existing_seekers.append({
                        "name": n_val,
                        "phone": p_val,
                        "row_data": row_data,
                        "matched": False
                    })

        # Merge process
        new_rows = []
        imported_clean_names = set()
        
        for seeker in imported_seekers:
            full_name = str(seeker.get('Full Name', '')).strip()
            if not full_name:
                continue
                
            c_name = clean_name(full_name)
            if c_name in imported_clean_names:
                continue
            imported_clean_names.add(c_name)
            
            raw_phone = seeker.get('Phone', '')
            formatted_phone = format_phone(raw_phone)
            advisor = str(seeker.get('Employment Advisor', '')).strip()
            last_contact = excel_date_to_string(seeker.get('Last Contact', ''))
            
            # Find matching existing seeker using hybrid logic
            matched_existing = None
            for es in existing_seekers:
                p_existing = clean_phone_10(es["phone"])
                p_imported = clean_phone_10(raw_phone)
                
                # 1. Conflict Check: if both have phone numbers, and they don't match, reject
                if p_existing and p_imported and p_existing != p_imported:
                    continue
                    
                is_match = False
                # 2. If phone matches exactly (and is not empty), we only require at least one shared significant name token
                if p_existing and p_imported and p_existing == p_imported:
                    tokens1 = get_significant_tokens(get_name_tokens(es["name"]))
                    tokens2 = get_significant_tokens(get_name_tokens(full_name))
                    for t1 in tokens1:
                        for t2 in tokens2:
                            if words_match_loose(t1, t2):
                                is_match = True
                                break
                        if is_match:
                            break
                else:
                    # 3. Otherwise (phone is missing or one is missing), we require name match (exact or loose names_match_loose)
                    ec1 = " ".join(get_name_tokens(es["name"]))
                    ec2 = " ".join(get_name_tokens(full_name))
                    if ec1 == ec2:
                        is_match = True
                    else:
                        is_match = names_match_loose(es["name"], full_name)
                        
                if is_match:
                    matched_existing = es
                    break
                    
            if matched_existing:
                # Existing seeker: update ONLY Last Date Contacted, keep everything else
                matched_existing["matched"] = True
                row_data = list(matched_existing["row_data"])
                while len(row_data) < len(headers):
                    row_data.append("")
                if last_contact_col_idx != -1:
                    row_data[last_contact_col_idx] = last_contact
                new_rows.append(row_data)
            else:
                # New seeker: add them to the sheet and populate Name, Phone (first), Advisor, Last Date Contacted
                row_data = [""] * len(headers)
                row_data[name_col_idx] = full_name
                if phone_col_idx != -1:
                    row_data[phone_col_idx] = formatted_phone
                if coach_col_idx != -1:
                    row_data[coach_col_idx] = advisor
                if last_contact_col_idx != -1:
                    row_data[last_contact_col_idx] = last_contact
                if date_entered_idx != -1:
                    row_data[date_entered_idx] = datetime.datetime.now().strftime("%m/%d/%Y")
                new_rows.append(row_data)
                
        # Now add existing seekers who are NOT in the imported list (outdated seekers), and highlight them
        outdated_row_indices = []
        outdated_count = 0
        
        for es in existing_seekers:
            if not es["matched"]:
                row_data_list = list(es["row_data"])
                while len(row_data_list) < len(headers):
                    row_data_list.append("")
                new_rows.append(row_data_list)
                outdated_row_indices.append(len(new_rows) + 1)
                outdated_count += 1
                
        # Bulk update the sheet (writes to the target spreadsheet)
        sh_target = gc_client.open_by_key(IMPORT_SPREADSHEET_ID)
        wks_target = sh_target.sheet1
        
        final_grid = [headers] + new_rows
        
        # Clear sheet from row 2 onwards (clears both values and cell formatting)
        wks_target.clear(start='A2', fields='*')
        # Overwrite content starting at A1 (keeps header format but writes new values)
        wks_target.update_values(crange='A1', values=final_grid)
        
        # Apply light red/coral highlight to the outdated rows
        if outdated_row_indices:
            def col_idx_to_letter(col):
                letter = ''
                while col > 0:
                    col, remainder = divmod(col - 1, 26)
                    letter = chr(65 + remainder) + letter
                return letter
            
            last_col_letter = col_idx_to_letter(len(headers))
            ranges_to_highlight = [f"A{r}:{last_col_letter}{r}" for r in outdated_row_indices]
            wks_target.apply_format(ranges=ranges_to_highlight, format_info={'backgroundColor': {'red': 1.0, 'green': 0.85, 'blue': 0.85}})
        
        # Invalidate caches only if we wrote back to the original sheet
        if IMPORT_SPREADSHEET_ID == SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT:
            invalidate_cache('seekers_records')
            invalidate_cache('new_seekers_records')
        
        # Recalculate stats counts
        updated_count = len([es for es in existing_seekers if es["matched"]])
        added_count = len(new_rows) - len(existing_seekers)
        
        return jsonify({
            "success": True, 
            "message": f"Successfully synced Unemployed List! Added {added_count}, updated {updated_count}, and highlighted {outdated_count} outdated seekers for manual review.",
            "url": sh_target.url
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


RAPIDAPI_KEY = os.environ.get("RAPIDAPI_KEY", "457db76ea4msh6e72f507cddeb59p195bfcjsn8d2af1826386")
JSEARCH_HOST = "jsearch.p.rapidapi.com"
JSEARCH_SHEET_ID = "1vyLxy_biwu0eKclIupvoXa71dolrw7_faHDDiLbozxw"
ADZUNA_APP_ID = os.environ.get("ADZUNA_APP_ID", "72768e34")
ADZUNA_APP_KEY = os.environ.get("ADZUNA_APP_KEY", "9315c49fafff55ed6d8d0d932cca6f58")

def extract_street_address_and_zip(j):
    street_addr = j.get('job_street_address') or ''
    if isinstance(street_addr, str):
        street_addr = street_addr.strip()
    else:
        street_addr = ''

    if not street_addr:
        addr_lines = j.get('job_address_lines')
        if isinstance(addr_lines, list) and addr_lines:
            street_addr = ", ".join([str(line).strip() for line in addr_lines if line and str(line).strip()])
        elif isinstance(addr_lines, str) and addr_lines.strip():
            street_addr = addr_lines.strip()

    zip_code = str(j.get('job_postal_code') or '').strip()

    street_pattern = re.compile(
        r'\b(\d{1,5}\s+(?:[NnSsEeWw]\.?\s+)?(?:[A-Za-z0-9\.\'-]+\s+){1,4}(?:Street|St|Avenue|Ave|Boulevard|Blvd|Road|Rd|Drive|Dr|Parkway|Pkwy|Highway|Hwy|Way|Court|Ct|Lane|Ln|Circle|Cir|Trail|Trl|Suite|Ste|Unit|#)\b\.?)',
        re.IGNORECASE
    )

    zip_pattern = re.compile(r'\b(\d{5})(?:-\d{4})?\b')

    # Scan full un-truncated job description
    desc = (j.get('job_description') or '')
    if not street_addr and desc:
        for line in desc.split('\n'):
            line_str = line.strip()
            match = street_pattern.search(line_str)
            if match:
                addr_candidate = match.group(1).strip().strip(',')
                if not addr_candidate.startswith('$'):
                    street_addr = addr_candidate
                    break

    # Scan job title for street addresses
    if not street_addr:
        title_match = street_pattern.search(j.get('job_title', ''))
        if title_match:
            street_addr = title_match.group(1).strip().strip(',')

    # Scan URL slugs from apply links
    if not street_addr:
        urls_to_check = [j.get('job_apply_link', '')]
        for opt in j.get('apply_options', []):
            if isinstance(opt, dict) and opt.get('apply_link'):
                urls_to_check.append(opt.get('apply_link'))
        for u in urls_to_check:
            if not u:
                continue
            decoded_u = urllib.parse.unquote(u).replace('-', ' ')
            match = street_pattern.search(decoded_u)
            if match:
                candidate = match.group(1).strip().strip(',')
                if not candidate.startswith('$'):
                    street_addr = candidate
                    break

    # Zip code extraction fallback
    if not zip_code and desc:
        zip_match = zip_pattern.search(desc)
        if zip_match:
            candidate_zip = zip_match.group(1)
            if candidate_zip not in ['2024', '2025', '2026', '2027']:
                zip_code = candidate_zip

    return street_addr, zip_code


def is_location_match(j, target_location):
    if not target_location:
        return True

    parts = [p.strip() for p in target_location.split(',')]
    target_city = parts[0].lower() if parts else ""
    target_state = parts[1].lower() if len(parts) > 1 else ""

    state_map = {
        'fl': 'fl', 'florida': 'fl',
        'dc': 'dc', 'district of columbia': 'dc',
        'va': 'va', 'virginia': 'va',
        'md': 'md', 'maryland': 'md',
        'ga': 'ga', 'georgia': 'ga',
        'ny': 'ny', 'new york': 'ny',
        'ca': 'ca', 'california': 'ca',
        'tx': 'tx', 'texas': 'tx',
        'nc': 'nc', 'north carolina': 'nc'
    }

    job_city = str(j.get('job_city') or '').strip().lower()
    job_state = str(j.get('job_state') or '').strip().lower()
    job_loc = str(j.get('job_location') or '').strip().lower()

    job_state_code = state_map.get(job_state, job_state[:2] if len(job_state) >= 2 else job_state)
    target_state_code = state_map.get(target_state, target_state[:2] if len(target_state) >= 2 else target_state)

    if job_state_code and target_state_code:
        if job_state_code != target_state_code:
            return False

    if not job_state_code and target_state_code:
        if f", {target_state_code}" not in job_loc and target_state not in job_loc:
            return False

    return True


def search_company_career_sites(company_name, location):
    """
    Search company career sites for job postings when JSearch API limit is reached or as a direct career site fallback.
    """
    query = f"{company_name} careers jobs {location}"
    url = "https://lite.duckduckgo.com/lite/"
    data = urllib.parse.urlencode({'q': query}).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Content-Type': 'application/x-www-form-urlencoded'
    })
    postings = []
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            html = resp.read().decode('utf-8')
            links = []
            for m in re.finditer(r'<a\s+([^>]+)>(.*?)</a>', html, re.DOTALL | re.IGNORECASE):
                attrs, text = m.groups()
                href_m = re.search(r'href="([^"]+)"', attrs, re.IGNORECASE)
                if href_m:
                    links.append((href_m.group(1), text))

            snippets = re.findall(r'<td\s+class="result-snippet"[^>]*>(.*?)</td>', html, re.DOTALL | re.IGNORECASE)
            
            city_val = location.split(',')[0].strip() if ',' in location else location
            state_val = location.split(',')[1].strip() if ',' in location else ''

            for i, (href, text) in enumerate(links):
                clean_t = re.sub(r'<[^>]+>', '', text).strip()
                if not clean_t or href.startswith('#') or 'duckduckgo.com' in href:
                    continue
                if 'indeed.com' in href.lower():
                    continue

                snip = ""
                if i < len(snippets):
                    snip = re.sub(r'<[^>]+>', '', snippets[i]).strip()
                    snip = snip.replace('&amp;', '&').replace('&#x27;', "'").replace('&quot;', '"')

                postings.append({
                    'job_title': clean_t,
                    'employer_name': company_name,
                    'job_apply_link': href,
                    'job_description': snip,
                    'job_city': city_val,
                    'job_state': state_val,
                    'job_publisher': 'Company Career Portal'
                })
    except Exception as e:
        print(f"Error searching career site for '{company_name}': {e}")
    return postings


def search_adzuna(search_term, location):
    """
    Query the Adzuna API (free job aggregator) for job postings for a search term and location.
    Results are normalized into the same shape as JSearch results so they flow through
    the existing filtering / row-building logic.
    """
    postings = []
    try:
        params = urllib.parse.urlencode({
            'app_id': ADZUNA_APP_ID,
            'app_key': ADZUNA_APP_KEY,
            'what': search_term,
            'where': location,
            'results_per_page': 10,
        })
        api_url = f"https://api.adzuna.com/v1/api/jobs/us/search/1?{params}"
        req = urllib.request.Request(api_url, headers={
            'Accept': 'application/json',
            'User-Agent': 'Mozilla/5.0'
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode('utf-8'))

        parts = [p.strip() for p in location.split(',')]
        city_val = parts[0] if parts else location
        state_val = parts[1] if len(parts) > 1 else ''

        for r in data.get('results', []):
            min_sal = r.get('salary_min') or ''
            max_sal = r.get('salary_max') or ''
            postings.append({
                'job_title': (r.get('title') or '').strip(),
                'employer_name': str((r.get('company') or {}).get('display_name') or '').strip(),
                'job_apply_link': (r.get('redirect_url') or '').strip(),
                'job_description': (r.get('description') or '').strip(),
                'job_city': city_val,
                'job_state': state_val,
                'job_min_salary': min_sal,
                'job_max_salary': max_sal,
                'job_salary_period': 'year' if (min_sal or max_sal) else '',
                'job_publisher': 'Adzuna',
                'adzuna_geo': True
            })
    except Exception as e:
        print(f"Error querying Adzuna for '{search_term}': {e}")
    return postings


@app.route('/api/export-jsearch-jobs', methods=['POST'])
def export_jsearch_jobs():
    try:
        gc = get_gsheets_client()
        sh = gc.open_by_key(JSEARCH_SHEET_ID)
        
        # 1. Read 'JobTypes to Search' worksheet
        try:
            wks_types = sh.worksheet_by_title('JobTypes to Search')
        except pygsheets.WorksheetNotFound:
            return jsonify({"success": False, "error": "Worksheet 'JobTypes to Search' not found in spreadsheet."}), 400

        type_records = wks_types.get_all_records()
        if not type_records:
            return jsonify({"success": False, "error": "No records found in 'JobTypes to Search' worksheet."}), 400

        # Extract search location from column 'City for Search Area (only one location can be listed)'
        search_location = ""
        keywords = []
        for r in type_records:
            job_type = str(r.get('Job Types', '')).strip()
            if job_type:
                keywords.append(job_type)
            loc = str(r.get('City for Search Area (only one location can be listed)', '')).strip()
            if loc and not search_location:
                search_location = loc

        if not search_location:
            search_location = "Kissimmee, FL"

        # 2. Check for optional 'Companies to Search' worksheet, or default to featured enterprise list
        target_companies = ['Walmart', 'Publix', 'McDonalds']
        try:
            wks_companies = sh.worksheet_by_title('Companies to Search')
            comp_records = wks_companies.get_all_records()
            for r in comp_records:
                c_name = str(r.get('Company', '') or r.get('Company Name', '') or r.get('Companies', '') or r.get('Job Types', '')).strip()
                if c_name and c_name not in target_companies:
                    target_companies.append(c_name)
        except Exception:
            pass

        # 3. Access 'Job_Postings' worksheet
        try:
            wks_postings = sh.worksheet_by_title('Job_Postings')
        except pygsheets.WorksheetNotFound:
            return jsonify({"success": False, "error": "Worksheet 'Job_Postings' not found in spreadsheet."}), 400

        headers = wks_postings.get_row(1)

        # Clear previously exported jobs before running fresh export
        existing_records = wks_postings.get_all_records()
        manual_rows = []
        for r in existing_records:
            val_by = str(r.get('Validated/Entered By (Name)', '')).strip()
            ent_by = str(r.get('Entered by - Name', '')).strip()
            if val_by not in ['JSearch API', 'Career Site Search'] and ent_by != 'System Import':
                row_vals = [str(r.get(h, '')) for h in headers]
                manual_rows.append(row_vals)

        wks_postings.clear(start='A2')
        if manual_rows:
            wks_postings.update_values(crange='A2', values=manual_rows)

        # Build existing keys set from preserved manual rows
        existing_keys = set()
        for r in existing_records:
            val_by = str(r.get('Validated/Entered By (Name)', '')).strip()
            ent_by = str(r.get('Entered by - Name', '')).strip()
            if val_by not in ['JSearch API', 'Career Site Search'] and ent_by != 'System Import':
                comp = str(r.get('Name', '')).strip().lower()
                title = str(r.get('Available Jobs', '')).strip().lower()
                url = str(r.get('Career Page', '')).strip().lower()
                if comp or title:
                    existing_keys.add((comp, title))
                    if url:
                        existing_keys.add((comp, title, url))

        # Build combined list of search targets (Job Categories + Target Companies)
        search_targets = []
        for kw in keywords:
            search_targets.append({
                'query': f"{kw} in {search_location}",
                'industry_label': kw,
                'target_type': 'category'
            })
        for comp in target_companies:
            search_targets.append({
                'query': f"{comp} in {search_location}",
                'company_name': comp,
                'industry_label': f"Featured Employer ({comp})",
                'target_type': 'company'
            })

        # 4. Query JSearch API & Career Sites for search targets
        today_str = datetime.date.today().strftime('%m/%d/%Y')
        all_new_rows = []
        total_fetched = 0
        skipped_duplicates = 0
        api_errors = []
        jsearch_limit_exceeded = False
        jsearch_limit_error_msg = ""

        req_data = request.get_json(silent=True) or {}
        current_rapidapi_key = req_data.get('rapidapi_key') or os.environ.get("RAPIDAPI_KEY", RAPIDAPI_KEY)

        for target in search_targets:
            target_type = target.get('target_type', 'category')
            search_query = target['query']
            industry_label = target['industry_label']
            jobs = []
            fetched_from_career_site = False

            # Skip JSearch API for job categories if request limit is exceeded
            if not jsearch_limit_exceeded:
                encoded_query = urllib.parse.quote(search_query)
                api_url = f"https://{JSEARCH_HOST}/search-v2?query={encoded_query}&page=1&num_pages=1"

                req = urllib.request.Request(api_url)
                req.add_header('x-rapidapi-key', current_rapidapi_key)
                req.add_header('x-rapidapi-host', JSEARCH_HOST)
                req.add_header('Accept', 'application/json')
                req.add_header('User-Agent', 'Mozilla/5.0')

                try:
                    with urllib.request.urlopen(req, timeout=15) as resp:
                        raw_text = resp.read().decode('utf-8')
                        data = json.loads(raw_text)
                        data_payload = data.get('data', {})
                        if isinstance(data_payload, dict):
                            jobs = data_payload.get('jobs', [])
                        elif isinstance(data_payload, list):
                            jobs = data_payload
                        else:
                            jobs = []
                except urllib.error.HTTPError as http_err:
                    try:
                        err_body = json.loads(http_err.read().decode('utf-8'))
                        err_detail = err_body.get('message', str(http_err.reason))
                    except Exception:
                        err_detail = str(http_err.reason)
                    err_msg = f"HTTP {http_err.code}: {err_detail}"
                    print(f"Error querying JSearch for '{search_query}': {err_msg}")
                    api_errors.append(f"'{search_query}': {err_msg}")

                    # Detect request limit / quota exceeded
                    is_limit_err = (http_err.code == 429) or any(k in err_detail.lower() for k in ['exceeded', 'limit', 'quota', '429', 'too many requests', 'rate limit', 'subscription'])
                    if is_limit_err:
                        jsearch_limit_exceeded = True
                        jsearch_limit_error_msg = f"JSearch API request limit has been exceeded ({err_msg})."
                except Exception as api_err:
                    print(f"Error querying JSearch for '{search_query}': {api_err}")
                    api_errors.append(f"'{search_query}': {str(api_err)}")
                    if any(k in str(api_err).lower() for k in ['exceeded', 'limit', 'quota', '429', 'too many requests', 'rate limit']):
                        jsearch_limit_exceeded = True
                        jsearch_limit_error_msg = f"JSearch API request limit has been exceeded ({api_err})."

            # Fallback to direct company career site search for company targets if JSearch returned no jobs or hit limit
            if target_type == 'company' and not jobs:
                c_name = target.get('company_name', '')
                if c_name:
                    career_jobs = search_company_career_sites(c_name, search_location)
                    if career_jobs:
                        jobs = career_jobs
                        fetched_from_career_site = True

            # Adzuna API (free source) for every target - runs even when JSearch quota is exceeded
            what_term = target.get('company_name') or industry_label
            adzuna_jobs = search_adzuna(what_term, search_location)
            jobs = jobs + adzuna_jobs

            for j in jobs:
                # Location validation check for JSearch results (Adzuna already geo-filtered server-side)
                adzuna_geo = bool(j.get('adzuna_geo'))
                if not fetched_from_career_site and not adzuna_geo and not is_location_match(j, search_location):
                    continue

                job_title = (j.get('job_title') or '').strip()
                company = (j.get('employer_name') or target.get('company_name', '')).strip()
                city = (j.get('job_city') or '').strip()
                state = (j.get('job_state') or '').strip()
                url = (j.get('job_apply_link') or '').strip()
                publisher = (j.get('job_publisher') or '').strip()
                apply_options = j.get('apply_options', [])

                # Filter out Indeed jobs (check for non-Indeed alternative link if primary is Indeed)
                final_url = url
                if 'indeed' in final_url.lower() or 'indeed' in publisher.lower():
                    alt_url = None
                    for opt in apply_options:
                        if isinstance(opt, dict) and opt.get('apply_link'):
                            opt_link = str(opt.get('apply_link')).strip()
                            if 'indeed' not in opt_link.lower():
                                alt_url = opt_link
                                break
                    if alt_url:
                        final_url = alt_url
                    else:
                        final_url = ""

                if not final_url or 'indeed' in final_url.lower():
                    continue

                url = final_url
                snippet = (j.get('job_description') or '').strip()

                # Deduplication check
                comp_name = company if company else job_title
                comp_key = comp_name.lower().strip()
                title_key = job_title.lower().strip()
                url_key = url.lower().strip()

                comp_title_pair = (comp_key, title_key)
                url_pair = (comp_key, title_key, url_key) if url_key else None

                if comp_title_pair in existing_keys or (url_pair and url_pair in existing_keys):
                    skipped_duplicates += 1
                    continue

                # Add to existing keys to prevent duplicates within this batch
                existing_keys.add(comp_title_pair)
                if url_pair:
                    existing_keys.add(url_pair)

                if len(snippet) > 500:
                    snippet = snippet[:497] + '...'

                street_addr, zip_code = extract_street_address_and_zip(j)

                # Exclude Walmart, Publix, and McDonalds jobs if they lack a complete street address
                is_featured_company = any(c in company.lower() for c in ['walmart', 'publix', 'mcdonald'])
                if is_featured_company and not street_addr.strip() and not fetched_from_career_site:
                    continue

                loc = f"{city}, {state}" if (city and state) else (city or state or search_location)
                full_address = f"{street_addr}, {loc}".strip(", ") if street_addr else loc

                # Check salary info if present
                min_sal = j.get('job_min_salary')
                max_sal = j.get('job_max_salary')
                sal_period = j.get('job_salary_period')
                salary_info = ""
                if min_sal and max_sal:
                    salary_info = f" Salary: ${min_sal} - ${max_sal} ({sal_period})."
                elif min_sal:
                    salary_info = f" Salary: ${min_sal} ({sal_period})."

                notes = f"{snippet}{salary_info}".strip()

                # Adzuna ToS compliance: label Adzuna-sourced postings in the notes area
                if adzuna_geo:
                    notes = f"{notes} [Source: Adzuna]".strip()

                validated_by = 'Career Site Search' if fetched_from_career_site else ('Adzuna API' if adzuna_geo else 'JSearch API')

                # Construct row object matching headers
                row_dict = {
                    'Name': company if company else job_title,
                    'Address': street_addr,
                    'City': city,
                    'State': state,
                    'Zip': zip_code,
                    'Hiring Contact': '',
                    'Hiring Contact Phone': '',
                    'Hiring Contact email': '',
                    'Currently Hiring': 'True',
                    'Available Jobs': job_title,
                    'Company Type / Industry': industry_label,
                    'Career Page': url,
                    'General Notes': notes,
                    'Number of Job Seekers looking for this type of employment': '',
                    'Date last verified': today_str,
                    'Validated/Entered By (Name)': validated_by,
                    'Requries Action': '',
                    'Full Address (do not enter this manually)': full_address,
                    'Entered by - Name': 'System Import',
                    'Ward': '',
                    'Stake': '',
                    'Phone': '',
                    'email': '',
                    'Potential Duplicate': ''
                }

                # Build ordered row list based on headers
                row_vals = [str(row_dict.get(h, '')) for h in headers]
                all_new_rows.append(row_vals)
                total_fetched += 1

        # 5. Append new rows to 'Job_Postings' worksheet starting at Column A
        if all_new_rows:
            col1_vals = wks_postings.get_col(1, include_tailing_empty=False)
            next_row = max(2, len(col1_vals) + 1)
            wks_postings.update_values(crange=f'A{next_row}', values=all_new_rows)

        dup_msg = f" ({skipped_duplicates} existing duplicate job(s) skipped)" if skipped_duplicates > 0 else ""

        if jsearch_limit_exceeded:
            limit_msg = jsearch_limit_error_msg or "JSearch API request limit has been exceeded."
            if total_fetched > 0:
                summary_msg = f"{limit_msg} Searched target company career sites and exported {total_fetched} job posting(s){dup_msg} to the spreadsheet for location: {search_location}."
            else:
                summary_msg = f"{limit_msg} Searched target company career sites for location: {search_location}."

            return jsonify({
                "success": True if (total_fetched > 0 or skipped_duplicates > 0) else False,
                "jsearch_limit_exceeded": True,
                "error": limit_msg,
                "warning": "JSearch API request limit has been exceeded. Target company career sites were searched for job openings.",
                "message": summary_msg,
                "count": total_fetched,
                "skipped_duplicates": skipped_duplicates,
                "url": f"https://docs.google.com/spreadsheets/d/{JSEARCH_SHEET_ID}/edit#gid=0"
            })

        if total_fetched == 0 and skipped_duplicates == 0 and api_errors:
            return jsonify({
                "success": False,
                "error": f"JSearch API returned error: {api_errors[0]}. Please verify RapidAPI subscription & Key.",
                "details": f"API Errors: {'; '.join(api_errors)}"
            }), 400

        return jsonify({
            "success": True,
            "message": f"Successfully processed job export for {len(keywords)} job categories and {len(target_companies)} target companies ({total_fetched} new job postings exported{dup_msg} for location: {search_location}).",
            "count": total_fetched,
            "skipped_duplicates": skipped_duplicates,
            "url": f"https://docs.google.com/spreadsheets/d/{JSEARCH_SHEET_ID}/edit#gid=0"
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server error exporting JSearch jobs", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


def parse_csv_complex_field(val):
    if not val or not str(val).strip():
        return ""
    val_str = str(val).strip()
    try:
        data = json.loads(val_str)
        if isinstance(data, list):
            items = []
            for item in data:
                if isinstance(item, dict) and 'Value' in item:
                    v = str(item['Value']).strip()
                    if v:
                        items.append(v)
                elif isinstance(item, str):
                    v = item.strip()
                    if v:
                        items.append(v)
            return ", ".join(items)
        elif isinstance(data, dict) and 'Value' in data:
            return str(data['Value']).strip()
    except Exception:
        pass
    return val_str


@app.route('/api/sync-jobseekers-csv-to-drive', methods=['POST'])
def sync_jobseekers_csv_to_drive():
    try:
        uploaded_file = request.files.get('file')
        if not uploaded_file or not uploaded_file.filename:
            return jsonify({"success": False, "error": "No CSV file uploaded. Please select a CSV file from your computer."}), 400

        raw_bytes = uploaded_file.read()
        if not raw_bytes:
            return jsonify({"success": False, "error": "The selected CSV file is empty."}), 400

        try:
            csv_text = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            csv_text = raw_bytes.decode('latin-1')

        reader = csv.DictReader(io.StringIO(csv_text))
        if not reader.fieldnames:
            return jsonify({"success": False, "error": "Could not read CSV headers from the selected file."}), 400

        headers = [
            'Full Name',
            'Employment Advisor',
            'Phone',
            'City',
            'Street Address',
            'ZipCode',
            'Desired Job Types',
            'Special Considerations',
            'Engagement Level',
            'Comments'
        ]

        matrix = [headers]

        for r in reader:
            row = [
                r.get('FullName', '').strip(),
                r.get('EmploymentAdvisor', '').strip(),
                r.get('Phone', '').strip(),
                r.get('City', '').strip(),
                r.get('StreetAddress', '').strip(),
                r.get('ZipCode', '').strip(),
                parse_csv_complex_field(r.get('JobTypesDesired')),
                parse_csv_complex_field(r.get('SpecialConsiderations')),
                parse_csv_complex_field(r.get('EngagementLevel')),
                r.get('Comments', '').strip()
            ]
            matrix.append(row)

        gc = get_gsheets_client()
        sh = gc.open_by_key(SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT)
        wks = sh.sheet1

        # Delete any pre-existing data on the Google Drive file
        wks.clear()

        # Update Google Drive file with translated human-readable data
        wks.update_values(crange='A1', values=matrix)
        invalidate_cache('seekers_records')

        sheet_url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID_JOBSEEKERS_CSV_EXPORT}/edit#gid=0"

        return jsonify({
            "success": True,
            "message": f"Successfully imported data from {uploaded_file.filename} and saved {len(matrix) - 1} records to Google Drive!",
            "count": len(matrix) - 1,
            "url": sheet_url
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error syncing JobSeeker CSV to Google Drive", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/update-hot-jobs-map', methods=['POST'])
def update_hot_jobs_map():
    try:
        gc = get_gsheets_client()

        # 1. Fetch JobBank jobs
        try:
            sh_jb = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
        except Exception:
            sh_jb = gc.open_by_key(SPREADSHEET_ID_JOBS)

        try:
            wks_jb = sh_jb.worksheet_by_title("Destinations")
        except Exception:
            wks_jb = sh_jb.sheet1

        jb_values = wks_jb.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
        if not jb_values or len(jb_values) < 1:
            return jsonify({"success": False, "error": "JobBank spreadsheet is empty."}), 400

        jb_headers = jb_values[0]

        # 2. Open HotJobsMapFile
        sh_map = gc.open_by_key(SPREADSHEET_ID_HOT_JOBS_MAP)
        wks_map = sh_map.sheet1

        map_headers = wks_map.get_row(1)
        while map_headers and not str(map_headers[-1]).strip():
            map_headers.pop()

        if not map_headers:
            map_headers = [
                'Name', 'Address', 'City', 'State', 'Zip',
                'Hiring Contact', 'Hiring Contact Phone', 'Hiring Contact email',
                'Currently Hiring', 'Available Jobs', 'Company Type / Industry',
                'Career Page', 'General Notes',
                'Number of Job Seekers looking for this type of employment',
                'Date last verified', 'Validated/Entered By (Name)',
                'Requries Action', 'Full Address (do not enter this manually)'
            ]

        # 3. Filter jobs validated in the last 3 weeks and Currently Hiring = TRUE
        now = datetime.datetime.now()
        three_weeks_ago = now - datetime.timedelta(days=21)

        matched_rows = []
        for row in jb_values[1:]:
            row_dict = dict(zip(jb_headers, row))
            company_name = str(get_row_field(row_dict, 'company_name')).strip()
            if not company_name:
                continue

            is_hiring_val = str(get_row_field(row_dict, 'currently_hiring', 'TRUE')).strip().upper()
            if is_hiring_val not in ['TRUE', 'YES', '1', 'Y']:
                continue

            date_str = str(get_row_field(row_dict, 'date_verified')).strip()
            if not date_str:
                continue
            date_obj = parse_date_string(date_str)
            if not date_obj or date_obj < three_weeks_ago:
                continue

            # Build map row formatted according to map_headers
            map_row = []
            for h in map_headers:
                val = str(row_dict.get(h, '')).strip()
                if h == 'Full Address (do not enter this manually)' and not val:
                    street = str(row_dict.get('Address', '')).strip()
                    city = str(row_dict.get('City', '')).strip()
                    zip_val = str(row_dict.get('Zip', '')).strip()
                    if street or city or zip_val:
                        val = f"{street}, {city} {zip_val}".strip(", ")
                map_row.append(val)
            matched_rows.append(map_row)

        # 4. Update HotJobsMapFile worksheet
        needed_rows = len(matched_rows) + 5
        if needed_rows > wks_map.rows:
            wks_map.add_rows(needed_rows - wks_map.rows)

        wks_map.clear(start='A2')
        if matched_rows:
            wks_map.update_values(crange='A2', values=matched_rows)

        return jsonify({
            "success": True,
            "message": f"Successfully updated HotJobsMapFile with {len(matched_rows)} validated hot jobs from the last three weeks!",
            "count": len(matched_rows),
            "url": sh_map.url
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error updating HotJobsMapFile", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/detect-jobbank-duplicates', methods=['POST'])
def detect_jobbank_duplicates():
    try:
        gc = get_gsheets_client()

        # Open JobBank spreadsheet
        try:
            sh_jb = gc.open_by_key(SPREADSHEET_ID_MASTER_JOBBANK)
        except Exception:
            sh_jb = gc.open_by_key(SPREADSHEET_ID_JOBS)

        try:
            wks_jb = sh_jb.worksheet_by_title("Destinations")
        except Exception:
            wks_jb = sh_jb.sheet1

        all_values = wks_jb.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
        if not all_values or len(all_values) < 2:
            return jsonify({"success": False, "error": "JobBank spreadsheet has no job entries."}), 400

        headers = list(all_values[0])

        # Locate or add 'Potential Duplicate' column
        target_header = "potential duplicate"
        col_idx = -1
        for i, h in enumerate(headers):
            if str(h).strip().lower() == target_header:
                col_idx = i + 1
                break

        if col_idx == -1:
            headers.append("Potential Duplicate")
            wks_jb.update_row(1, headers)
            col_idx = len(headers)

        # Locate Address and City columns
        addr_col_idx = -1
        city_col_idx = -1
        for i, h in enumerate(headers):
            h_lower = str(h).strip().lower()
            if h_lower in ["address", "company_street", "street"] and addr_col_idx == -1:
                addr_col_idx = i
            if h_lower in ["city", "county", "company_city"] and city_col_idx == -1:
                city_col_idx = i

        generic_addresses = {
            '', 'none', 'n/a', 'na', 'null', 'unknown', 'multiple', 'verify address',
            'tbd', 'various', 'remote', 'work from home', 'not provided'
        }

        def normalize_street(addr):
            if not addr:
                return ''
            s = str(addr).lower().strip()
            if s in generic_addresses:
                return ''
            s = re.sub(r'#\s*', ' ste ', s)
            s = re.sub(r'[^\w\s]', ' ', s)
            replacements = {
                'street': 'st', 'road': 'rd', 'boulevard': 'blvd', 'avenue': 'ave',
                'drive': 'dr', 'court': 'ct', 'lane': 'ln', 'highway': 'hwy',
                'parkway': 'pkwy', 'circle': 'cir', 'trail': 'trl', 'place': 'pl',
                'terrace': 'ter', 'way': 'way',
                'north': 'n', 'south': 's', 'east': 'e', 'west': 'w',
                'suite': 'ste', 'unit': 'ste', 'apt': 'ste', 'apartment': 'ste'
            }
            tokens = [replacements.get(t, t) for t in s.split()]
            normalized = ' '.join(tokens)
            return normalized if len(normalized) > 3 else ''

        def normalize_city(city):
            if not city:
                return ''
            s = str(city).lower().strip()
            s = re.sub(r'[^\w\s]', ' ', s)
            return ' '.join(s.split())

        address_groups = defaultdict(list)
        row_keys = []

        for row in all_values[1:]:
            addr_val = row[addr_col_idx] if addr_col_idx != -1 and addr_col_idx < len(row) else ''
            city_val = row[city_col_idx] if city_col_idx != -1 and city_col_idx < len(row) else ''

            norm_street = normalize_street(addr_val)
            norm_city = normalize_city(city_val)

            if norm_street:
                key = (norm_street, norm_city)
                address_groups[key].append(row)
                row_keys.append(key)
            else:
                row_keys.append(None)

        update_payload = []
        duplicate_rows_count = 0

        for key in row_keys:
            if key is None:
                val = ''
            else:
                total_in_group = len(address_groups[key])
                if total_in_group > 1:
                    val = str(total_in_group)
                    duplicate_rows_count += 1
                else:
                    val = '0'
            update_payload.append([val])

        duplicate_clusters_count = sum(1 for grp in address_groups.values() if len(grp) > 1)

        def col_idx_to_letter(col):
            letter = ''
            while col > 0:
                col, remainder = divmod(col - 1, 26)
                letter = chr(65 + remainder) + letter
            return letter

        col_letter = col_idx_to_letter(col_idx)
        range_str = f"{col_letter}2"
        wks_jb.update_values(crange=range_str, values=update_payload)

        invalidate_cache('master_jobs_records')
        invalidate_cache('new_jobs_records')

        return jsonify({
            "success": True,
            "message": f"Successfully scanned {len(update_payload)} JobBank entries! Found {duplicate_rows_count} potential duplicates across {duplicate_clusters_count} address locations.",
            "total_jobs": len(update_payload),
            "duplicate_rows": duplicate_rows_count,
            "duplicate_locations": duplicate_clusters_count,
            "url": sh_jb.url
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error detecting duplicates in JobBank", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


# ---------------------------------------------------------------------------
# Usage Tracking (JobSeekerDashboard + EmploymentCenterDashboard button clicks)
# Events are buffered in memory and written in batches to the GoodJobNet_Usage
# spreadsheet to stay within Google Sheets API quotas.
# ---------------------------------------------------------------------------
USAGE_PAGE_JOB_SEEKER = 'job_seeker_dashboard'
USAGE_PAGE_EMPLOYMENT_CENTER = 'employment_center_dashboard'

USAGE_TRACKABLE = {
    USAGE_PAGE_JOB_SEEKER: {'job_location_map', 'nearby_jobs_search'},
    USAGE_PAGE_EMPLOYMENT_CENTER: {'review_hot_jobs', 'nearby_jobs_search', 'verify_assigned_seekers_jobs'},
}

USAGE_WORKSHEETS = {
    USAGE_PAGE_JOB_SEEKER: WORKSHEET_NAME_JOBSEEKER_USAGE,
    USAGE_PAGE_EMPLOYMENT_CENTER: WORKSHEET_NAME_EMPLOYMENT_CENTER_USAGE,
}

USAGE_HEADERS = {
    USAGE_PAGE_JOB_SEEKER: ["Timestamp", "Date", "Page", "Target", "Session ID", "Device Type"],
    USAGE_PAGE_EMPLOYMENT_CENTER: ["Timestamp", "Date", "Page", "Target", "Username", "Name"],
}

USAGE_FLUSH_BATCH_SIZE = 25
USAGE_FLUSH_INTERVAL_SECONDS = 60
USAGE_DEDUPE_SECONDS = 10
USAGE_IP_LIMIT_PER_HOUR = 60

_usage_lock = threading.Lock()
_usage_buffer = {USAGE_PAGE_JOB_SEEKER: [], USAGE_PAGE_EMPLOYMENT_CENTER: []}
_usage_last_flush = time.time()
_usage_flush_timer = None
_usage_recent_clicks = {}   # (dedupe_key, target) -> last timestamp
_usage_ip_counts = {}       # ip -> [window_start, count]


def _usage_client_ip():
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.remote_addr or 'unknown'


def _usage_rate_limited(ip):
    now = time.time()
    window_start, count = _usage_ip_counts.get(ip, [now, 0])
    if now - window_start > 3600:
        window_start, count = now, 0
    count += 1
    _usage_ip_counts[ip] = [window_start, count]
    if len(_usage_ip_counts) > 5000:
        # Prevent unbounded growth: drop expired windows
        for k in [k for k, v in _usage_ip_counts.items() if now - v[0] > 3600]:
            del _usage_ip_counts[k]
    return count > USAGE_IP_LIMIT_PER_HOUR


def _usage_is_duplicate(dedupe_key, target):
    now = time.time()
    key = (dedupe_key, target)
    last = _usage_recent_clicks.get(key)
    _usage_recent_clicks[key] = now
    if len(_usage_recent_clicks) > 5000:
        for k in [k for k, v in _usage_recent_clicks.items() if now - v > USAGE_DEDUPE_SECONDS]:
            del _usage_recent_clicks[k]
    return last is not None and (now - last) < USAGE_DEDUPE_SECONDS


def _usage_lookup_admin(username):
    """Return the Users sheet row for an approved admin matching username, else None."""
    uname = str(username).strip().lower()
    if not uname:
        return None
    for row in get_users_records():
        if str(row.get("Username", "")).strip().lower() == uname:
            approved_val = str(row.get("Approved", "TRUE")).strip().upper()
            role = str(row.get("Role", "")).strip().lower()
            if approved_val in ["TRUE", "YES", "1", "Y"] and role == 'admin':
                return row
            return None
    return None


def _usage_get_worksheet(page):
    gc = get_gsheets_client()
    sh = gc.open_by_key(SPREADSHEET_ID_USAGE_TRACKING)
    return sh.worksheet_by_title(USAGE_WORKSHEETS[page])


def flush_usage_buffer():
    """Write all buffered usage events to Google Sheets. Safe to call any time."""
    global _usage_last_flush
    with _usage_lock:
        pending = {page: rows for page, rows in _usage_buffer.items() if rows}
        for page in pending:
            _usage_buffer[page] = []
        _usage_last_flush = time.time()

    for page, rows in pending.items():
        try:
            wks = _usage_get_worksheet(page)
            first_row = [c for c in wks.get_row(1) if str(c).strip()]
            if not first_row:
                wks.update_row(1, USAGE_HEADERS[page])
            wks.append_table(values=rows, start='A1', dimension='ROWS', overwrite=False)
            invalidate_cache(f'usage_rows_{page}')
        except Exception as e:
            print(f"Failed to flush usage events for {page}: {e}")
            # Put events back so they are retried on the next flush
            with _usage_lock:
                _usage_buffer[page] = rows + _usage_buffer[page]


def _usage_schedule_flush():
    global _usage_flush_timer
    if _usage_flush_timer is None or not _usage_flush_timer.is_alive():
        _usage_flush_timer = threading.Timer(USAGE_FLUSH_INTERVAL_SECONDS, _usage_timer_flush)
        _usage_flush_timer.daemon = True
        _usage_flush_timer.start()


def _usage_timer_flush():
    global _usage_flush_timer
    _usage_flush_timer = None
    flush_usage_buffer()
    with _usage_lock:
        has_pending = any(_usage_buffer.values())
    if has_pending:
        _usage_schedule_flush()


atexit.register(flush_usage_buffer)


@app.route('/api/track-click', methods=['POST'])
def track_click():
    try:
        data = request.get_json(silent=True, force=True) or {}
        page = str(data.get('page', '')).strip()
        target = str(data.get('target', '')).strip()

        if page not in USAGE_TRACKABLE or target not in USAGE_TRACKABLE[page]:
            return jsonify({"success": False, "error": "Invalid tracking event"}), 400

        if _usage_rate_limited(_usage_client_ip()):
            return ('', 204)

        now = datetime.datetime.now()
        timestamp = now.strftime("%Y-%m-%dT%H:%M:%S")
        date_str = now.strftime("%Y-%m-%d")

        if page == USAGE_PAGE_EMPLOYMENT_CENTER:
            submitted_username = str(data.get('username') or '').strip()
            username, name = '', ''
            if submitted_username:
                admin_row = _usage_lookup_admin(submitted_username)
                if admin_row is None:
                    return jsonify({"success": False, "error": "Unknown user"}), 403
                username = str(admin_row.get("Username", "")).strip()
                name = str(admin_row.get("Name", "")).strip()
            # Users logged in before 'username' was added to the login response send no
            # username; their clicks are still counted with a blank username.
            dedupe_key = username or str(data.get('session_id') or _usage_client_ip())
            row = [timestamp, date_str, page, target, username, name]
        else:
            session_id = str(data.get('session_id') or '')[:64]
            ua = (request.headers.get('User-Agent') or '')
            device = 'mobile' if re.search(r'Mobi|Android|iPhone|iPad', ua) else 'desktop'
            dedupe_key = session_id or _usage_client_ip()
            row = [timestamp, date_str, page, target, session_id, device]

        if _usage_is_duplicate(dedupe_key, target):
            return ('', 204)

        with _usage_lock:
            _usage_buffer[page].append(row)
            should_flush = (
                sum(len(v) for v in _usage_buffer.values()) >= USAGE_FLUSH_BATCH_SIZE
                or (time.time() - _usage_last_flush) >= USAGE_FLUSH_INTERVAL_SECONDS
            )

        if should_flush:
            threading.Thread(target=flush_usage_buffer, daemon=True).start()
        else:
            _usage_schedule_flush()

        return ('', 204)
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Server Error", "details": str(e)}), 500


def _usage_get_rows(page):
    """Return logged rows (sheet + unflushed buffer) as lists in USAGE_HEADERS order."""
    def fetch_rows():
        wks = _usage_get_worksheet(page)
        values = wks.get_all_values(include_tailing_empty_rows=False, include_tailing_empty=False)
        if not values:
            return []
        header = [str(h).strip().lower() for h in values[0]]
        expected = [h.lower() for h in USAGE_HEADERS[page]]
        if 'target' in header:
            idx = [header.index(h) if h in header else None for h in expected]
            body = values[1:]
        else:
            idx = list(range(len(expected)))
            body = values
        rows = []
        for r in body:
            rows.append([(r[i] if i is not None and i < len(r) else '') for i in idx])
        return rows

    rows = list(get_cached_data(f'usage_rows_{page}', fetch_rows))
    with _usage_lock:
        rows.extend(list(_usage_buffer[page]))
    return rows


def _usage_summarize(rows, targets, now):
    totals = {t: 0 for t in targets}
    last_7 = {t: 0 for t in targets}
    last_30 = {t: 0 for t in targets}
    daily = {}
    cutoff_30 = (now - datetime.timedelta(days=29)).date()
    cutoff_7 = (now - datetime.timedelta(days=6)).date()
    for r in rows:
        date_val, target = r[1], r[3]
        if target not in totals:
            continue
        totals[target] += 1
        d = parse_date_string(date_val)
        if not d:
            continue
        d = d.date()
        if d >= cutoff_30:
            last_30[target] += 1
            day = daily.setdefault(d.isoformat(), {t: 0 for t in targets})
            day[target] += 1
        if d >= cutoff_7:
            last_7[target] += 1
    daily_list = [dict(date=k, **v) for k, v in sorted(daily.items())]
    return totals, last_7, last_30, daily_list


@app.route('/api/usage-stats', methods=['GET'])
def usage_stats():
    try:
        now = datetime.datetime.now()
        cutoff_30 = (now - datetime.timedelta(days=29)).date()
        cutoff_7 = (now - datetime.timedelta(days=6)).date()

        # Job seeker dashboard (anonymous)
        js_targets = sorted(USAGE_TRACKABLE[USAGE_PAGE_JOB_SEEKER])
        js_rows = _usage_get_rows(USAGE_PAGE_JOB_SEEKER)
        js_totals, js_7, js_30, js_daily = _usage_summarize(js_rows, js_targets, now)
        unique_sessions_30 = {t: set() for t in js_targets}
        for r in js_rows:
            d = parse_date_string(r[1])
            if r[3] in unique_sessions_30 and r[4] and d and d.date() >= cutoff_30:
                unique_sessions_30[r[3]].add(r[4])

        # Employment center dashboard (staff, by username)
        ec_targets = sorted(USAGE_TRACKABLE[USAGE_PAGE_EMPLOYMENT_CENTER])
        ec_rows = _usage_get_rows(USAGE_PAGE_EMPLOYMENT_CENTER)
        ec_totals, ec_7, ec_30, ec_daily = _usage_summarize(ec_rows, ec_targets, now)
        by_user = {}
        for r in ec_rows:
            target = r[3]
            if target not in ec_totals:
                continue
            username = r[4] or ''
            entry = by_user.setdefault(username, {
                "username": username,
                "name": r[5] or ('(unknown - not re-logged in)' if not username else ''),
                "totals": {t: 0 for t in ec_targets},
                "last_7": {t: 0 for t in ec_targets},
                "last_30": {t: 0 for t in ec_targets},
                "last_click": ""
            })
            if r[5] and not entry["name"]:
                entry["name"] = r[5]
            entry["totals"][target] += 1
            d = parse_date_string(r[1])
            if d and d.date() >= cutoff_30:
                entry["last_30"][target] += 1
            if d and d.date() >= cutoff_7:
                entry["last_7"][target] += 1
            if str(r[0]) > entry["last_click"]:
                entry["last_click"] = str(r[0])

        return jsonify({
            "success": True,
            "job_seeker": {
                "targets": js_targets,
                "totals": js_totals,
                "last_7": js_7,
                "last_30": js_30,
                "unique_sessions_30": {t: len(s) for t, s in unique_sessions_30.items()},
                "daily": js_daily
            },
            "employment_center": {
                "targets": ec_targets,
                "totals": ec_totals,
                "last_7": ec_7,
                "last_30": ec_30,
                "by_user": sorted(by_user.values(), key=lambda u: u["last_click"], reverse=True),
                "daily": ec_daily
            },
            "sheet_url": f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID_USAGE_TRACKING}"
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error loading usage stats", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


# ---------------------------------------------------------------------------
# Coach Email Job Extraction -> email_job_extraction (staging spreadsheet)
# ---------------------------------------------------------------------------
def _extract_docx_text_preserve_breaks(docx_bytes):
    """Extract text from a .docx file, preserving paragraph and soft line breaks."""
    import zipfile
    import xml.etree.ElementTree as ET
    w_ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        xml_bytes = zf.read('word/document.xml')
    root = ET.fromstring(xml_bytes)
    lines = []
    for p in root.iter(w_ns + 'p'):
        parts = []
        for elem in p.iter():
            if elem.tag == w_ns + 't' and elem.text:
                parts.append(elem.text)
            elif elem.tag == w_ns + 'br':
                parts.append('\n')
            elif elem.tag == w_ns + 'tab':
                parts.append(' ')
        para_text = ''.join(parts)
        for sub in para_text.splitlines():
            cleaned = sub.strip()
            if cleaned:
                lines.append(cleaned)
    return '\n'.join(lines)


def _chunk_email_text(full_text, max_chars=7500):
    """Split concatenated coach emails into chunks at greeting/line boundaries."""
    lines = full_text.splitlines()
    chunks = []
    current = []
    current_len = 0
    greeting_re = re.compile(r'^(hi\b|hello\b|dear\b)', re.IGNORECASE)

    for line in lines:
        if current and current_len + len(line) + 1 > max_chars:
            chunks.append('\n'.join(current))
            current = []
            current_len = 0
        elif current and current_len > max_chars * 0.65 and greeting_re.match(line):
            chunks.append('\n'.join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line) + 1

    if current:
        chunks.append('\n'.join(current))
    return chunks


def _call_deepinfra_extract_jobs(text_chunk):
    """Use DeepInfra OpenAI-compatible chat completions to extract structured job postings."""
    if not DEEPINFRA_API_KEY:
        raise RuntimeError("DEEPINFRA_API_KEY environment variable is not set.")
    system_prompt = (
        "You extract job postings from employment coach emails into strict JSON. "
        "Return ONLY a JSON object with a single key \"jobs\" whose value is an array of objects. "
        "Each object must have these keys: "
        "company_name (string), job_title (string), address (string, street address only if explicitly stated, else \"\"), "
        "city (string), state (string, 2-letter abbreviation like FL if known), zip (string, 5-digit zip if known), "
        "is_remote (boolean, true if job is remote / work-from-home), "
        "career_page (string, apply or careers URL if present), "
        "contact_email (string, if email-to-apply is present), "
        "pay (string), schedule (string), deadline (string), "
        "entered_by (string, coach name from email signature if visible, else \"\"), "
        "notes (string, ONLY objective employer/job details such as job requirements, certifications, shifts, requisition/job #, or application instructions; STRICTLY EXCLUDE any candidate-specific comments such as \"Why you're a good fit\", references to \"you\"/\"your experience\"/\"your degree\", or personal coach recommendations). "
        "Do not invent street addresses or zip codes not in the text."
    )
    payload = {
        "model": DEEPINFRA_MODEL,
        "temperature": 0.0,
        "max_tokens": 3500,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"Extract all job postings from this email text:\n\n{text_chunk}"}
        ]
    }
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(
                "https://api.deepinfra.com/v1/openai/chat/completions",
                data=json.dumps(payload).encode('utf-8'),
                headers={
                    "Authorization": f"Bearer {DEEPINFRA_API_KEY}",
                    "Content-Type": "application/json",
                    "User-Agent": "GoodJobNet/1.0"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                body = json.loads(resp.read().decode('utf-8'))
            content = body["choices"][0]["message"]["content"].strip()
            if "```" in content:
                m_fence = re.search(r'```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```', content, flags=re.DOTALL)
                if m_fence:
                    content = m_fence.group(1)
            else:
                m_obj = re.search(r'(\{.*\}|\[.*\])', content, flags=re.DOTALL)
                if m_obj:
                    content = m_obj.group(1)
            parsed = json.loads(content)
            return parsed.get("jobs", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
        except Exception as exc:
            last_err = exc
    raise last_err


_CANDIDATE_FIT_SENTENCE_RE = re.compile(
    r"(why you['’]?re a (?:good|possible) fit|your [^.!?]*\b(?:experience|degree|background|skills)\b|"
    r"\b(?:strong|realistic|good|possible) (?:fit|match)\b|aligns well with|could transfer|"
    r"i would (?:encourage|recommend)|you might try|please let me know)",
    re.IGNORECASE
)


def _sanitize_job_notes(notes_str):
    """Strip candidate-specific fit/recommendation sentences so only objective job notes remain."""
    raw = str(notes_str or "").strip()
    if not raw:
        return ""
    kept = []
    for sent in re.split(r'(?<=[.!?])\s+|\s*;\s*', raw):
        sent_clean = sent.strip()
        if not sent_clean:
            continue
        if _CANDIDATE_FIT_SENTENCE_RE.search(sent_clean):
            continue
        kept.append(sent_clean)
    return " ".join(kept).strip()


def _extract_zip_from_text_or_url(zip_val, career_url, raw_addr):
    for candidate in [zip_val, raw_addr]:
        m = re.search(r'\b(\d{5})\b', str(candidate or ''))
        if m:
            return m.group(1)
    m_url = re.search(r'(?:FL|fl)[-_](\d{5})', str(career_url or ''))
    if m_url:
        return m_url.group(1)
    return ""


_city_zip_lookup_cache = {}


def _lookup_zip_for_city(city, state="FL"):
    """Resolve a representative 5-digit ZIP for a city via FL_CITY_ZIPS, falling back to Nominatim."""
    clean_city = str(city or "").strip()
    if not clean_city:
        return ""
    z = resolve_zip("", clean_city)
    if z:
        return z
    cache_key = (clean_city.lower(), str(state or "FL").strip().lower())
    if cache_key in _city_zip_lookup_cache:
        return _city_zip_lookup_cache[cache_key]
    try:
        params = urllib.parse.urlencode({
            "city": clean_city,
            "state": state or "FL",
            "country": "US",
            "format": "json",
            "addressdetails": 1,
            "limit": 1,
        })
        req = urllib.request.Request(
            f"https://nominatim.openstreetmap.org/search?{params}",
            headers={"User-Agent": "GoodJobNet/1.0", "Accept": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            results = json.loads(resp.read().decode("utf-8"))
        if results and isinstance(results, list):
            postcode = str((results[0].get("address") or {}).get("postcode") or "")
            m = re.search(r'\b(\d{5})\b', postcode)
            if m:
                _city_zip_lookup_cache[cache_key] = m.group(1)
                return m.group(1)
    except Exception as e:
        print(f"City ZIP lookup failed for '{clean_city}, {state}': {e}")
    _city_zip_lookup_cache[cache_key] = ""
    return ""


@app.route('/api/extract-email-jobs', methods=['POST'])
def extract_email_jobs():
    try:
        gc = get_gsheets_client()

        # 1. Download Combined_Job_emails.docx from Google Drive
        meta = gc.drive.service.files().get(
            fileId=DRIVE_DOC_ID_COMBINED_EMAILS,
            fields='id, name, mimeType'
        ).execute()
        mime = meta.get('mimeType', '')
        if mime == 'application/vnd.google-apps.document':
            raw_bytes = gc.drive.service.files().export(
                fileId=DRIVE_DOC_ID_COMBINED_EMAILS,
                mimeType='text/plain'
            ).execute()
            doc_text = raw_bytes.decode('utf-8', errors='replace')
        else:
            raw_bytes = gc.drive.service.files().get_media(fileId=DRIVE_DOC_ID_COMBINED_EMAILS).execute()
            if meta.get('name', '').lower().endswith('.docx') or 'wordprocessingml' in mime:
                doc_text = _extract_docx_text_preserve_breaks(raw_bytes)
            else:
                doc_text = raw_bytes.decode('utf-8', errors='replace')

        # 3. Chunk text and extract structured postings in parallel via DeepInfra LLM
        import concurrent.futures
        chunks = _chunk_email_text(doc_text, max_chars=4500)
        raw_jobs = []
        chunk_errors = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = {executor.submit(_call_deepinfra_extract_jobs, chunk): idx for idx, chunk in enumerate(chunks)}
            for fut in concurrent.futures.as_completed(futures):
                idx = futures[fut]
                try:
                    raw_jobs.extend(fut.result())
                except Exception as llm_err:
                    print(f"LLM extraction error on chunk {idx + 1}: {llm_err}")
                    chunk_errors.append(f"Chunk {idx + 1}: {llm_err}")

        if not raw_jobs and chunk_errors:
            return jsonify({
                "success": False,
                "error": "Failed to extract jobs from email document via DeepInfra.",
                "details": "; ".join(chunk_errors[:3])
            }), 500

        # 4. Normalize, resolve City/ZIP, handle Remote via Special Considerations, and merge duplicates
        today_str = datetime.date.today().strftime('%m/%d/%Y')
        merged = {}
        for item in raw_jobs:
            if not isinstance(item, dict):
                continue
            company = str(item.get("company_name") or "").strip()
            title = str(item.get("job_title") or "").strip()
            if not company or not title:
                continue

            address = str(item.get("address") or "").strip()
            city = str(item.get("city") or "").strip()
            state = str(item.get("state") or "").strip() or ("FL" if city else "")
            career_page = str(item.get("career_page") or "").strip()
            contact_email = str(item.get("contact_email") or "").strip()
            is_remote = bool(item.get("is_remote"))

            zip_code = _extract_zip_from_text_or_url(item.get("zip"), career_page, address)
            norm_comp = re.sub(r'[^a-z0-9]', '', company.lower())

            used_city_fallback = False
            if not zip_code and city:
                zip_code = _lookup_zip_for_city(city, state or "FL")
                if zip_code:
                    used_city_fallback = True

            special_considerations = []
            notes_parts = []
            if is_remote:
                special_considerations.append("Remote")
                if not city and not zip_code:
                    city = "Orlando"
                    state = "FL"
                    zip_code = "32801"
                    notes_parts.append("[Remote - default Orlando ZIP]")
                elif not zip_code and city:
                    zip_code = _lookup_zip_for_city(city, state or "FL") or "32801"
                    used_city_fallback = True

            if used_city_fallback:
                notes_parts.append("city zipcode added, it may not be accurate")
            if item.get("pay"):
                notes_parts.append(f"Pay: {str(item.get('pay')).strip()}")
            if item.get("schedule"):
                notes_parts.append(f"Schedule: {str(item.get('schedule')).strip()}")
            if item.get("deadline"):
                notes_parts.append(f"Deadline: {str(item.get('deadline')).strip()}")
            if item.get("notes"):
                clean_note = _sanitize_job_notes(item.get("notes"))
                if clean_note:
                    notes_parts.append(clean_note)

            requires_action = ""
            if not city or not zip_code:
                requires_action = "Needs City/ZIP"

            dedupe_key = (norm_comp, city.lower(), zip_code)
            if dedupe_key not in merged:
                merged[dedupe_key] = {
                    "Name": company,
                    "Address": address,
                    "City": city,
                    "State": state,
                    "Zip": zip_code,
                    "Hiring Contact email": contact_email,
                    "Currently Hiring": "TRUE",
                    "Available Jobs": [title],
                    "Career Page": career_page,
                    "Special Considerations": special_considerations,
                    "General Notes": notes_parts,
                    "Date last verified": today_str,
                    "Entered by - Name": str(item.get("entered_by") or "Email Import").strip(),
                    "Requries Action": requires_action,
                }
            else:
                entry = merged[dedupe_key]
                if title not in entry["Available Jobs"]:
                    entry["Available Jobs"].append(title)
                if not entry["Address"] and address:
                    entry["Address"] = address
                if not entry["Career Page"] and career_page:
                    entry["Career Page"] = career_page
                if not entry["Hiring Contact email"] and contact_email:
                    entry["Hiring Contact email"] = contact_email
                for sc in special_considerations:
                    if sc not in entry["Special Considerations"]:
                        entry["Special Considerations"].append(sc)
                for np in notes_parts:
                    if np not in entry["General Notes"]:
                        entry["General Notes"].append(np)

        # 5. Write staged rows to email_job_extraction (Sheet1), preserving existing headers
        sh_stage = gc.open_by_key(SPREADSHEET_ID_EMAIL_JOB_EXTRACTION)
        wks_stage = sh_stage.sheet1
        headers = wks_stage.get_row(1, include_tailing_empty=False)
        if not headers:
            headers = [
                'Company ID', 'Name', 'Address', 'City', 'State', 'Zip',
                'Hiring Contact', 'Hiring Contact Phone', 'Hiring Contact email',
                'Currently Hiring', 'Available Jobs', 'Company Type / Industry',
                'Career Page', 'Special Considerations', 'General Notes',
                'Number of Job Seekers looking for this type of employment',
                'Date last verified', 'Validated/Entered By (Name)', 'Requries Action',
                'Full Address (do not enter this manually)', 'Entered by - Name',
                'Ward', 'Stake', 'Phone', 'email', 'Potential Duplicate'
            ]
            wks_stage.update_row(1, headers)

        staged_records = []
        matrix = []
        remote_count = 0
        needs_review_count = 0

        for entry in merged.values():
            sc_str = ", ".join(entry["Special Considerations"])
            if "Remote" in entry["Special Considerations"]:
                remote_count += 1
            if entry["Requries Action"]:
                needs_review_count += 1

            row_dict = {
                "Name": entry["Name"],
                "Address": entry["Address"],
                "City": entry["City"],
                "State": entry["State"],
                "Zip": entry["Zip"],
                "Hiring Contact email": entry["Hiring Contact email"],
                "Currently Hiring": entry["Currently Hiring"],
                "Available Jobs": ", ".join(entry["Available Jobs"]),
                "Career Page": entry["Career Page"],
                "Special Considerations": sc_str,
                "General Notes": " | ".join(entry["General Notes"]),
                "Date last verified": entry["Date last verified"],
                "Entered by - Name": entry["Entered by - Name"],
                "Requries Action": entry["Requries Action"],
            }
            staged_records.append(row_dict)
            matrix.append([str(row_dict.get(h, "")) for h in headers])

        # Clear existing data rows below header row 1 and write new staged rows
        if wks_stage.rows > 1:
            wks_stage.clear(start='A2')
        if matrix:
            wks_stage.update_values(crange='A2', values=matrix)

        sheet_url = f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID_EMAIL_JOB_EXTRACTION}/edit#gid=0"
        return jsonify({
            "success": True,
            "message": f"Extracted {len(staged_records)} job entries ({remote_count} Remote, {needs_review_count} needing City/ZIP review) into email_job_extraction.",
            "count": len(staged_records),
            "remote_count": remote_count,
            "needs_review_count": needs_review_count,
            "url": sheet_url,
            "rows": staged_records
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error extracting jobs from email document", "details": str(e)}), 500
    finally:
        garbage_collector.collect()


@app.route('/api/email-job-extraction-staging', methods=['GET'])
def get_email_job_extraction_staging():
    try:
        gc = get_gsheets_client()
        sh = gc.open_by_key(SPREADSHEET_ID_EMAIL_JOB_EXTRACTION)
        records = sh.sheet1.get_all_records()
        return jsonify({
            "success": True,
            "count": len(records),
            "url": f"https://docs.google.com/spreadsheets/d/{SPREADSHEET_ID_EMAIL_JOB_EXTRACTION}/edit#gid=0",
            "rows": records
        })
    except Exception as e:
        print(traceback.format_exc())
        return jsonify({"success": False, "error": "Error reading staging sheet", "details": str(e)}), 500


if __name__ == "__main__":
    app.run(debug=True, port=5000, host="0.0.0.0")


