# Quickstart: Governing AI Spend with Snowflake Cortex AI Gateway, Budgets & Per-User Quotas

**Duration:** ~45–50 Minutes (Instructor Demo + Hands-On Lab)  
**Target Audience:** Platform Administrators, FinOps Engineers, AI / Application Developers  
**Roadmap / Use Case:** `AG-13` — *AI Gateway budgets + per-user quotas* (FinOps `UC-002`)  
**Official Reference:** [Cortex AI Gateway Cost Management](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-ai-gateway/cost-management)

> **Security & Safety Rules:**
> 1. **Never commit secrets or real account identifiers** (`ORG-ACCOUNT`, PATs, passwords, or private emails) into Git. Use environment variables (`SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_PAT`, `SNOWFLAKE_PAT_USER2`) or placeholders.
> 2. **Always scope test quotas explicitly.** By default, a newly created `SNOWFLAKE.CORE.QUOTA` applies to **`ALL_USERS`** in the account. This lab scopes the quota strictly to `AI_GATEWAY_DEMO_ROLE` and excludes `ACCOUNTADMIN` so other users in your Snowflake account are never interrupted.

---

## Table of Contents
1. [Overview & Architecture](#1-overview--architecture)
2. [Prerequisites & Finding Your Account Identifier](#2-prerequisites--finding-your-account-identifier)
3. [Step 1 — Verify Profile Email & Open a Snowsight Worksheet](#3-step-1--verify-profile-email--open-a-snowsight-worksheet)
4. [Step 2 — Pre-Flight AI Gateway Discovery (Snowsight UI + SQL)](#4-step-2--pre-flight-ai-gateway-discovery-snowsight-ui--sql)
5. [Step 3 — Provision RBAC Roles, Tags, Test Users, Network Policy & PATs](#5-step-3--provision-rbac-roles-tags-test-users-network-policy--pats)
6. [Step 4 — Configure Shared Resource Budget & Custom Action](#6-step-4--configure-shared-resource-budget--custom-action)
7. [Step 5 — Configure Scoped Per-User Quota & Block Enforcement](#7-step-5--configure-scoped-per-user-quota--block-enforcement)
8. [Step 6 — Run Python Client, Inspect Traces & Trigger Quota Block](#8-step-6--run-python-client-inspect-traces--trigger-quota-block)
9. [Step 7 — Verify Cost Attribution, Self-Service Status & Budget Thresholds](#9-step-7--verify-cost-attribution-self-service-status--budget-thresholds)
10. [Step 8 — User Unblock Recovery, Cost Hygiene & Cleanup](#10-step-8--user-unblock-recovery-cost-hygiene--cleanup)
11. [Troubleshooting Reference & Role Takeaways](#11-troubleshooting-reference--role-takeaways)

---

## 1. Overview & Architecture

When developers and AI agents invoke foundation models directly or via ungoverned keys, a single runaway loop can generate unexpected spend before monthly invoices arrive. Snowflake **Cortex AI Gateway** solves this with a single account-level endpoint (`SNOWFLAKE`) and two complementary FinOps controls:

```text
  [AI Client / Python App / Coding Agent]
         │  Authorization: Bearer <PAT>
         ▼
  https://<ORG>-<ACCOUNT>.snowflakecomputing.com/api/v2/aigateways/SNOWFLAKE/v1/...
         │
         ├──► Access Control: USAGE on AI GATEWAY SNOWFLAKE + SNOWFLAKE.CORTEX_USER
         ├──► Real-Time Telemetry: OpenTelemetry Spans → AGENT_TRACE_TABLE('SNOWFLAKE')
         ├──► Usage Metering (AI Credits): AI_GATEWAY_USAGE_HISTORY / USER_AI_USAGE_HISTORY
         │
         ├──► Layer 1: Shared Resource Budget (SNOWFLAKE.CORE.BUDGET)
         │      • Pooled team spend via User Tag (COST_CENTER = 'FINOPS_UC002')
         │      • Periodic eval (TIER_6H = 6.5h default | TIER_1H = 1h, 12x compute)
         │      • Email/Webhook alerts + Stored Procedure Custom Action (LOG / REVOKE)
         │
         └──► Layer 2: Per-User Quota (SNOWFLAKE.CORE.QUOTA)
                • Individual Daily / Weekly / Monthly ceiling (never pooled)
                • Evaluated continuously; blocks ONLY the breaching user within minutes
                • Self-service check: TABLE(SNOWFLAKE.LOCAL.MY_BUDGET_SUMMARY())
```

### What You Will Learn
* How to navigate Snowsight (**AI Gateway**, **AI Governance**, **Cost Management**, **Users & Roles**) alongside SQL.
* How to isolate FinOps auditing (`MONITOR`) from inference execution (`USAGE`).
* How OpenTelemetry traces (`AGENT_TRACE_TABLE`) differ from `ACCOUNT_USAGE` billing views (`AI_GATEWAY_USAGE_HISTORY`, `USER_AI_USAGE_HISTORY`).
* How Shared Resource Budgets (team pooling + custom actions) complement Per-User Quotas (hard individual blast-radius blocking).

### Lab Files
* **SQL Script:** [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql)
* **Python Test Harness:** [test_ai_gateway_quotas.py](./test_ai_gateway_quotas.py)
* **Technical Deep-Dive:** [AI_Gateway_Budgets_Quotas_POC_Guide.md](./AI_Gateway_Budgets_Quotas_POC_Guide.md)

---

## 2. Prerequisites & Finding Your Account Identifier

### Required Environment
* **Snowflake Account:** **Enterprise Edition** or higher (required for Custom Budgets `SNOWFLAKE.CORE.BUDGET`).
* **Snowflake Role:** `ACCOUNTADMIN` (or a role holding `SNOWFLAKE.BUDGET_CREATOR`, `SNOWFLAKE.QUOTA_CREATOR`, `CREATE INTEGRATION`, `CREATE NETWORK POLICY`, and `MANAGE GRANTS`).
* **Local Machine:** Python **3.9+** (standard library only — **zero `pip install` needed**), PowerShell or Bash terminal, and outbound HTTPS (`443`) access to `*.snowflakecomputing.com`.

### How to Find Your Account Identifier (`<YOUR_ACCOUNT_IDENTIFIER>`)
You can get your account identifier (`<ORG_NAME>-<ACCOUNT_NAME>`) in either way:

* **Option A (Snowsight UI):**
  1. Sign in to **Snowsight**.
  2. Click your account/user menu in the **bottom-left corner** » hover over **Account** » hover over your current account » click **Copy account identifier** (format: `ORGNAME-ACCOUNTNAME`).
* **Option B (SQL):**
  ```sql
  SELECT CURRENT_ORGANIZATION_NAME() || '-' || CURRENT_ACCOUNT_NAME() AS ACCOUNT_IDENTIFIER;
  ```

---

## 3. Step 1 — Verify Profile Email & Open a Snowsight Worksheet

### 3.1 Verify Your Email Address (Required for Budget & Quota Email Alerts)
Snowflake Budgets and Per-User Quotas only dispatch email alerts to **verified** Snowflake email addresses:
1. In **Snowsight**, click your username in the **bottom-left corner** » select **Settings**.
2. Open the **Profile** tab.
3. Confirm **First name**, **Last name**, and **Email** are filled in.
4. If the email shows as unverified, click **Resend verification email** and click the verification link sent to your inbox.

### 3.2 Open a SQL Worksheet & Set Context
1. In the left navigation bar, select **Projects** » **Worksheets** (or click **`+ Create`** » **SQL Worksheet**).
2. In the **top-right context bar** of the worksheet:
   * Set **Role** to `ACCOUNTADMIN`.
   * Set **Warehouse** to `COMPUTE_WH` (or an active virtual warehouse in your account).

---

## 4. Step 2 — Pre-Flight AI Gateway Discovery (Snowsight UI + SQL)

Snowflake automatically provisions one account-level AI Gateway named **`SNOWFLAKE`** (there is no `CREATE AI GATEWAY` statement).

### 4.1 Explore the Snowsight AI Governance & Gateway Pages
1. **Open AI Governance:** In the left navigation menu, go to **Governance & security** » **AI governance**. This page summarizes account-wide AI usage, agent activity, and governance status.
2. **Open AI Gateway Observability:** In the left navigation menu, go to **AI Gateway** (or **AI & ML** » **Cortex AI Gateway**) » **Observability** » **Analytics** tab. Notice the four built-in analytics views (**Models**, **Reliability**, **Tools**, **Sessions**).
3. *(Optional)* To inspect MCP server governance if enabled, go to **AI Gateway** » **MCP & Tools** » **Activity** tab.

### 4.2 Run Phase 0 Discovery SQL
Copy and run **Phase 0** from [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) in your SQL Worksheet:

```sql
USE ROLE ACCOUNTADMIN;

SHOW AI GATEWAYS;
DESCRIBE AI GATEWAY SNOWFLAKE;
SHOW GRANTS ON AI GATEWAY SNOWFLAKE;

SHOW PARAMETERS LIKE 'CORTEX_MODELS_ALLOWLIST' IN ACCOUNT;
SHOW PARAMETERS LIKE 'CORTEX_ENABLED_CROSS_REGION' IN ACCOUNT;
SELECT CURRENT_IP_ADDRESS() AS MY_IPV4;
```

**What to Check in the Results:**
* **`DESCRIBE AI GATEWAY SNOWFLAKE;`:** Confirms your gateway endpoint URL, allowed models (`'*'` or allowlist), and logging settings (`logging.enabled`, `enable_client_telemetry`, `capture_payload`).
  > **Warning:** If you ever customize settings with `ALTER AI GATEWAY SNOWFLAKE FROM SPECIFICATION $$ ... $$;`, Snowflake performs a **full replacement** (not a patch). Always copy the current spec first.
* **`SHOW GRANTS ON AI GATEWAY SNOWFLAKE;`:** Check if `USAGE` is granted to `PUBLIC`. In production environments, revoke `PUBLIC` access (`REVOKE USAGE ON AI GATEWAY SNOWFLAKE FROM PUBLIC;`) and grant `USAGE` only to explicit AI roles.
* **`CURRENT_IP_ADDRESS()`:** Note your public IPv4 address for the Network Rule in Step 3. *(If empty due to IPv6, run `curl.exe -s https://api.ipify.org` in PowerShell or `curl -s https://api.ipify.org` in Bash.)*

---

## 5. Step 3 — Provision RBAC Roles, Tags, Test Users, Network Policy & PATs

Run **Phase 1** of [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) after replacing `<YOUR_TEST_EMAIL_1>`, `<YOUR_TEST_EMAIL_2>`, and `<YOUR_PUBLIC_IPV4>`.

### 5.1 What Phase 1 Creates
1. **Database, Schema & FinOps Audit Table:** `HORIZON_POC_DB.AI_FINOPS.FINOPS_BUDGET_ALERTS` (stores records inserted by our Budget Custom Action procedure).
2. **Cost-Center Tag:** `HORIZON_POC_DB.AI_FINOPS.COST_CENTER` with allowed values `'FINOPS_UC002'`, `'PLATFORM_ENG'`, `'DATA_SCIENCE'`.
   * *Verify in Snowsight:* **Governance & security** » **Tags & policies** » **Tags** tab.
3. **Least-Privilege RBAC Separation:**
   * `AI_GATEWAY_DEMO_ROLE` receives `USAGE ON AI GATEWAY SNOWFLAKE` + `SNOWFLAKE.CORTEX_USER` (can invoke models through the gateway and view **own** spans only).
   * `FINOPS_MONITOR_ROLE` receives `MONITOR ON AI GATEWAY SNOWFLAKE` + `SNOWFLAKE.USAGE_VIEWER` + `SELECT` on `FINOPS_BUDGET_ALERTS` (can audit **all users'** traces and usage views, **cannot** invoke models).
4. **Two Isolated Demo Users (`AI_POC_USER_1`, `AI_POC_USER_2`):**
   * Created with `TYPE = PERSON` (so they support **both** PAT API calls and logging into Snowsight to check `MY_BUDGET_SUMMARY()` and receive verified email alerts).
   * Both users are tagged `COST_CENTER = 'FINOPS_UC002'` so their combined gateway spend rolls up into one Shared Resource Budget.
5. **Network Policy (Required for PAT Authentication):**
   * *Snowsight Navigation:* **Governance & security** » **Network policies** (inspect `AI_GATEWAY_POC_NET_POLICY` and rule `AI_GATEWAY_POC_NET_RULE`).

### 5.2 Generate Programmatic Access Tokens (PATs)
You can generate the 7-day PATs either via SQL (already included at the bottom of Phase 1) or via Snowsight UI:

* **Option A (SQL — Phase 1):**
  ```sql
  ALTER USER AI_POC_USER_1 ADD PROGRAMMATIC ACCESS TOKEN AG13_USER1_PAT
      DAYS_TO_EXPIRY = 7 ROLE_RESTRICTION = AI_GATEWAY_DEMO_ROLE;

  ALTER USER AI_POC_USER_2 ADD PROGRAMMATIC ACCESS TOKEN AG13_USER2_PAT
      DAYS_TO_EXPIRY = 7 ROLE_RESTRICTION = AI_GATEWAY_DEMO_ROLE;
  ```
* **Option B (Snowsight UI):**
  1. In Snowsight left menu, navigate to **Governance & security** » **Users & roles** (or **Admin** » **Users & roles**).
  2. Click **`AI_POC_USER_1`**.
  3. Scroll to **Programmatic access tokens** » click **Generate new token**.
  4. Set Name = `AG13_USER1_PAT`, Expiration = `7 days`, Role restriction = `AI_GATEWAY_DEMO_ROLE`, and click **Generate**.
  5. Repeat for **`AI_POC_USER_2`**.

> **Important:** Copy both `token_secret` values immediately into a temporary local shell session—Snowflake displays each secret **only once**. *(To generate a PAT for your own currently logged-in user, click your bottom-left username » **Settings** » **Authentication** » **Programmatic access tokens**.)*

---

## 6. Step 4 — Configure Shared Resource Budget & Custom Action

Run **Phase 2** of [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) (replacing `<YOUR_VERIFIED_FINOPS_EMAIL>`).

### 6.1 Key Configuration Details
1. **Email Notification Integration:** Creates `FINOPS_BUDGET_EMAIL_INT` (`TYPE = EMAIL`) and runs `GRANT USAGE ON INTEGRATION FINOPS_BUDGET_EMAIL_INT TO APPLICATION SNOWFLAKE;`.
2. **Custom Action Stored Procedure:** Creates `HORIZON_POC_DB.AI_FINOPS.LOG_AND_MITIGATE_BUDGET_BREACH` (`EXECUTE AS OWNER`) and grants `USAGE` on the database, schema, and procedure `TO APPLICATION SNOWFLAKE`.
   * *Why `APPLICATION SNOWFLAKE` grants are mandatory:* Snowflake's internal budget maintenance service executes custom actions under the `SNOWFLAKE` application scope. Without these grants, custom actions fail silently or error at threshold time.
3. **Custom Budget (`AI_GATEWAY_TEAM_BUDGET`):**
   * `CREATE SNOWFLAKE.CORE.BUDGET` — custom budgets activate automatically (no `!ACTIVATE()` needed; only `ACCOUNT_ROOT_BUDGET` uses `ACTIVATE()`).
   * `SET_SPENDING_LIMIT(2)` — whole integer >= `1` credit/month (decimals are invalid).
   * `ADD_SHARED_RESOURCE('AI GATEWAY')` + `SET_USER_TAGS(...)` — pools spend across all users tagged `COST_CENTER = 'FINOPS_UC002'`.
   * `SET_REFRESH_TIER('TIER_1H')` — sets 1-hour evaluation latency for demo testing (**12× budget compute cost** vs default `TIER_6H` ~6.5h latency). **Always revert to `TIER_6H` in Step 8!**
   * `SET_NOTIFICATION_THRESHOLD(50)` — triggers email when **projected** monthly spend crosses `50%`.
   * `ADD_CUSTOM_ACTION(..., 'ACTUAL', 50)` — triggers `LOG_AND_MITIGATE_BUDGET_BREACH` deterministically when **actual** spend crosses `50%` (`1` AI credit).

### 6.2 Verify the Budget in Snowsight UI
1. In the left navigation menu, go to **Admin** » **Cost management**.
2. Select the **Budgets** tab.
3. Click **`AI_GATEWAY_TEAM_BUDGET`** under **Custom Budgets**.
4. Confirm you see:
   * Spending limit = `2` credits
   * Linked resource = `AI GATEWAY` + User tag `COST_CENTER = FINOPS_UC002`
   * Notification threshold = `50%` and Email recipient configured.

---

## 7. Step 5 — Configure Scoped Per-User Quota & Block Enforcement

Run **Phase 3** of [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) (replacing `<YOUR_VERIFIED_FINOPS_EMAIL>`).

### 7.1 What Phase 3 Configures
1. **Resource Binding:** `ADD_SHARED_RESOURCE('AI GATEWAY')` (AI domains can be combined—`'AI FUNCTION'`, `'CORTEX AGENT'`, `'SNOWFLAKE COCO'`, `'SNOWFLAKE COWORK'`—but never mixed with `'WAREHOUSE'`).
2. **User Scope Guardrail (`SET_QUOTA_USER_SCOPE`):**
   ```sql
   CALL HORIZON_POC_DB.AI_FINOPS.AI_GATEWAY_USER_QUOTA!SET_QUOTA_USER_SCOPE(PARSE_JSON('{
     "applies_to": { "type": "GROUP_OF_USERS", "roles": ["AI_GATEWAY_DEMO_ROLE"] },
     "excluded_by": { "roles": ["ACCOUNTADMIN"] }
   }'));
   ```
   Protects everyone outside `AI_GATEWAY_DEMO_ROLE` (and explicitly excludes `ACCOUNTADMIN`).
3. **Whole-Number Limits:** `1` credit `'DAILY'` and `5` credits `'MONTHLY'` (decimals, `0`, and negatives fail with `INVALID_LIMIT`).
4. **Warning & Breach Thresholds:** `80% PROJECTED` and `100% ACTUAL` on `'DAILY'` cycle with `notify_user = TRUE`.
5. **Built-in Hard Blocking:** `SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)` — blocks only the offending user within minutes of crossing `1` credit and emails them.

### 7.2 Verify the Quota in Snowsight UI
1. Go to **Admin** » **Cost management** » **Budgets** tab.
2. Locate and click **`AI_GATEWAY_USER_QUOTA`**.
3. Verify **Daily limit (`1`)**, **Monthly limit (`5`)**, **User scope (`AI_GATEWAY_DEMO_ROLE`)**, and **Block enforcement (`Enabled`)**.

---

## 8. Step 6 — Run Python Client, Inspect Traces & Trigger Quota Block

### 8.1 Set Environment Variables Locally
Do **not** edit your files to store secrets—export them only in your terminal session:

**Windows PowerShell:**
```powershell
$env:SNOWFLAKE_ACCOUNT = "<YOUR_ACCOUNT_IDENTIFIER>"   # e.g. MYORG-MYACCOUNT
$env:SNOWFLAKE_PAT = "<AI_POC_USER_1_PAT>"
$env:SNOWFLAKE_PAT_USER2 = "<AI_POC_USER_2_PAT>"
```

**macOS / Linux Bash:**
```bash
export SNOWFLAKE_ACCOUNT="<YOUR_ACCOUNT_IDENTIFIER>"
export SNOWFLAKE_PAT="<AI_POC_USER_1_PAT>"
export SNOWFLAKE_PAT_USER2="<AI_POC_USER_2_PAT>"
```

*(You can also pass `--account <YOUR_ACCOUNT_IDENTIFIER>` directly on any command below.)*

### 8.2 Lab Test 1 — Smoke Test (`--mode smoke`)
Send one governed request through `AI GATEWAY SNOWFLAKE`:
```powershell
python ".\AG13_AI_Gateway_Budgets_Quotas_POC\test_ai_gateway_quotas.py" --mode smoke
```
*(Note: Default uses OpenAI Chat Completions `/v1/chat/completions` with `--model openai-gpt-5`. For Anthropic Claude models, pass `--api-style messages --model <claude-model-name>`; for Llama/Mistral/DeepSeek, pass `--model <model-name>`.)*

**Verify Traces Immediately:**
* **Snowsight UI:** Navigate to **AI Gateway** » **Observability** » **Analytics** tab → check **Models** (requests, input/output tokens, active users) and **Reliability** (status codes, latency).
* **SQL (Phase 4.1):**
  ```sql
  SELECT TIMESTAMP, TRACE['trace_id']::STRING AS TRACE_ID, RECORD['name']::STRING AS SPAN_NAME,
         RESOURCE_ATTRIBUTES, RECORD_ATTRIBUTES, VALUE
  FROM TABLE(AGENT_TRACE_TABLE('SNOWFLAKE'))
  WHERE TIMESTAMP >= DATEADD('hour', -4, CURRENT_TIMESTAMP())
  ORDER BY TIMESTAMP DESC LIMIT 50;
  ```
  *Observation:* Running as `AI_GATEWAY_DEMO_ROLE` (`USAGE`) shows only that user's spans; running as `FINOPS_MONITOR_ROLE` (`MONITOR`) shows **all users'** spans.

### 8.3 Lab Test 2 — Quota Burst & Time-to-Enforce Measurement (`--mode quota-burst`)
Because the minimum per-user quota limit is `1` whole AI credit, send a controlled loop of padded prompts until `AI_POC_USER_1` crosses `1` AI credit:
```powershell
python ".\AG13_AI_Gateway_Budgets_Quotas_POC\test_ai_gateway_quotas.py" --mode quota-burst --max-requests 60 --prompt-repeat 80 --max-tokens 512
```
*(Check your Snowflake Service Consumption Table for your chosen model's AI Credits per 1M input/output tokens to estimate request count; adjust `--max-requests` or `--prompt-repeat` if `1` credit is not crossed yet.)*

**What You Will Observe:**
* Within **minutes** of crossing `1` credit, the gateway rejects new requests from `AI_POC_USER_1` with a **quota-exhausted error** (`HTTP 403` / `429`), while any in-flight request completes normally.
* The script prints:
  * `First Request UTC` and `Blocked Request UTC`
  * **`Time-to-Enforce (sec)`**
  * `Cumulative Tokens (in / out / total)`
  * `Observed Block HTTP` and exact error message.

### 8.4 Lab Test 3 — User Blast-Radius Isolation (`--mode dual-user`)
Prove that hitting a quota only isolates the runaway user—not teammates sharing the same gateway, role, and budget tag:
```powershell
python ".\AG13_AI_Gateway_Budgets_Quotas_POC\test_ai_gateway_quotas.py" --mode dual-user
```
**Expected Output:**
* `User 1 Blocked by Quota : True`
* `User 2 Allowed          : True (HTTP 200)`

---

## 9. Step 7 — Verify Cost Attribution, Self-Service Status & Budget Thresholds

Run **Phase 4** queries in Snowsight and cross-check the Snowsight UI:

### 9.1 End-User Self-Service View (`MY_BUDGET_SUMMARY`)
Log in to Snowsight as `AI_POC_USER_1` (or execute as `AI_POC_USER_1`) and run:
```sql
SELECT * FROM TABLE(SNOWFLAKE.LOCAL.MY_BUDGET_SUMMARY());
```
* **Verify:** `CYCLE = 'DAILY'`, `PER_USER_LIMIT = 1`, `USAGE >= 1`, `PERCENT_CONSUMED >= 100`, `END_TIME` (next `00:00 UTC`), and `STATUS = 'BLOCKED'`.
* Also verify `AI_POC_USER_1`'s email inbox received the threshold/block notification email.

### 9.2 Admin Active Blocks & Block History
1. **Immediate SQL check:**
   ```sql
   CALL HORIZON_POC_DB.AI_FINOPS.AI_GATEWAY_USER_QUOTA!GET_ACTIVE_BLOCKS_V2();
   ```
2. **Snowsight UI:** Go to **Admin** » **Cost management** » **Budgets** » click **`AI_GATEWAY_USER_QUOTA`** → confirm `AI_POC_USER_1` shows as **`BLOCKED`** while `AI_POC_USER_2` remains active.
3. **Historical audit & telemetry** *(note: `ACCOUNT_USAGE` views have standard Snowflake loading latency)*:
   * `SNOWFLAKE.ACCOUNT_USAGE.QUOTA_ACCESS_BLOCK_HISTORY` (`ACTION = 'BLOCKED'`, `CREDITS`, `BLOCKED_UNTIL`)
   * `SNOWFLAKE.TELEMETRY.EVENTS WHERE SCOPE['name']::STRING = 'snow.cost.quota'`

### 9.3 Usage & FinOps Cost Attribution (`FINOPS_MONITOR_ROLE`)
Switch role to `FINOPS_MONITOR_ROLE` and run **Phase 4.4**:
* `SNOWFLAKE.ACCOUNT_USAGE.AI_GATEWAY_USAGE_HISTORY`: per-request `REQUEST_ID`, `USER_ID`, `OPERATION_DETAILS` (token counts per model), `CREDITS`, and `CREDITS_GRANULAR`.
* `SNOWFLAKE.ACCOUNT_USAGE.USER_AI_USAGE_HISTORY`: hourly AI credit totals per `USER_NAME` and `ENTITY_NAME`.
* Verify `FINOPS_MONITOR_ROLE` can inspect usage/traces but **cannot** invoke AI Gateway inference (no `USAGE` privilege).

### 9.4 Shared Resource Budget Threshold & Custom Action
Once the hourly `TIER_1H` evaluation completes (~1 hour after crossing `1` credit = `50%` of the `2`-credit budget):
1. Check **`HORIZON_POC_DB.AI_FINOPS.FINOPS_BUDGET_ALERTS`** — confirm `LOG_AND_MITIGATE_BUDGET_BREACH` wrote a row with `THRESHOLD_TYPE = 'ACTUAL'`, `THRESHOLD_PCT = 50`.
2. Check your verified FinOps email inbox for the budget threshold alert.
3. Inspect budget measurements via SQL (`CALL ...!GET_SPENDING_HISTORY();`, `CALL ...!GET_MEASUREMENT_TABLE();`, `CALL ...!GET_CUSTOM_ACTIONS();`) and in **Admin** » **Cost management** » **Budgets** » **`AI_GATEWAY_TEAM_BUDGET`**.
4. *(Optional Circuit-Breaker Test):* To observe hard team-wide lockdown via Budget Custom Action, pass `TRUE` as the 4th argument in `ARRAY_CONSTRUCT(...)` so `LOG_AND_MITIGATE_BUDGET_BREACH` executes `REVOKE USAGE ON AI GATEWAY SNOWFLAKE FROM ROLE AI_GATEWAY_DEMO_ROLE;`.

---

## 10. Step 8 — User Unblock Recovery, Cost Hygiene & Cleanup

### 10.1 How Blocked Users Recover
Blocks lift automatically at the **UTC boundary** (`00:00 UTC` daily, Monday `00:00 UTC` weekly, 1st of month `00:00 UTC` monthly), **OR** an admin can unblock immediately:

1. **Apply a Temporary Per-User Override (Phase 5.1):**
   ```sql
   CALL HORIZON_POC_DB.AI_FINOPS.AI_GATEWAY_USER_QUOTA!SET_USER_QUOTA_OVERRIDE(
       ['AI_POC_USER_1'],
       'DAILY',
       5,
       DATEADD('day', 7, CURRENT_DATE())
   );
   ```
2. **Measure Unblock Latency in Python:**
   ```powershell
   python ".\AG13_AI_Gateway_Budgets_Quotas_POC\test_ai_gateway_quotas.py" --mode recovery
   ```
   Record **`Time-to-Unblock (sec)`** once `HTTP 200` resumes.
   *(Alternative: `CALL ...!SET_BLOCK_ENFORCEMENT_ENABLED(FALSE, FALSE);` unblocks all users within ~5–10 minutes.)*

### 10.2 Mandatory Post-Lab Cost Hygiene (Phase 5.3)
Always revert the budget back from `TIER_1H` to `TIER_6H` after your lab/demo so the **12× budget evaluation compute cost** stops immediately:
```sql
CALL HORIZON_POC_DB.AI_FINOPS.AI_GATEWAY_TEAM_BUDGET!SET_REFRESH_TIER('TIER_6H');
```

### 10.3 Optional Full Cleanup (Phase 5.5)
Uncomment and run Phase 5.5 in [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) to drop the test quota, budget, users, roles, network policy, notification integration, and `HORIZON_POC_DB.AI_FINOPS` schema.

---

## 11. Troubleshooting Reference & Role Takeaways

| Symptom / Error | Root Cause | Resolution |
|---|---|---|
| **`INVALID_LIMIT` when setting quota/budget limit** | Decimals (`0.5`), `0`, or negative numbers are not allowed | Use whole integers **`>= 1`** (e.g., `1` credit daily quota, `2` credits monthly budget). |
| **Quota blocked other users unexpectedly** | `SET_QUOTA_USER_SCOPE` was skipped (defaults to `ALL_USERS`) | Always run `SET_QUOTA_USER_SCOPE` targeting a specific role/tag and excluding `ACCOUNTADMIN`. |
| **HTTP `401` / `Network policy is required`** | PAT user lacks a Network Policy or your public IPv4 changed | Check `SELECT CURRENT_IP_ADDRESS();` and update `AI_GATEWAY_POC_NET_RULE`. |
| **HTTP `403` / model not authorized** | Missing `SNOWFLAKE.CORTEX_USER` or model allowlist / region limit | Verify `GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER`, `CORTEX_MODELS_ALLOWLIST`, and `CORTEX_ENABLED_CROSS_REGION`. |
| **Claude model fails on `/v1/chat/completions`** | Claude models use the Anthropic Messages specification | Re-run Python harness with `--api-style messages --model <claude-model>`. |
| **Custom Action SP did not run or no email arrived** | Missing `USAGE` grants to `APPLICATION SNOWFLAKE` or unverified email | Run `GRANT USAGE ... TO APPLICATION SNOWFLAKE` on DB, Schema, Proc, and Integration; verify email in **Settings** » **Profile**. |
| **`ACCOUNT_USAGE` views appear empty right after burst** | `ACCOUNT_USAGE` views have standard data-loading latency | Use `AGENT_TRACE_TABLE('SNOWFLAKE')`, `MY_BUDGET_SUMMARY()`, and `GET_ACTIVE_BLOCKS_V2()` for immediate checks. |

### Role-Based Takeaways
* **Platform Admins:** Enforce `USAGE` vs `MONITOR` separation on `AI GATEWAY SNOWFLAKE`, lock down `PUBLIC` grants, and scope quotas safely via roles/tags.
* **FinOps Engineers:** Pair aggregate tagged budgets (showback, forecasting, custom escalation) with per-user quotas (hard individual circuit-breakers and UTC resets), and keep steady-state budgets on `TIER_6H`.
* **AI Developers:** Route OpenAI/Anthropic SDK traffic through `/api/v2/aigateways/SNOWFLAKE`, verify spans in **AI Gateway » Observability**, check personal limits via `MY_BUDGET_SUMMARY()`, and handle quota errors gracefully.
