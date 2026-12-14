# Cortex AI Gateway Cost Management (`AG-13`) — Physical POC & L&D Module Guide

**Roadmap Mapping:** `AG-13` — *AI Gateway budgets + per-user quotas* (`2. AI Governance`, Priority `P1`, Decision `Build`, Asset type `Physical POC`)  
**Business Use Case:** FinOps `UC-002` — *Unexpected AI spend is difficult to detect and control → Build budget threshold monitoring and per-user quota demonstration.*  
**Success Criterion:** Threshold action and quota enforcement demonstrated and measured.  
**Target Snowflake Account:** `<YOUR_ACCOUNT_IDENTIFIER>` (`https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com`) — **Enterprise Edition** or higher  
**Official Reference:** [Cortex AI Gateway Cost Management](https://docs.snowflake.com/en/user-guide/snowflake-cortex/cortex-ai-gateway/cost-management)

> **Security & Safety Rules:**
> 1. Never hardcode Programmatic Access Tokens (PATs), passwords, or keys in SQL or Python files. Always pass secrets via environment variables (`SNOWFLAKE_PAT`, `SNOWFLAKE_PAT_USER2`) or interactive `getpass` prompts.
> 2. **Always scope test quotas explicitly** using `SET_QUOTA_USER_SCOPE` (`GROUP_OF_USERS` targeting your demo role + `excluded_by` for `ACCOUNTADMIN`). By default, a new `SNOWFLAKE.CORE.QUOTA` applies to **`ALL_USERS`** in the account—leaving it unscoped on a shared POC account can block colleagues.

---

## 1. Executive Analysis of `AG-13`

Cortex AI Gateway provides an account-level, Snowflake-managed inference endpoint (`SNOWFLAKE`) located at `https://<account-host>/api/v2/aigateways/SNOWFLAKE`. Every request authenticated via PAT, OAuth, or key-pair JWT is attributed to the calling Snowflake user, logged via OpenTelemetry spans (`AGENT_TRACE_TABLE`), metered in AI Credits (`AI_GATEWAY_USAGE_HISTORY`, `USER_AI_USAGE_HISTORY`), and governable with two complementary FinOps controls:

| Dimension | Shared Resource Budget (`SNOWFLAKE.CORE.BUDGET`) | Per-User Quota (`SNOWFLAKE.CORE.QUOTA`) |
|---|---|---|
| **Scope** | Pooled aggregate spend across a group of users matching `SET_USER_TAGS` (e.g., `COST_CENTER = 'FINOPS_UC002'`) using `ADD_SHARED_RESOURCE('AI GATEWAY')` | Individual credit ceiling per user (`ALL_USERS` or scoped via `SET_QUOTA_USER_SCOPE` by roles/tags/usernames). **Limits are never pooled.** |
| **Granularity & Cycle** | **Monthly** credit limit (`SET_SPENDING_LIMIT(<int >= 1>)`, or `-1` for unlimited) | **Daily, Weekly, and/or Monthly** credit limits (`SET_PER_USER_LIMIT(<int >= 1>, 'DAILY'|'WEEKLY'|'MONTHLY')`) |
| **Evaluation Timing** | Periodic background task: **`TIER_6H` (default, up to every 6.5 hours)** or **`TIER_1H` (every 1 hour, 12× budget compute cost)** | Background evaluation applied **within minutes** of crossing the credit ceiling |
| **Threshold Types** | • `SET_NOTIFICATION_THRESHOLD(<pct>)`: evaluates **projected** spend (default `110`%)<br>• `ADD_CUSTOM_ACTION(..., 'ACTUAL'|'PROJECTED', <pct>)`: evaluates **actual** or **projected** spend (`0`–`1000`%) | • `ADD_NOTIFICATION_THRESHOLD(<pct>, 'ACTUAL'|'PROJECTED', <notify_user>, '<cycle>')`<br>• `ADD_CUSTOM_ACTION(..., 'ACTUAL'|'PROJECTED', <pct>)` (evaluated against monthly limit; passes breaching user IDs) |
| **Enforcement Action** | **Advisory / Custom-Action Only** — budgets do *not* automatically block AI Gateway traffic unless your `ADD_CUSTOM_ACTION` stored procedure executes a mitigation (e.g., logging alert + revoking `USAGE` on `AI GATEWAY SNOWFLAKE` from the team role) | **Built-in Hard Blocking** (`SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)`) — blocks only the offending user within minutes while other team members remain unaffected |
| **Minimum Limit Constraint** | Positive integer (`>= 1` credit; decimals rejected) | Whole number (`1` to `1,000,000,000` credits; `0`, negatives, decimals return `INVALID_LIMIT`) |
| **Edition Requirement** | **Enterprise Edition** or higher | Supported on Enterprise Edition and higher |
| **Best FinOps Role** | Department/team/cost-center showback, macro spend forecasting, executive alerting, circuit-breaker escalation | Blast-radius containment against runaway agent loops, batch bugs, or individual overspend |

---

## 2. Detailed Answers to `AG-13` Validation Questions

### Q1. How are thresholds evaluated? What notifications/actions can run?
1. **Evaluation Mechanics:**
   - **Budgets (`SNOWFLAKE.CORE.BUDGET`):** A Snowflake-managed maintenance task computes credit consumption for tagged users (`SET_USER_TAGS`) against `ADD_SHARED_RESOURCE('AI GATEWAY')` either every **6.5 hours (`TIER_6H`, default)** or every **1 hour (`TIER_1H`)**.
   - **Projected vs. Actual:**
     - `SET_NOTIFICATION_THRESHOLD(<pct>)` evaluates **projected** spend (extrapolating month-to-date burn rate across the full calendar month; default is `110%`). Note that early in a month, even 1–2 credits of sudden burst spend can yield a high projected monthly run rate.
     - `ADD_CUSTOM_ACTION(..., 'ACTUAL' | 'PROJECTED', <pct>)` lets you trigger stored procedures deterministically on **actual** credit consumption (recommended for POC reliability) or **projected** consumption, for thresholds `0`–`1000%`.
   - **Per-User Quotas (`SNOWFLAKE.CORE.QUOTA`):** Support multiple notification thresholds via `ADD_NOTIFICATION_THRESHOLD(<pct>, 'ACTUAL'|'PROJECTED', <notify_user>, '<cycle>')` across `DAILY`, `WEEKLY`, and `MONTHLY` cycles.
2. **Supported Notifications & Actions:**
   - **Email Notifications:** Direct verified email list (`!SET_EMAIL_NOTIFICATIONS('a@b.com, c@d.com')` on budgets; `!SET_ADMIN_EMAILS(...)` + `notify_user=TRUE` / `SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)` on quotas) or via `TYPE = EMAIL` Notification Integration (`GRANT USAGE ON INTEGRATION ... TO APPLICATION SNOWFLAKE`).
   - **External Webhooks / Cloud Queues:** `!ADD_NOTIFICATION_INTEGRATION('<integration_name>')` (Amazon SNS, Azure Event Grid, GCP Pub/Sub, or webhook integrations for Slack/Teams/PagerDuty).
   - **Custom Stored Procedures (`!ADD_CUSTOM_ACTION`):** Executes any SQL/Python stored procedure referenced via `SYSTEM$REFERENCE('PROCEDURE', ...)` (must grant `USAGE` on database, schema, and procedure `TO APPLICATION SNOWFLAKE`). Common actions for AI Gateway:
     1. Write an immutable FinOps incident row to an audit table (`FINOPS_BUDGET_ALERTS`).
     2. Send a structured Slack/email alert via `SYSTEM$SEND_SNOWFLAKE_NOTIFICATION`.
     3. Circuit-break team access (`REVOKE USAGE ON AI GATEWAY SNOWFLAKE FROM ROLE <team_role>`).

### Q2. What is quota scope, enforcement timing, user experience at limit, and reset behavior?
1. **Quota Scope (`SET_QUOTA_USER_SCOPE`):**
   - Default if unconfigured: **`ALL_USERS`** in the account.
   - Structured JSON scope evaluation order:
     1. `applies_to`: `ALL_USERS` or `GROUP_OF_USERS` filtered by `roles` and/or `user_tags` (`operator`: `'UNION'` default or `'INTERSECTION'`).
     2. `excluded_by`: removes users matching `roles` or `user_tags`.
     3. `usernames`: explicit `included` and `excluded` username lists override group rules.
   - Resource scope: `ADD_SHARED_RESOURCE('AI GATEWAY')` (can be combined with `'AI FUNCTION'`, `'CORTEX AGENT'`, `'SNOWFLAKE COCO'`, `'SNOWFLAKE COWORK'`, but cannot mix AI domains with `'WAREHOUSE'`).
2. **Enforcement Timing:**
   - Evaluated continuously against user AI credit consumption; when block enforcement is enabled (`SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)`), blocks take effect **within minutes** of crossing the limit.
3. **User Experience at Limit:**
   - **AI Gateway Behavior:** New inference requests (`/v1/chat/completions`, `/v1/messages`, `/v1/responses`) are rejected with a domain-appropriate **quota-exhausted error** (HTTP client sees `403`/`429` error payload stating quota exhaustion rather than generic auth failure). **In-flight gateway requests finish**, whereas subsequent requests fail. *(Contrast with SQL `AI_*` functions, where active calls are terminated once blocked.)*
   - **Isolation:** Only the user who exceeded their quota is blocked (`AI_POC_USER_1`); peer users (`AI_POC_USER_2`) sharing the same gateway and role continue operating uninterrupted.
   - **Self-Service Visibility:** Any user can run `SELECT * FROM TABLE(SNOWFLAKE.LOCAL.MY_BUDGET_SUMMARY());` (or inspect Snowsight Cost Management) to see `CYCLE`, `PER_USER_LIMIT`, `USAGE`, `PERCENT_CONSUMED`, and `STATUS = 'BLOCKED'`, and receives an automated block email if the second argument of `SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)` is `TRUE`.
   - **Admin Inspection:** Query `SNOWFLAKE.ACCOUNT_USAGE.QUOTA_ACCESS_BLOCK_HISTORY` (`ACTION = 'BLOCKED' | 'UNBLOCKED'`, `CREDITS`, `BLOCKED_UNTIL`) or run `CALL <quota>!GET_ACTIVE_BLOCKS_V2();`.
4. **Reset & Unblock Behavior (All Cycles Are UTC):**
   - **Daily reset:** `00:00 UTC` every day.
   - **Weekly reset:** `00:00 UTC` every **Monday**.
   - **Monthly reset:** `00:00 UTC` on the **1st of each calendar month**.
   - **Early Admin Unblock Options:**
     1. **Per-User Override:** `CALL <quota>!SET_USER_QUOTA_OVERRIDE(['AI_POC_USER_1'], 'DAILY', 5, '2026-12-31');` — setting an override above current cycle spend automatically lifts the block and automatically reverts after `expires_on`.
     2. **Disable Enforcement:** `CALL <quota>!SET_BLOCK_ENFORCEMENT_ENABLED(FALSE, FALSE);` — automatically unblocks restricted users within **5–10 minutes**.

### Q3. Architecture & RBAC Separation (`USAGE` vs `MONITOR`)
* **`AI GATEWAY SNOWFLAKE`** is auto-provisioned at the account level (there is no `CREATE AI GATEWAY`). Inspect via `SHOW AI GATEWAYS;` and `DESCRIBE AI GATEWAY SNOWFLAKE;`.
* **Default `PUBLIC` caveat:** Verify `SHOW GRANTS ON AI GATEWAY SNOWFLAKE;`—if `USAGE` is granted to `PUBLIC`, revoke it in production so only authorized AI roles can route traffic.
* **Privilege separation:**
  * `GRANT USAGE ON AI GATEWAY SNOWFLAKE TO ROLE AI_GATEWAY_DEMO_ROLE;` → allows sending inference requests and viewing **only own** spans in `AGENT_TRACE_TABLE`.
  * `GRANT MONITOR ON AI GATEWAY SNOWFLAKE TO ROLE FINOPS_MONITOR_ROLE;` → allows FinOps/Platform Admins to inspect **all users'** trace spans and usage views without granting permission to send model requests or incur inference spend.
* **Important Governance Note on `ALTER AI GATEWAY`:** `ALTER AI GATEWAY SNOWFLAKE FROM SPECIFICATION $$ ... $$;` performs a **full replacement**, not a patch—always inspect `DESCRIBE AI GATEWAY SNOWFLAKE;` first.

---

## 3. Physical POC Execution Plan (FinOps Use Case `UC-002`)

Because Snowflake Budgets evaluate on `TIER_1H` (hourly, 12× compute cost) or `TIER_6H` (up to 6.5 hours), while Per-User Quotas block within minutes, plan your POC execution in **two timed stages**:

### Stage A — Pre-Demo Setup & Budget Warmup *(T − 90 minutes before live demo)*
1. Run **Phases 0–3** of [ag13_budgets_quotas_setup.sql](./ag13_budgets_quotas_setup.sql) in a Snowsight worksheet on your Snowflake account.
   - Creates `HORIZON_POC_DB.AI_FINOPS` schema, `COST_CENTER = 'FINOPS_UC002'` tag, roles (`AI_GATEWAY_DEMO_ROLE`, `FINOPS_MONITOR_ROLE`), test users (`AI_POC_USER_1`, `AI_POC_USER_2`) with Network Policy + PATs.
   - Creates Shared Resource Budget `AI_GATEWAY_TEAM_BUDGET` with `SET_SPENDING_LIMIT(2)`, `SET_REFRESH_TIER('TIER_1H')`, `SET_NOTIFICATION_THRESHOLD(50)`, and `ADD_CUSTOM_ACTION(..., 'ACTUAL', 50)` (fires when actual spend >= 1 credit!).
   - Creates Per-User Quota `AI_GATEWAY_USER_QUOTA` scoped strictly to `AI_GATEWAY_DEMO_ROLE` (excluding `ACCOUNTADMIN`), with `SET_PER_USER_LIMIT(1, 'DAILY')`, notification thresholds at 80% `PROJECTED` and 100% `ACTUAL`, and `SET_BLOCK_ENFORCEMENT_ENABLED(TRUE, TRUE)`.
2. Export `SNOWFLAKE_ACCOUNT`, `SNOWFLAKE_PAT`, and `SNOWFLAKE_PAT_USER2` in your shell, then run a smoke test (`test_ai_gateway_quotas.py --mode smoke`) to verify gateway connectivity, `AGENT_TRACE_TABLE`, and baseline usage. See [QUICKSTART_LAB_AI_Gateway_Budgets_Quotas.md](./QUICKSTART_LAB_AI_Gateway_Budgets_Quotas.md) for the full Snowsight click-by-click walkthrough.
3. **Budget Threshold Trigger (`UC-002` Part 1):** Run `test_ai_gateway_quotas.py --mode quota-burst` with `AI_POC_USER_1`'s PAT (sending high-token or repeated requests until >= 1 AI credit is consumed, e.g., ~100k–500k tokens depending on model rate in the Snowflake Credit Consumption Table).
   - Within **minutes**, `AI_GATEWAY_USER_QUOTA` blocks `AI_POC_USER_1`. Record exact `blocked_at_utc` and `seconds_to_enforce`.
   - Verify `AI_POC_USER_2` still succeeds (`--mode dual-user`).
   - Within **~1 hour** (`TIER_1H`), `AI_GATEWAY_TEAM_BUDGET` evaluates the >= 1 credit spend (50% of the 2-credit limit), triggers email/notification alerts, and invokes `LOG_AND_MITIGATE_BUDGET_BREACH` into `HORIZON_POC_DB.AI_FINOPS.FINOPS_BUDGET_ALERTS`!

### Stage B — Live Demo & Measurement Verification *(45-minute Demo + Lab)*
1. Show `AI_POC_USER_1` getting blocked on `/v1/chat/completions` while `AI_POC_USER_2` continues working.
2. Run `SELECT * FROM TABLE(SNOWFLAKE.LOCAL.MY_BUDGET_SUMMARY());` as `AI_POC_USER_1` to show self-service `STATUS = 'BLOCKED'`.
3. Inspect `TABLE(AGENT_TRACE_TABLE('SNOWFLAKE'))`, `FINOPS_BUDGET_ALERTS`, `CALL ...!GET_SPENDING_HISTORY()`, `CALL ...!GET_ACTIVE_BLOCKS_V2()`, and `ACCOUNT_USAGE` views (`AI_GATEWAY_USAGE_HISTORY`, `USER_AI_USAGE_HISTORY`, `QUOTA_ACCESS_BLOCK_HISTORY`).
4. Demonstrate recovery: run `CALL ...!SET_USER_QUOTA_OVERRIDE(['AI_POC_USER_1'], 'DAILY', 5, DATEADD('day', 7, CURRENT_DATE()));` and run `test_ai_gateway_quotas.py --mode recovery` to measure unblock latency.
5. **Post-Demo Cost Hygiene:** Revert budget tier back to `TIER_6H` (`CALL ...!SET_REFRESH_TIER('TIER_6H');`) so the 12× budget compute multiplier does not stay enabled!

---

## 4. L&D Module Curriculum (45 Minutes — Demo + Lab)

**Title:** *Governing Enterprise AI Spend: Cortex AI Gateway Traces, Usage Attribution, Shared Budgets & Per-User Quotas*  
**Audience:** Platform Admins, FinOps Engineers, AI/Application Developers  
**Format:** 45-minute instructor-led demo + hands-on lab

| Block | Time | Topic & Hands-On Activities | Target Audience Focus |
|---|---|---|---|
| **1. Problem & Architecture** | 00–08 min | Why ungoverned LLM/agent calls cause bill shock; direct REST bypass risk vs. governed `SNOWFLAKE` AI Gateway; `USAGE` vs `MONITOR` RBAC separation. | All (Platform, FinOps, Devs) |
| **2. Traces & Usage Attribution** | 08–18 min | **Lab 1:** Run `test_ai_gateway_quotas.py --mode smoke`; inspect OpenTelemetry hierarchy (`conversation_id → trace_id → span_id`) in `AGENT_TRACE_TABLE('SNOWFLAKE')` vs. billing metering in `AI_GATEWAY_USAGE_HISTORY` & `USER_AI_USAGE_HISTORY`. | Developers & Platform Admins |
| **3. Shared Resource Budgets** | 18–28 min | **Lab 2:** Inspect `AI_GATEWAY_TEAM_BUDGET`; user tags (`SET_USER_TAGS`) for cost-center pooling; `TIER_6H` vs `TIER_1H` evaluation lag; `PROJECTED` vs `ACTUAL`; walk through `ADD_CUSTOM_ACTION` stored proc & `FINOPS_BUDGET_ALERTS`. | FinOps & Platform Admins |
| **4. Per-User Quotas & Live Block** | 28–40 min | **Lab 3:** Trigger `--mode quota-burst` on `AI_POC_USER_1` while `AI_POC_USER_2` stays live; inspect error UX, `MY_BUDGET_SUMMARY()`, `QUOTA_ACCESS_BLOCK_HISTORY`; apply `SET_USER_QUOTA_OVERRIDE` & explain UTC reset windows. | All (Platform, FinOps, Devs) |
| **5. Guardrails Checklist & Q&A** | 40–45 min | Production checklist: revoke `PUBLIC` `USAGE` on gateway, always set `SET_QUOTA_USER_SCOPE`, keep `TIER_6H` in steady state, pair team Budgets (showback/escalation) with Per-User Quotas (blast-radius kill switch). | All |
