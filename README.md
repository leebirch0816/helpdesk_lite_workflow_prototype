# HelpDesk Lite - Workflow Prototype (Status Transitions + History)

This is a small Flask + SQLite prototype focusing on:

- Ticket creation (basic)
- **Status transitions with workflow rules** (FR3)
- **Status history logging** (who/when/from/to)
- Basic RBAC simulation (Requester vs. Agent vs. Admin) via a demo login page

## 1) Setup (Windows PowerShell / CMD)

```bat
cd helpdesk_lite_workflow_prototype
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open: http://127.0.0.1:5000

## 2) Demo Accounts

Pick one user from the login dropdown:

- requester1 (Requester)
- agent1 (Agent)
- admin1 (Admin)

**RBAC rules:**
- Requester can view only their own tickets.
- Agent/Admin can view all tickets and can change status.

## 3) Workflow Rules (Allowed Transitions)

```
New -> In Progress
In Progress -> Waiting for Customer, Resolved
Waiting for Customer -> In Progress, Resolved
Resolved -> Closed, In Progress
Closed -> (no transitions)
```

Example invalid transition:
- New -> Closed (blocked, returns error)

## 4) API Test (curl.exe on Windows)

> Make sure you're logged in as Agent/Admin in the browser first (session cookie is needed).  
> For pure API testing without browser sessions, you can extend this prototype to accept tokens/headers.

### A) Get ticket detail (HTML)
```bat
curl.exe -i http://127.0.0.1:5000/tickets/1
```

### B) Update status (JSON)
In a real API test, include the session cookie. In Postman, it stores cookies automatically after login.

Example request (replace COOKIE_VALUE):
```bat
curl.exe -i ^
  -H "Content-Type: application/json" ^
  -H "Cookie: session=COOKIE_VALUE" ^
  -X PUT ^
  -d "{\"new_status\":\"In Progress\"}" ^
  http://127.0.0.1:5000/tickets/1/status
```

## 5) Evidence Screenshots to Capture (for report)

- Ticket detail page showing Status + Status History table
- A successful status update (UI flash message and new history row)
- An invalid transition attempt (blocked with error message)
- Unauthorized attempt (Requester tries to change status -> 403)

## Files

- `app.py` - Flask app (DB init + routes + workflow validation)
- `templates/` - HTML templates (minimal UI)
- `helpdesk.db` - SQLite database created at runtime
