# LinkedIn Marketing Automation — Orchestration Design Spec v3

## Document Purpose
Pass this spec to **Claude Code** to build the full Python orchestration layer.

**Changes from v2:** Apollo is now prospecting-only (no email cadences). Klenty handles all cold email. PhantomBuster email finder is primary enrichment source. Personal emails collected for retargeting only. LinkedIn Sales Navigator integrated for better targeting.

---

## 1. System Overview

### 1.1 Business Goal
Automate a LinkedIn-based marketing funnel:
1. Post LinkedIn polls **manually** (2x/month) — Getlate doesn't support polls
2. Trigger campaigns among 1st connections to participate in the poll
3. Send connection requests to prospects asking them to participate
4. Extract poll voters → send them blog links as follow-up
5. Post regular LinkedIn content 2x/week (text + image + auto-first-comment with website link) via Getlate API
6. Website has retargeting pixels (LinkedIn Insight Tag, Meta Pixel) — no automation needed
7. Run parallel cold email campaigns via **Klenty**
8. Collect personal emails for **retargeting audience uploads only** (never cold email)

### 1.2 Tool Stack

| Tool | Role | Cost/Limits |
|------|------|-------------|
| **PhantomBuster Starter** | LinkedIn automation + email discovery (500 email credits/mo) | $69/mo. 5 slots, 20h exec, 500 email credits, 1K URL finder credits |
| **LinkedIn Sales Navigator Core** | Enhanced search filters, larger network access, Sales Nav search URLs for PhantomBuster | ~$99/mo |
| **Apollo.io (free)** | People search/prospecting database ONLY | $0. Search API is free & unlimited. 100 enrichment credits (emergency reserve) |
| **Klenty (Startup)** | Cold email cadences, deliverability, follow-up automation | $50/mo. Email sequences, A/B testing, analytics, API + webhooks |
| **Getlate.dev (free)** | LinkedIn regular posts + auto-first-comment (NO polls) | $0. 20 posts/month |
| **Hunter.io (free)** | Backup email finder (waterfall step 2) | $0. 25 lookups/month |
| **Azure Functions** | Orchestration (timer + HTTP triggers) | ~$0 (consumption plan) |
| **Azure Blob Storage** | Contact database (CSV files) | ~$0 (5 GB free) |
| **Flask** | Minimal web dashboard | — |
| **Total** | | **~$218/mo** |

### 1.3 Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                         AZURE FUNCTIONS                              │
│                                                                      │
│  Timer Triggers               HTTP Triggers (Flask UI)               │
│  ─────────────                ────────────────────────               │
│  • poll_promote (on demand)   • GET  /              (dashboard)      │
│  • poll_connect (on demand)   • GET  /polls          (list polls)    │
│  • poll_extract (daily)       • POST /polls          (create poll)   │
│  • poll_followup (daily)      • POST /polls/{id}/action              │
│  • regular_post (Tue+Thu 9AM) • GET  /contacts       (browse)       │
│  • cold_email   (Mon 10AM)    • POST /contacts/upload (CSV import)  │
│  • enrich       (daily)       • GET  /campaigns      (log viewer)   │
│  • retarget_sync (weekly)     • GET  /status         (health)       │
│  └───────────┬────────────────┘                                      │
│              │                                                       │
│  ┌───────────▼────────────────────────────────────────────────┐     │
│  │               SHARED PYTHON LAYER                           │     │
│  │  • clients/ (PhantomBuster, Apollo, Klenty, Getlate, Hunter)│     │
│  │  • workflows/                                                │     │
│  │  • storage/ (Azure Blob CSV)                                 │     │
│  │  • enrichment/ (waterfall engine)                            │     │
│  └───────────┬────────────────────────────────────────────────┘     │
└──────────────┼───────────────────────────────────────────────────────┘
               │
    ┌──────────┼───────┬──────────┬──────────┬───────────┐
    │          │       │          │          │           │
┌───▼───┐ ┌───▼────┐ ┌▼────┐ ┌───▼───┐ ┌───▼───┐ ┌────▼─────┐
│Getlate│ │Phantom │ │Apollo│ │Klenty │ │Hunter │ │Azure Blob│
│  API  │ │Buster  │ │ API  │ │  API  │ │  API  │ │ Storage  │
│       │ │  API   │ │      │ │       │ │       │ │          │
│• Post │ │• Voters│ │• FREE│ │• Cold │ │• Email│ │• CSV DB  │
│• First│ │• Msgs  │ │  ppl │ │  email│ │  find │ │• contacts│
│  cmnt │ │• Connect│ │  srch│ │  cads │ │  (bkp)│ │• polls   │
│       │ │• Email │ │      │ │• Wbhks│ │       │ │• logs    │
│       │ │  finder│ │      │ │       │ │       │ │          │
└───────┘ └────────┘ └──────┘ └───────┘ └───────┘ └──────────┘
```

### 1.4 Key Design Decisions

1. **Polls are manual** — user posts on LinkedIn, pastes URL into Flask dashboard
2. **Apollo = prospecting search only** — free People Search API, no cadences, no enrichment (save 100 credits as emergency reserve)
3. **PhantomBuster = LinkedIn automation + primary email enrichment** — 500 email credits/mo for corporate email discovery
4. **Klenty = cold email execution** — purpose-built cadences, deliverability, A/B testing, webhooks
5. **Personal email = retargeting only** — extracted from LinkedIn profiles of 1st connections, uploaded to ad platforms as Custom Audiences, NEVER used for cold email
6. **Sales Navigator** — provides better search filters and higher daily limits in PhantomBuster (150 profiles/day vs 80 on basic LinkedIn)

---

## 2. Data Model — Azure Blob CSV Files

### 2.1 Storage Structure

```
azure-blob-container: marketing-automation/
├── contacts.csv                    # Master contacts database
├── polls.csv                       # Poll definitions and status
├── poll_voters/
│   ├── poll_001_voters.csv
│   └── ...
├── campaign_log/
│   ├── 2026-02-25.csv
│   └── ...
├── phantom_runs.csv
├── content_queue/
│   ├── post_001.json
│   └── ...
├── retargeting/                    # Personal emails for ad audiences
│   ├── meta_audience_latest.csv    # Formatted for Meta Custom Audience
│   ├── linkedin_audience_latest.csv# Formatted for LinkedIn Matched Audience
│   └── google_audience_latest.csv  # Formatted for Google Customer Match
└── config.json
```

### 2.2 CSV Schemas

**contacts.csv** (UPDATED — new email fields)
```csv
id,linkedin_url,linkedin_name,first_name,last_name,corporate_email,personal_email,company,company_domain,job_title,industry,apollo_id,klenty_prospect_id,is_1st_connection,connection_request_sent,connection_request_date,has_voted_poll,last_poll_voted,blog_link_sent,blog_link_sent_date,in_email_cadence,klenty_cadence_name,email_enrichment_source,email_enrichment_date,engagement_score,source,created_at,updated_at
```

Field notes:
- `corporate_email`: Work email found via PhantomBuster/Hunter. Used for cold email via Klenty.
- `personal_email`: Email from LinkedIn profile (visible to 1st connections). **RETARGETING ONLY — never cold emailed.**
- `company_domain`: Extracted from company LinkedIn page or Apollo. Used for Hunter.io lookup.
- `klenty_prospect_id`: Klenty's internal prospect ID after import.
- `klenty_cadence_name`: Which Klenty cadence this contact is in.
- `email_enrichment_source`: "phantombuster" | "hunter" | "apollo" | "linkedin_profile"
- `source`: "apollo" | "linkedin_poll" | "sales_navigator" | "manual" | "phantombuster"

**polls.csv** — same as v2
```csv
id,poll_url,poll_topic,poll_options,blog_url,posted_date,voter_extraction_date,voter_followup_date,status,created_at
```

**poll_voters/{poll_id}_voters.csv** — same as v2
```csv
contact_id,linkedin_url,linkedin_name,vote_option,followup_sent,followup_date
```

**campaign_log/{date}.csv** (UPDATED — new campaign types)
```csv
timestamp,campaign_type,poll_id,action,contact_id,status,details
```
- `campaign_type`: adds "klenty_import" | "email_enrichment" | "retarget_sync"
- `action`: adds "enriched_corporate" | "enriched_personal" | "klenty_prospect_created" | "klenty_cadence_started" | "audience_exported"

**retargeting/{platform}_audience_latest.csv**
```csv
# Meta Custom Audience format:
email,fn,ln,ct,st,country
jane@personal.com,Jane,Doe,Bogota,Bogota DC,CO

# LinkedIn Matched Audience format:
email
jane@personal.com

# Google Customer Match format:
Email,First Name,Last Name,Country
jane@personal.com,Jane,Doe,CO
```

### 2.3 Azure Blob Storage Client — same as v2

```python
class BlobCSVStore:
    """Same as v2 — read/write/append CSV, read/write JSON, upsert, filter.
    Added method:
    - export_retargeting_audience(platform: str) -> str (blob_path)
        # Reads contacts.csv, filters personal_email IS NOT empty,
        # formats per platform spec, writes to retargeting/ folder
    """
```

---

## 3. API Integration Layer

### 3.1 PhantomBuster Client — EXPANDED

**Base URL:** `https://api.phantombuster.com/api/v2`
**Auth:** Header `X-Phantombuster-Key-1: <api_key>`

**Starter plan resources:** 5 slots, 20h exec/mo, 500 email credits/mo, 1K URL finder credits/mo

**Required Phantoms (pre-configure in UI):**

| Phantom | Purpose | Input | Output | Slots | Notes |
|---------|---------|-------|--------|-------|-------|
| Sales Navigator Search Export | Export leads from Sales Nav search URL | Sales Nav search URL | CSV: name, title, company, linkedin_url | 1 | Up to 2,500/day |
| LinkedIn Profile Scraper | Scrape profiles + email discovery | CSV of linkedin_urls | CSV: full profile + corporate email | 1 | 1,500/day, email costs 1 credit each |
| LinkedIn Poll Voters | Extract poll voters | Poll URL | CSV: name, linkedin_url, vote_option | 1 | |
| LinkedIn Message Sender | Send messages to 1st connections | CSV: profileUrl, message | CSV: send status | 1 | |
| LinkedIn Auto Connect | Send connection requests | CSV: profileUrl, message | CSV: request status | 1 | Max 300 chars in note |
| LinkedIn Connections to Emails | Extract personal emails from 1st connections | Connections archive CSV | CSV: profile + personal email | 1 | 40/day basic, 75/day Sales Nav |
| Professional Email Finder | Find corporate email from name + company | CSV: firstName, lastName, company | CSV: with verified email | 1 | Uses email credits |

**Email Discovery in PhantomBuster:**
phantombuster-email-discovery
PhantomBuster email discovery is built into several phantoms (Profile Scraper, Auto Connect, etc.) as an optional step. You choose a provider:
- **PhantomBuster** (built-in, uses your 500 monthly credits)
- **Hunter.io** (enter your API key — uses Hunter credits first)
- **Dropcontact** (enter your API key)
- **Snov.io** (enter your API key)

For our waterfall, configure PhantomBuster phantoms to use Hunter.io as the provider (uses free Hunter credits first, then falls back to PhantomBuster credits).

```python
class PhantomBusterClient:
    """
    Same base methods as v2 (launch, wait, download, slot management).
    
    Additional methods for enrichment:
    
    - launch_profile_scraper(linkedin_urls: list[str], 
                              enable_email_discovery: bool = True) -> str
        # Launches LinkedIn Profile Scraper phantom with email discovery
        # Input: list of LinkedIn profile URLs
        # Output: full profiles with corporate_email column
        # Uses 1 email credit per profile when email discovery enabled
    
    - launch_sales_nav_export(search_url: str, 
                               max_results: int = 100) -> str
        # Launches Sales Navigator Search Export
        # Input: Sales Navigator search URL with filters applied
        # Output: leads with name, title, company, linkedin_url
    
    - launch_connections_to_emails(max_per_day: int = 40) -> str
        # Extracts personal emails from your 1st connections
        # Input: LinkedIn connections archive CSV
        # Output: linkedin_url, personal_email, profile data
        # 40/day on basic, 75/day on Sales Nav
    
    - launch_email_finder(contacts: list[dict]) -> str
        # Launches Professional Email Finder phantom
        # Input: CSV with firstName, lastName, companyDomain
        # Output: verified corporate email
        # Uses 1 email credit per lookup
    
    - get_remaining_email_credits() -> int
        # Check how many of the 500/mo email credits remain
    """
```

### 3.2 Apollo.io Client — SIMPLIFIED

**Now used ONLY for prospecting search. No enrichment, no sequences.**

```python
class ApolloClient:
    """
    ONLY method that matters:
    
    - search_people(filters: dict, page: int = 1, per_page: int = 25) -> list[dict]
        # Search Apollo's 275M+ DB. FREE, no credits consumed.
        # 
        # Filters for Colombia CPG use case:
        # {
        #   "person_titles": [
        #     "ecommerce manager", "digital marketing manager",
        #     "head of ecommerce", "head of digital marketing",
        #     "digital marketing director", "ecommerce director",
        #     "VP digital marketing", "CMO",
        #     "gerente de marketing digital",  # Spanish titles
        #     "director de ecommerce"
        #   ],
        #   "person_locations": ["Colombia"],
        #   "q_keywords": "consumer goods OR CPG OR FMCG OR consumo masivo",
        #   "organization_num_employees_ranges": ["51,200", "201,500", "501,1000"]
        # }
        #
        # Returns: first_name, last_name (obfuscated on free), title,
        #          company name, has_email (bool), has_phone (bool)
        # Does NOT return: email, phone, linkedin_url
        #
        # Pagination: up to 500 pages x 100 per page = 50K results
    
    - enrich_person(linkedin_url: str) -> dict
        # EMERGENCY ONLY — costs 1 of your 100 lifetime credits
        # Use only when PhantomBuster + Hunter both fail and contact
        # is extremely high value (e.g., replied to poll, engaged)
    """
```

### 3.3 Klenty Client — NEW

**Base URL:** `https://api.klenty.com/apis/v1`
**Auth:** Header `Key: <api_key>`
**Username in URL path:** All endpoints include `/user/{your_email}/`

```python
class KlentyClient:
    """
    Wrapper for Klenty REST API.
    
    CRUD Prospects:
    - create_prospect(data: dict) -> dict
        # POST /user/{username}/prospects
        # data: {Email, FirstName, LastName, Company, CompanyDomain,
        #        Title, Location, CustomFields: {source, engagement_score, poll_topic}}
        # Returns: prospect object with Klenty ID
    
    - update_prospect(email: str, data: dict) -> dict
        # POST /user/{username}/prospects (same endpoint, upserts by email)
    
    - get_prospect(email: str) -> dict
        # GET /user/{username}/prospects?email={email}
    
    - get_prospect_status(email: str) -> dict
        # GET /user/{username}/prospect-status?id={email}
        # Returns: {cadenceStatus, prospectStatus}
    
    Cadence Management:
    - start_cadence(email: str, cadence_name: str) -> dict
        # POST /user/{username}/startCadence
        # body: {Email: email, cadenceName: cadence_name}
    
    - stop_cadence(email: str, cadence_name: str = None) -> dict
        # POST /user/{username}/stopCadence
        # If cadence_name is None, removes from ALL cadences
    
    - get_cadences() -> list[dict]
        # GET /user/{username}/team/cadences
        # Returns: list of {id, name}
    
    - get_cadence_metrics(cadence_name: str, 
                          start_date: str, end_date: str) -> dict
        # POST /user/{username}/cadence/metrics
        # Returns: prospectsAdded, inCadenceCount, prospectsCompleted,
        #          emailsSent, opened, clicked, replied, bounced
    
    Webhooks (configure in Klenty UI, handle in Azure Functions):
    - Supported events: reply, cadenceFirstReply, sendProspect, 
      prospect, startCadence, completeCadence, onMailBounce, 
      open, click, unsubscribe
    
    Bulk Operations:
    - import_prospects_to_list(contacts: list[dict], 
                               list_name: str) -> dict
        # Add multiple prospects. If list is linked to a cadence,
        # they auto-start the cadence.
    
    NOTE: Klenty requires email as primary identifier.
    Contacts without corporate_email CANNOT be added to Klenty.
    """
```

### 3.4 Getlate.dev Client — same as v2

```python
class GetlateClient:
    """Same as v2. Posts + firstComment for LinkedIn. No polls."""
```

### 3.5 Hunter.io Client — NEW

**Base URL:** `https://api.hunter.io/v2`
**Auth:** Query param `api_key`
**Free tier:** 25 searches/month, 50 verifications/month

```python
class HunterClient:
    """
    Backup email finder (waterfall step 2).
    
    - find_email(first_name: str, last_name: str, 
                 domain: str) -> dict
        # GET /email-finder?domain=X&first_name=Y&last_name=Z
        # Returns: {email, score, position, company}
        # Score > 90 = high confidence
        # Costs 1 search credit (25/month free)
    
    - verify_email(email: str) -> dict
        # GET /email-verifier?email=X
        # Returns: {result: "deliverable"|"undeliverable"|"risky", score}
        # Costs 1 verification credit (50/month free)
    
    - get_account_info() -> dict
        # Check remaining credits
    """
```

---

## 4. Email Enrichment Waterfall Engine — NEW

This is the core new component. It tries multiple sources in sequence to find corporate emails.

```python
class EmailEnrichmentEngine:
    """
    Waterfall enrichment: tries sources in order until email found.
    
    CORPORATE EMAIL WATERFALL:
    ─────────────────────────
    Step 1: PhantomBuster Email Discovery (built into Profile Scraper)
            - Best hit rate for LinkedIn profiles
            - Costs 1 PB email credit per attempt
            - ~50% success rate
    
    Step 2: Hunter.io Email Finder (if step 1 failed)
            - Domain-based lookup (needs company_domain)
            - Free: 25/month
            - Good for corporate domains
    
    Step 3: Apollo Enrichment (LAST RESORT)
            - Costs 1 of your 100 lifetime credits
            - Only for contacts with engagement_score >= 20
            - Requires manual approval flag in config
    
    PERSONAL EMAIL EXTRACTION (separate flow):
    ──────────────────────────────────────────
    - PhantomBuster "LinkedIn Connections to Emails" phantom
    - Only works for 1st-degree connections
    - Extracts email visible on LinkedIn profile (usually personal)
    - 40 profiles/day (75 with Sales Nav)
    - Results stored in contacts.personal_email
    - FLAGGED as retargeting_only — never passed to Klenty
    
    Methods:
    - enrich_corporate_email(contact: dict) -> dict
        # Runs waterfall for corporate email
        # Updates contact with corporate_email + email_enrichment_source
        # Tracks credits consumed
    
    - enrich_batch(contacts: list[dict], max_pb_credits: int = 50) -> list[dict]
        # Batch enrichment with credit budget
        # Prioritizes contacts by engagement_score (highest first)
        # Stops when budget exhausted
    
    - extract_personal_emails(max_per_day: int = 40) -> list[dict]
        # Launches Connections to Emails phantom
        # Returns contacts with personal emails
        # Updates contacts.csv with personal_email field
    
    - get_credit_status() -> dict
        # Returns remaining credits per source:
        # {phantombuster: X/500, hunter: Y/25, apollo: Z/100}
    
    CREDIT BUDGET (monthly):
    - PhantomBuster: 500 email credits → ~250 verified emails (50% hit rate)
    - Hunter.io: 25 lookups → ~15 verified emails (60% hit rate)
    - Apollo: 100 total (not monthly!) → save for emergency
    - Total realistic yield: ~265 new corporate emails/month
    """
```

---

## 5. Workflow Definitions

### 5.1 Poll Campaign Workflow (6 phases) — UPDATED

**PHASE 1: REGISTER POLL** — same as v2 (manual via Flask UI)

**PHASE 2: PROMOTE TO 1ST CONNECTIONS** — same as v2 (PhantomBuster Message Sender)

**PHASE 3: CONNECT WITH NEW PROSPECTS — UPDATED (Sales Navigator)**

```
Trigger: User clicks "Launch Connect" in Flask UI

1. User provides a Sales Navigator search URL in the Flask form
   (pre-filtered in Sales Nav UI for Colombia + CPG + marketing titles)
   OR
   Call Apollo search_people() with ICP filters (free) to get names+companies,
   then use PhantomBuster Sales Nav Search Export to find their LinkedIn URLs

2. Launch PhantomBuster "Sales Navigator Search Export" with the search URL
3. Wait, download results → list of linkedin_url + name + title + company
4. Cross-reference with contacts.csv — exclude existing contacts
5. Insert new prospects into contacts.csv (source = "sales_navigator")
6. Render connection request message (MAX 300 chars):
   "Hi {first_name}, researching {poll_topic} and would love to 
    connect. Running a poll on this — your {industry} expertise 
    would be valuable!"
7. Generate CSV for PhantomBuster Auto Connect
8. Respect daily limit: max 20 rows
9. Launch PhantomBuster "LinkedIn Auto Connect" WITH email discovery enabled
   → This simultaneously sends connection request AND finds corporate email
10. Wait, download results
11. Update contacts.csv: connection_request_sent = "true", 
    corporate_email (if found), email_enrichment_source = "phantombuster"
12. Log to campaign_log
```

**PHASE 4: EXTRACT POLL VOTERS** — same as v2

**PHASE 5: FOLLOW UP VOTERS WITH BLOG LINKS** — same as v2

**PHASE 6: ENRICH & ADD TO KLENTY — UPDATED**

```
Trigger: Timer (daily) — polls with status == "followup_sent"

1. Read poll_voters/{poll_id}_voters.csv + contacts.csv
2. Filter: corporate_email IS empty AND engagement_score >= 10

3. Run waterfall enrichment:
   a. PhantomBuster email finder (batch, up to credit budget)
   b. Hunter.io fallback for failures (if company_domain known)
   c. Apollo enrichment ONLY for engagement_score >= 20 (last resort)

4. For contacts WITH corporate_email AND in_email_cadence != "true":
   a. Create prospect in Klenty via API:
      {Email: corporate_email, FirstName, LastName, Company, Title,
       CustomFields: {source: "linkedin_poll", poll_topic, engagement_score}}
   b. Start Klenty cadence "poll-voter-nurture"
   c. Update contacts.csv: in_email_cadence = "true", 
      klenty_prospect_id, klenty_cadence_name

5. Update polls.csv: status = "completed"
6. Log to campaign_log
```

### 5.2 Regular Posting Workflow — same as v2 (Getlate)

### 5.3 Cold Email Nurture Workflow — UPDATED (now uses Klenty)

**Trigger:** Timer — Monday 10:00 AM

```
1. Read contacts.csv
2. Filter: corporate_email IS NOT empty 
   AND in_email_cadence != "true"
   AND engagement_score >= 5
3. For each qualifying contact:
   a. Create prospect in Klenty via API
   b. Add to Klenty list "cold-outreach"
      (list is linked to cadence "cold-intro" → auto-starts)
4. Update contacts.csv: in_email_cadence = "true",
   klenty_cadence_name = "cold-intro"
5. Log to campaign_log
```

### 5.4 Personal Email Extraction Workflow — NEW

**Trigger:** Timer — Weekly (Sunday night)

```
1. Launch PhantomBuster "LinkedIn Connections to Emails"
   - Input: LinkedIn connections archive CSV (exported from LinkedIn)
   - Max: 40/day basic, 75/day Sales Nav
2. Wait, download results
3. For each result with personal email:
   a. Match to contacts.csv by linkedin_url
   b. Update contacts.personal_email (if not already set)
   c. DO NOT update corporate_email (keep separate)
4. Log to campaign_log (action = "enriched_personal")
```

### 5.5 Retargeting Audience Sync Workflow — NEW

**Trigger:** Timer — Weekly (Monday 6 AM, before cold email)

```
1. Read contacts.csv
2. Filter: personal_email IS NOT empty
3. Generate platform-specific audience CSVs:
   a. Meta Custom Audience: email, fn, ln, ct, st, country
   b. LinkedIn Matched Audience: email (one column)
   c. Google Customer Match: Email, First Name, Last Name, Country
4. Upload to retargeting/ folder in Azure Blob
5. Log to campaign_log (action = "audience_exported")

NOTE: Actual upload to Meta/LinkedIn/Google ad platforms is MANUAL
for MVP. User downloads CSV from Flask dashboard and uploads via
each platform's audience manager. Automate via APIs in v4.
```

### 5.6 Klenty Webhook Handler — NEW

**Trigger:** HTTP trigger (Klenty sends webhooks to Azure Function URL)

```
Klenty webhook events we handle:

- reply → Update contacts.csv: engagement_score += 20
         Log to campaign_log
         
- cadenceFirstReply → High-value signal. Flag contact for personal follow-up.
                       engagement_score += 30

- open → engagement_score += 2 (cap at 5 opens per contact)

- click → engagement_score += 5

- onMailBounce → Mark corporate_email as invalid
                 Remove from cadence
                 Try to re-enrich with Hunter.io
                 
- unsubscribe → Mark contact as do_not_email = "true"
                Remove from all cadences
                NEVER re-add

- completeCadence → Mark cadence as complete
                    If no reply, move to "long-term-nurture" cadence
```

---

## 6. Flask Web Dashboard — UPDATED

### 6.1 Additional Routes (on top of v2)

```python
# ─── Enrichment Dashboard ────────────────────────────
@app.route("/enrichment", methods=["GET"])
def enrichment_dashboard():
    """
    Shows:
    - Credit status: PhantomBuster (X/500), Hunter (Y/25), Apollo (Z/100)
    - Contacts without corporate email (count)
    - Contacts without personal email (count)  
    - Enrichment history (last 30 days, chart)
    - Button: "Run Enrichment Now" (triggers enrichment workflow)
    """

# ─── Klenty Integration ──────────────────────────────
@app.route("/klenty", methods=["GET"])
def klenty_dashboard():
    """
    Shows:
    - Active cadences from Klenty API
    - Prospects in each cadence (count)
    - Recent engagement: replies, opens, clicks, bounces
    - Button: "Sync Engagement" (pulls latest from Klenty)
    """

# ─── Retargeting Audiences ───────────────────────────
@app.route("/retargeting", methods=["GET"])
def retargeting_audiences():
    """
    Shows:
    - Total personal emails collected
    - Last audience export date
    - Download buttons for each platform CSV
    - Button: "Generate Fresh Audiences"
    """

@app.route("/retargeting/download/<platform>", methods=["GET"])
def download_audience(platform):
    """Download retargeting CSV for meta|linkedin|google"""
```

---

## 7. Azure Functions Structure — UPDATED

### 7.1 Project Structure

```
linkedin-automation/
├── host.json
├── local.settings.json
├── requirements.txt
│
├── function_app.py                 # All function definitions
│
├── flask_app/
│   ├── __init__.py
│   ├── routes.py
│   ├── templates/
│   │   ├── base.html
│   │   ├── dashboard.html
│   │   ├── polls.html
│   │   ├── poll_new.html
│   │   ├── contacts.html
│   │   ├── contacts_upload.html
│   │   ├── content.html
│   │   ├── content_new.html
│   │   ├── campaigns.html
│   │   ├── enrichment.html         # NEW
│   │   ├── klenty.html             # NEW
│   │   ├── retargeting.html        # NEW
│   │   └── status.html
│   └── static/
│
├── shared/
│   ├── __init__.py
│   ├── clients/
│   │   ├── __init__.py
│   │   ├── phantombuster.py
│   │   ├── apollo.py               # Simplified (search only)
│   │   ├── klenty.py               # NEW
│   │   ├── getlate.py
│   │   └── hunter.py               # NEW
│   ├── enrichment/                  # NEW
│   │   ├── __init__.py
│   │   └── waterfall.py            # EmailEnrichmentEngine
│   ├── workflows/
│   │   ├── __init__.py
│   │   ├── poll_campaign.py
│   │   ├── regular_posting.py
│   │   ├── cold_email.py           # UPDATED (uses Klenty)
│   │   ├── enrichment.py           # NEW
│   │   └── retargeting.py          # NEW
│   ├── storage/
│   │   ├── __init__.py
│   │   └── blob_csv.py
│   ├── templates/
│   │   ├── poll_promote.txt
│   │   ├── poll_connect.txt
│   │   ├── poll_followup.txt
│   │   └── cold_email_intro.txt    # Cadence content stays in Klenty UI
│   └── utils/
│       ├── __init__.py
│       ├── rate_limiter.py
│       ├── csv_handler.py
│       ├── template_engine.py
│       └── logger.py
│
└── tests/
    └── ...
```

### 7.2 function_app.py — UPDATED

```python
import azure.functions as func
import logging

app = func.FunctionApp()

# ─── Flask Dashboard ─────────────────────────────────
# Same as v2 (WsgiMiddleware)

# ─── Timers from v2 (same) ──────────────────────────
# poll_extract_check: daily 9 AM
# poll_followup_check: daily 10 AM
# regular_post: Tue+Thu 9 AM

# ─── NEW/UPDATED Timers ─────────────────────────────

@app.function_name("enrichment_daily")
@app.timer_trigger(schedule="0 0 11 * * *",  # Daily 11 AM UTC
                   arg_name="timer")
async def enrichment_daily(timer: func.TimerRequest):
    """
    Daily enrichment run:
    1. Enrich poll voters (Phase 6)
    2. Run waterfall for contacts with no corporate_email
    3. Budget: max 30 PB credits per daily run (saves credits for month)
    """

@app.function_name("cold_email_klenty")
@app.timer_trigger(schedule="0 0 10 * * 1",  # Monday 10 AM UTC
                   arg_name="timer")
async def cold_email_klenty(timer: func.TimerRequest):
    """Push qualifying contacts to Klenty cadences."""

@app.function_name("personal_email_extraction")
@app.timer_trigger(schedule="0 0 2 * * 0",  # Sunday 2 AM UTC
                   arg_name="timer")
async def personal_email_extraction(timer: func.TimerRequest):
    """Weekly: extract personal emails from 1st connections."""

@app.function_name("retarget_audience_sync")
@app.timer_trigger(schedule="0 0 6 * * 1",  # Monday 6 AM UTC
                   arg_name="timer")
async def retarget_audience_sync(timer: func.TimerRequest):
    """Weekly: generate retargeting audience CSVs."""

@app.function_name("klenty_webhook")
@app.route(route="webhooks/klenty", methods=["POST"],
           auth_level=func.AuthLevel.FUNCTION)
async def klenty_webhook(req: func.HttpRequest) -> func.HttpResponse:
    """
    Handle Klenty webhook events:
    reply, open, click, bounce, unsubscribe, completeCadence
    Update engagement scores and contact status in contacts.csv.
    """
```

### 7.3 local.settings.json — UPDATED

```json
{
  "IsEncrypted": false,
  "Values": {
    "AzureWebJobsStorage": "UseDevelopmentStorage=true",
    "FUNCTIONS_WORKER_RUNTIME": "python",
    "AZURE_STORAGE_CONNECTION_STRING": "",
    "BLOB_CONTAINER_NAME": "marketing-automation",
    
    "PHANTOMBUSTER_API_KEY": "",
    "PB_SALES_NAV_EXPORT_AGENT_ID": "",
    "PB_PROFILE_SCRAPER_AGENT_ID": "",
    "PB_POLL_VOTER_AGENT_ID": "",
    "PB_MESSAGE_SENDER_AGENT_ID": "",
    "PB_AUTO_CONNECT_AGENT_ID": "",
    "PB_CONNECTIONS_EMAILS_AGENT_ID": "",
    "PB_EMAIL_FINDER_AGENT_ID": "",
    
    "APOLLO_API_KEY": "",
    
    "KLENTY_API_KEY": "",
    "KLENTY_USERNAME": "you@yourdomain.com",
    "KLENTY_COLD_CADENCE_NAME": "cold-intro",
    "KLENTY_NURTURE_CADENCE_NAME": "poll-voter-nurture",
    "KLENTY_LONGTERM_CADENCE_NAME": "long-term-nurture",
    "KLENTY_WEBHOOK_SECRET": "",
    
    "GETLATE_API_KEY": "",
    "GETLATE_LINKEDIN_ACCOUNT_ID": "",
    
    "HUNTER_API_KEY": "",
    
    "DAILY_CONNECTION_LIMIT": "20",
    "DAILY_MESSAGE_LIMIT": "50",
    "DAILY_PB_EMAIL_CREDIT_BUDGET": "30",
    "POLL_VOTER_EXTRACTION_DELAY_DAYS": "5",
    "BLOG_FOLLOWUP_DELAY_HOURS": "24"
  }
}
```

---

## 8. Dependencies (requirements.txt)

```
# Azure
azure-functions>=1.17.0
azure-storage-blob>=12.19.0

# Web Framework
Flask>=3.0.0

# HTTP & API
requests>=2.31.0
tenacity>=8.2.0

# Configuration
python-dotenv>=1.0.0

# Testing
pytest>=7.4.0
pytest-mock>=3.11.0
responses>=0.23.0
```

---

## 9. Data Flow Summary

```
┌─────────────────────────────────────────────────────────────────┐
│                     PROSPECTING                                  │
│                                                                  │
│  Apollo Free Search ──→ name + company + title (no LinkedIn URL) │
│         │                                                        │
│         ▼                                                        │
│  Sales Navigator ──→ LinkedIn URL + name + title + company       │
│  (via PhantomBuster                                              │
│   Sales Nav Export)                                              │
│         │                                                        │
│         ▼                                                        │
│    contacts.csv (Azure Blob)                                     │
└─────────┬───────────────────────────────────────────────────────┘
          │
┌─────────▼───────────────────────────────────────────────────────┐
│                  EMAIL ENRICHMENT WATERFALL                       │
│                                                                  │
│  CORPORATE EMAIL:                                                │
│  ┌─────────────┐    ┌──────────┐    ┌────────┐                 │
│  │PhantomBuster │───→│Hunter.io │───→│Apollo  │                 │
│  │Email Finder  │    │(25/mo)   │    │(LAST   │                 │
│  │(500/mo)      │    │          │    │RESORT) │                 │
│  └──────┬───────┘    └────┬─────┘    └───┬────┘                 │
│         │ ~50% hit        │ ~60% hit     │                      │
│         └────────┬────────┘              │                      │
│                  ▼                       │                      │
│          corporate_email found ──────────┘                      │
│                  │                                               │
│  PERSONAL EMAIL (separate flow):                                │
│  ┌──────────────────────────┐                                   │
│  │PhantomBuster Connections │    Only 1st-degree connections    │
│  │to Emails (40-75/day)     │──→ personal_email                 │
│  └──────────────────────────┘    ⚠️ RETARGETING ONLY            │
│                                                                  │
└─────────┬───────────────────────────────┬───────────────────────┘
          │                               │
┌─────────▼──────────┐          ┌────────▼────────────────────┐
│   COLD EMAIL        │          │   RETARGETING                │
│   (Klenty)          │          │                              │
│                     │          │  personal_email → CSV export │
│  corporate_email    │          │  Upload to:                  │
│  → Klenty prospect  │          │  • Meta Custom Audiences     │
│  → Start cadence    │          │  • LinkedIn Matched Audiences│
│  → A/B test emails  │          │  • Google Customer Match     │
│  → Track engagement │          │                              │
│  → Webhooks back    │          │  (Manual upload for MVP,     │
│    to orchestrator   │          │   automate via APIs in v4)  │
└─────────────────────┘          └─────────────────────────────┘
```

---

## 10. LinkedIn Account Safety

```
CRITICAL: Sales Navigator + PhantomBuster = powerful but risky.

Daily Limits (conservative for MVP):
- Connection requests: 20/day (LinkedIn allows ~100/week)
- Messages to 1st connections: 50/day
- Profile views (scraping): 80/day basic, 150/day Sales Nav
- Email extraction from connections: 40/day (75 Sales Nav)

Safety Practices:
1. NEVER exceed these limits — LinkedIn bans are hard to reverse
2. Warm up gradually: Week 1 = 10 connections/day, 
   Week 2 = 15, Week 3 = 20
3. Run PhantomBuster during business hours only (9AM-6PM)
4. Use random delays (30-60s between actions)
5. Consider a DEDICATED LinkedIn account for automation
   (protect your main profile)
6. Refresh LinkedIn session cookie weekly in PhantomBuster
7. Don't run multiple phantoms simultaneously during warmup
8. If you get a LinkedIn warning, STOP ALL AUTOMATION for 48h
```

---

## 11. MVP Scope

### Includes:
- [x] Azure Blob CSV storage layer
- [x] PhantomBuster client (7 phantom types)
- [x] Apollo client (search only)
- [x] Klenty client (prospects, cadences, webhooks)
- [x] Getlate client (posts + first comment)
- [x] Hunter.io client (backup email finder)
- [x] Email enrichment waterfall engine
- [x] Poll campaign workflow (6 phases, Sales Nav integrated)
- [x] Regular posting workflow
- [x] Cold email via Klenty
- [x] Personal email extraction for retargeting
- [x] Retargeting audience CSV generation
- [x] Klenty webhook handler
- [x] Flask dashboard with enrichment, Klenty, and retargeting views
- [x] Azure Functions timer + HTTP triggers

### Does NOT Include:
- [ ] LinkedIn poll creation (manual)
- [ ] Flask authentication (add later)
- [ ] Automated ad platform audience upload (manual for MVP)
- [ ] A/B testing orchestration (handled in Klenty UI)
- [ ] CRM integration
- [ ] Content/image generation

### Monthly Budget: ~$218/mo
- PhantomBuster Starter: $69
- LinkedIn Sales Navigator: $99
- Klenty Startup: $50
- Apollo / Getlate / Hunter / Azure: $0

### Monthly Yield Estimates:
- ~250 new corporate emails enriched
- ~15 backup emails via Hunter
- 8 LinkedIn posts published
- 2 poll campaigns executed
- ~300 personal emails for retargeting audiences
- Unlimited Klenty cold email sends (within deliverability best practices)

---

## 12. Setup Instructions for Claude Code

```
1. Create Azure Functions project with Python v2 model
2. Implement shared/storage/blob_csv.py FIRST
3. Implement API clients in order:
   a. phantombuster.py (most complex — 7 phantom types + slot management)
   b. klenty.py (new — prospects + cadences + webhooks)
   c. apollo.py (simple — search_people only)
   d. hunter.py (simple — find_email + verify)
   e. getlate.py (simple — create_linkedin_post)
4. Implement shared/enrichment/waterfall.py (depends on PB + Hunter + Apollo clients)
5. Implement workflows in shared/workflows/
6. Build Flask app in flask_app/
7. Wire everything in function_app.py
8. Test locally with Azure Functions Core Tools + Azurite

Pre-requisites before running:
- PhantomBuster account with 7 phantoms configured in dashboard
- LinkedIn Sales Navigator subscription
- Klenty account with cadences created: "cold-intro", "poll-voter-nurture", "long-term-nurture"
- Apollo account (just need free API key)
- Getlate account with LinkedIn profile connected
- Hunter.io account (free)
- Azure Storage account with "marketing-automation" container
```
