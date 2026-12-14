# Apache Airflow + Snowflake External Lineage (OpenLineage) — End-to-End Implementation Guide

**POC / Roadmap Mapping:** `HC-05` (External lineage via OpenLineage) & `PG-03` (Lineage lab walkthrough)  
**Target Snowflake Account:** `<YOUR_ACCOUNT_IDENTIFIER>` (`https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com`) — AWS, **Enterprise Edition**  
**Official Reference:** [Snowflake External Lineage — Configure Airflow](https://docs.snowflake.com/en/user-guide/external-lineage#label-external-lineage-configure-airflow)  

> **Security Rule:** Never hardcode or commit Programmatic Access Tokens (PATs), RSA private keys, or passwords into scripts or Git repositories. Use placeholders (`<YOUR_PAT_TOKEN_SECRET>`) or environment variables.

---

## Table of Contents
1. [Architecture & Core Concepts (Airflow for Beginners)](#1-architecture--core-concepts-airflow-for-beginners)
2. [Phase 1 — Snowflake Preparation (SQL Setup & PAT Token)](#2-phase-1--snowflake-preparation-sql-setup--pat-token)
3. [Phase 2 — 2-Minute Smoke Test from Windows (Before Installing Airflow)](#3-phase-2--2-minute-smoke-test-from-windows-before-installing-airflow)
4. [Phase 3 — Install & Start Apache Airflow on Windows (WSL2 or Docker)](#4-phase-3--install--start-apache-airflow-on-windows-wsl2-or-docker)
5. [Phase 4 — Configure OpenLineage & Snowflake Connection in Airflow](#5-phase-4--configure-openlineage--snowflake-connection-in-airflow)
6. [Phase 5 — Create & Run the End-to-End Airflow Lineage DAG](#6-phase-5--create--run-the-end-to-end-airflow-lineage-dag)
7. [Phase 6 — Verify Lineage in Snowsight, SQL (`GET_LINEAGE`), and REST API](#7-phase-6--verify-lineage-in-snowsight-sql-get_lineage-and-rest-api)
8. [Phase 7 — Cleanup (`DELETE`) & Troubleshooting Reference](#8-phase-7--cleanup-delete--troubleshooting-reference)

---

## 1. Architecture & Core Concepts (Airflow for Beginners)

### How Airflow Works (4 Building Blocks)
* **DAG (Directed Acyclic Graph):** A Python script inside a `dags/` folder describing your pipeline and task order (e.g., `extract >> stage >> transform >> publish`).
* **Task / Operator:** One unit of work inside a DAG:
  * `PythonOperator`: Runs a Python function.
  * `SQLExecuteQueryOperator`: Executes SQL in Snowflake via an Airflow **Connection** (`snowflake_default`).
* **Webserver & Scheduler (`airflow standalone`):** The Scheduler runs DAG tasks; the Webserver provides the UI at `http://localhost:8080` to unpause DAGs, trigger runs, and view logs.
* **OpenLineage Provider (`apache-airflow-providers-openlineage`):** A background listener built for Airflow 2.7+. It automatically intercepts task runs, extracts `inputs`/`outputs` (from SQL hooks or task `inlets`/`outlets`), and sends OpenLineage HTTP JSON events to Snowflake—without putting REST calls inside your DAG business logic.

### End-to-End Flow You Will Build
```text
[Postgres External Table] ──(Task 1: inlets/outlets)──► [S3 Parquet File]
                                                               │
                                                  (Task 2: inlets/outlets)
                                                               ▼
[Power BI Dashboard] ◄──(Task 4: inlets/outlets)── [CURATED_ORDERS] ◄──(Task 3: SQLExecuteQueryOperator / Auto SQL Lineage)── [RAW_ORDERS]
```
* **Tasks 1, 2, 4** demonstrate **External ↔ External** and **External ↔ Snowflake** lineage using explicit OpenLineage `Dataset` `inlets`/`outlets`.
* **Task 3** demonstrates **native SQL parsing** via `SQLExecuteQueryOperator` + `SnowflakeHook` inside `<YOUR_ACCOUNT_IDENTIFIER>`.

---

## 2. Phase 1 — Snowflake Preparation (SQL Setup & PAT Token)

### Step 1.1 — Database, Role, Grants & Service User
Run the following in a **Snowsight SQL Worksheet** as `ACCOUNTADMIN`:

```sql
USE ROLE ACCOUNTADMIN;

-- 1. Create sample database, schema & tables
CREATE DATABASE IF NOT EXISTS HORIZON_POC_DB;
CREATE SCHEMA IF NOT EXISTS HORIZON_POC_DB.LINEAGE_DEMO;

CREATE TABLE IF NOT EXISTS HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS (
    ORDER_ID INT,
    CUSTOMER_NAME STRING,
    AMOUNT NUMBER(10,2)
);

CREATE TABLE IF NOT EXISTS HORIZON_POC_DB.LINEAGE_DEMO.CURATED_ORDERS (
    ORDER_ID INT,
    CUSTOMER_NAME STRING,
    AMOUNT NUMBER(10,2)
);

-- Seed sample row so Task 3 SQL transformation moves real data
INSERT INTO HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS (ORDER_ID, CUSTOMER_NAME, AMOUNT)
SELECT 101, 'Acme Corp', 2500.00
WHERE NOT EXISTS (SELECT 1 FROM HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS WHERE ORDER_ID = 101);

-- 2. Create dedicated role & grant External Lineage + object privileges
CREATE ROLE IF NOT EXISTS AIRFLOW_LINEAGE_ROLE;
GRANT INGEST LINEAGE ON ACCOUNT TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT VIEW LINEAGE ON ACCOUNT TO ROLE AIRFLOW_LINEAGE_ROLE;
-- Optional (only if you also want this role to delete test edges):
GRANT DELETE LINEAGE ON ACCOUNT TO ROLE AIRFLOW_LINEAGE_ROLE;

-- Required: role must resolve EVERY Snowflake object in inputs/outputs (including future tables)
GRANT USAGE ON DATABASE HORIZON_POC_DB TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT USAGE ON SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT SELECT ON ALL TABLES IN SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT SELECT ON FUTURE TABLES IN SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;

-- Required if Airflow executes SQL in Snowflake via SQLExecuteQueryOperator
GRANT USAGE ON WAREHOUSE COMPUTE_WH TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT CREATE TABLE ON SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;
GRANT INSERT, UPDATE, DELETE ON FUTURE TABLES IN SCHEMA HORIZON_POC_DB.LINEAGE_DEMO TO ROLE AIRFLOW_LINEAGE_ROLE;

-- 3. Create service user with MANDATORY DEFAULT_ROLE
CREATE USER IF NOT EXISTS AIRFLOW_SVC_USER
    TYPE = SERVICE
    DEFAULT_ROLE = AIRFLOW_LINEAGE_ROLE;

GRANT ROLE AIRFLOW_LINEAGE_ROLE TO USER AIRFLOW_SVC_USER;

-- 4. Verify
SHOW GRANTS TO ROLE AIRFLOW_LINEAGE_ROLE;
DESC USER AIRFLOW_SVC_USER;
```

> **Why `DEFAULT_ROLE` & `FUTURE TABLES` matter:**
> * Snowflake resolves referenced objects in OpenLineage payloads using the authenticating user's **`DEFAULT_ROLE`** only—secondary granted roles are not used.
> * If a table is later replaced with `CREATE OR REPLACE TABLE` (without `COPY GRANTS`), direct grants are lost and Snowflake rejects the entire OpenLineage event with HTTP `400` (error `394919`). Granting `ON FUTURE TABLES` prevents this.

### Step 1.2 — Attach Network Policy & Generate a Programmatic Access Token (PAT)
Because `AIRFLOW_SVC_USER` is `TYPE = SERVICE`, Snowflake requires an active **Network Policy** on the user before a PAT can authenticate.

1. Check your current public IPv4 address in Snowsight:
   ```sql
   SELECT CURRENT_IP_ADDRESS();
   ```
   *(If `CURRENT_IP_ADDRESS()` returns empty because you are on IPv6, run `SELECT SYS_CONTEXT('SNOWFLAKE$SESSION', 'IP_ADDRESS_V6');` or look up your IPv4 address via `curl.exe -s https://api.ipify.org` in PowerShell.)*

2. Create the Network Rule (`MODE = INGRESS`), attach the Network Policy, and generate the PAT:
   ```sql
   USE ROLE ACCOUNTADMIN;

   -- Replace <YOUR_PUBLIC_IP> with the IPv4 returned above (e.g., '203.0.113.45/32')
   CREATE OR REPLACE NETWORK RULE HORIZON_POC_DB.LINEAGE_DEMO.AIRFLOW_POC_NET_RULE
     TYPE = IPV4
     MODE = INGRESS
     VALUE_LIST = ('<YOUR_PUBLIC_IP>/32');

   CREATE OR REPLACE NETWORK POLICY AIRFLOW_POC_NET_POLICY
     ALLOWED_NETWORK_RULE_LIST = ('HORIZON_POC_DB.LINEAGE_DEMO.AIRFLOW_POC_NET_RULE');

   ALTER USER AIRFLOW_SVC_USER
     SET NETWORK_POLICY = AIRFLOW_POC_NET_POLICY;

   ALTER USER AIRFLOW_SVC_USER
     ADD PROGRAMMATIC ACCESS TOKEN airflow_openlineage_pat
     ROLE_RESTRICTION = 'AIRFLOW_LINEAGE_ROLE'
     DAYS_TO_EXPIRY = 30
     COMMENT = 'OpenLineage Airflow POC';
   ```
   > **Save `token_secret` immediately!** Snowflake displays the PAT secret only once in the query result. Store it safely for the next steps.

---

## 3. Phase 2 — 2-Minute Smoke Test from Windows (Before Installing Airflow)

Before installing Airflow, verify your `<YOUR_ACCOUNT_IDENTIFIER>` endpoint, network policy, `DEFAULT_ROLE`, and PAT directly from Windows Python 3.13 (zero extra pip packages required).

Save the script below as `test_external_lineage.py` (or run from PowerShell) and set your PAT in an environment variable:

```powershell
$env:SNOWFLAKE_PAT = "<YOUR_PAT_TOKEN_SECRET>"
```

```python
# test_external_lineage.py — Pure Python 3 stdlib smoke test for Snowflake External Lineage
import json
import os
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

ACCOUNT_ID = "<YOUR_ACCOUNT_IDENTIFIER>"
URL = f"https://{ACCOUNT_ID}.snowflakecomputing.com/api/v2/lineage/external-lineage"
TOKEN = os.environ.get("SNOWFLAKE_PAT")
if not TOKEN:
    raise SystemExit("Set $env:SNOWFLAKE_PAT before running this script.")

payload = {
    "eventType": "COMPLETE",
    "eventTime": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    "producer": "https://github.com/OpenLineage/OpenLineage/blob/v1-0-0/client",
    "schemaURL": "https://openlineage.io/spec/1-0-0/OpenLineage.json",
    "job": {
        "namespace": "airflow-horizon-poc",
        "name": "smoke_test.postgres_to_snowflake_raw",
    },
    "run": {"runId": str(uuid.uuid4())},
    "inputs": [
        {
            "namespace": "postgres://neon-prod.example.com:5432",
            "name": "app_db.public.orders",
            "facets": {"datasetType": {"datasetType": "TABLE"}},
        }
    ],
    "outputs": [
        {
            "namespace": f"snowflake://{ACCOUNT_ID}",
            "name": "HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS",
            "facets": {
                "columnLineage": {
                    "fields": {
                        "ORDER_ID": {
                            "inputFields": [
                                {
                                    "namespace": "postgres://neon-prod.example.com:5432",
                                    "name": "app_db.public.orders",
                                    "field": "id",
                                }
                            ]
                        },
                        "AMOUNT": {
                            "inputFields": [
                                {
                                    "namespace": "postgres://neon-prod.example.com:5432",
                                    "name": "app_db.public.orders",
                                    "field": "total_amount",
                                }
                            ]
                        },
                    }
                }
            },
        }
    ],
}

req = urllib.request.Request(
    URL,
    data=json.dumps(payload).encode("utf-8"),
    method="POST",
    headers={
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": f"Bearer {TOKEN}",
        "X-Snowflake-Authorization-Token-Type": "PROGRAMMATIC_ACCESS_TOKEN",
        "User-Agent": "horizon-airflow-poc/1.0",
    },
)

try:
    with urllib.request.urlopen(req, timeout=30) as resp:
        print("SUCCESS! HTTP Status:", resp.status)
        print("Response:", resp.read().decode("utf-8"))
except urllib.error.HTTPError as e:
    print("FAILED! HTTP Status:", e.code)
    print("Response Body:", e.read().decode("utf-8", errors="replace"))
```

Run it in PowerShell:
```powershell
python test_external_lineage.py
```
* **Expected Result:** HTTP `200` (or `202`), and within seconds `app_db.public.orders` appears upstream of `HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS` in Snowsight!

---

## 4. Phase 3 — Install & Start Apache Airflow on Windows (WSL2 or Docker)

> **Important Windows Rule:** Apache Airflow requires Linux/POSIX libraries and **does not run natively in Windows PowerShell**. Choose **either** Path A (WSL2 Ubuntu) **or** Path B (Docker Desktop).

Create a working folder on Windows first, e.g.:
```powershell
mkdir "D:\airflow-horizon-poc\dags"
mkdir "D:\airflow-horizon-poc\config"
```

---

### Path A: Run Airflow via WSL2 Ubuntu (No Docker Install Required)

1. **Check / Install Ubuntu in Windows PowerShell (outside restricted sandboxes):**
   ```powershell
   wsl -l -v
   # If no Ubuntu distro is installed yet, run:
   # wsl --install -d Ubuntu
   ```
2. **Open the Ubuntu terminal** (`wsl` or Windows Start Menu → *Ubuntu*) and install Python venv + Apache Airflow `2.11.2` with official constraints:
   ```bash
   sudo apt-get update && sudo apt-get install -y python3-venv python3-pip build-essential libpq-dev

   mkdir -p ~/airflow-poc
   python3 -m venv ~/airflow-poc/venv
   source ~/airflow-poc/venv/bin/activate

   AIRFLOW_VERSION=2.11.2
   PYTHON_VERSION="$(python3 --version | cut -d ' ' -f 2 | cut -d '.' -f 1-2)"
   CONSTRAINT_URL="https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"

   pip install --upgrade pip
   pip install "apache-airflow==${AIRFLOW_VERSION}" \
     apache-airflow-providers-openlineage \
     apache-airflow-providers-snowflake \
     --constraint "${CONSTRAINT_URL}"
   ```
3. **Verify your Airflow home & point it to your Windows POC folder (`/mnt/d/airflow-horizon-poc`):**
   ```bash
   export AIRFLOW_HOME=~/airflow
   export AIRFLOW__CORE__DAGS_FOLDER=/mnt/d/airflow-horizon-poc/dags
   export AIRFLOW__CORE__LOAD_EXAMPLES=False
   export AIRFLOW__OPENLINEAGE__CONFIG_PATH=/mnt/d/airflow-horizon-poc/config/openlineage.yml
   export AIRFLOW__OPENLINEAGE__NAMESPACE=airflow-horizon-poc
   ```
   *(Make sure you create `openlineage.yml` in Phase 4 before starting Airflow!)*
4. **Start Airflow (`standalone` starts Webserver + Scheduler + SQLite metadata DB in one command):**
   ```bash
   airflow standalone
   ```
   * Look for the printed username (`admin`) and auto-generated password in the terminal (also saved in `~/airflow/simple_auth_manager_passwords.json.generated` or `~/airflow/standalone_admin_password.txt`).
   * Open **`http://localhost:8080`** in your Windows browser.

---

### Path B: Run Airflow via Docker Desktop (Cleanest Team-Standard Setup)

If you have (or install) **Docker Desktop for Windows**, save this file as `D:\airflow-horizon-poc\docker-compose.yaml`:

```yaml
services:
  airflow:
    image: apache/airflow:2.11.2
    container_name: airflow_horizon_poc
    command: standalone
    ports:
      - "8080:8080"
    environment:
      AIRFLOW__CORE__LOAD_EXAMPLES: "False"
      AIRFLOW__OPENLINEAGE__CONFIG_PATH: "/opt/airflow/config/openlineage.yml"
      AIRFLOW__OPENLINEAGE__NAMESPACE: "airflow-horizon-poc"
      _PIP_ADDITIONAL_REQUIREMENTS: "apache-airflow-providers-openlineage apache-airflow-providers-snowflake"
    volumes:
      - ./dags:/opt/airflow/dags
      - ./config:/opt/airflow/config
    restart: unless-stopped
```

Start and watch logs:
```powershell
cd D:\airflow-horizon-poc
docker compose up -d
docker compose logs -f airflow
```
Wait ~1–2 minutes on first boot while packages install; copy the `admin` password printed in the logs and open **`http://localhost:8080`**.

---

## 5. Phase 4 — Configure OpenLineage & Snowflake Connection in Airflow

### Step 4.1 — Create `openlineage.yml`
Save this exact file at `D:\airflow-horizon-poc\config\openlineage.yml` *(note proper 2-space YAML indentation under `transport:`)*:

```yaml
transport:
  type: http
  url: https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com
  endpoint: /api/v2/lineage/external-lineage
  auth:
    type: api_key
    apiKey: "<YOUR_PAT_TOKEN_SECRET>"
  compression: gzip
```

> **Note on `openlineage.yml` & Authentication:**
> * `auth.type: api_key` automatically adds `Authorization: Bearer <YOUR_PAT_TOKEN_SECRET>`.
> * If your `openlineage-python` client version needs the explicit Snowflake token-type header, you can add `custom_headers` under `http` transport config:
>   ```yaml
>   transport:
>     type: http
>     url: https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com
>     endpoint: /api/v2/lineage/external-lineage
>     auth:
>       type: api_key
>       apiKey: "<YOUR_PAT_TOKEN_SECRET>"
>     custom_headers:
>       X-Snowflake-Authorization-Token-Type: PROGRAMMATIC_ACCESS_TOKEN
>     compression: gzip
>   ```
> * **Important Compatibility Check (OpenLineage v2):** Snowflake docs explicitly note *"Snowflake doesn’t support OpenLineage version 2."* Verify in your Airflow worker/task logs after your first run that `COMPLETE` events are accepted (`200`/`202`). If a newer `openlineage-python` emits a `2-0-x` schema rejected by Snowflake, pin `openlineage-python` to the v1-compatible release constrained by Airflow 2.10/2.11 (`constraints-*.txt`) or inspect the JSON payload with `transport: {type: console}` first to check `"schemaURL"`.

### Step 4.2 — Create the Airflow Snowflake Connection (`snowflake_default`)
You can add `snowflake_default` via **CLI** or the **Airflow Web UI**:

**Option A — Via CLI** *(run in WSL Ubuntu terminal, or inside Docker via `docker exec -it airflow_horizon_poc bash`)*:
```bash
airflow connections add 'snowflake_default' \
  --conn-type 'snowflake' \
  --conn-login 'AIRFLOW_SVC_USER' \
  --conn-password '<YOUR_PAT_TOKEN_SECRET>' \
  --conn-schema 'LINEAGE_DEMO' \
  --conn-extra '{"account": "<YOUR_ACCOUNT_IDENTIFIER>", "warehouse": "COMPUTE_WH", "database": "HORIZON_POC_DB", "role": "AIRFLOW_LINEAGE_ROLE", "authenticator": "programmatic_access_token"}'
```

**Option B — Via Airflow Web UI (`http://localhost:8080`)**:
1. Go to **Admin → Connections → `+` (Add a new record)**
2. Fill in:
   * **Connection Id:** `snowflake_default`
   * **Connection Type:** `Snowflake`
   * **Schema:** `LINEAGE_DEMO`
   * **Login:** `AIRFLOW_SVC_USER`
   * **Password:** `<YOUR_PAT_TOKEN_SECRET>`
   * **Extra:**
     ```json
     {
       "account": "<YOUR_ACCOUNT_IDENTIFIER>",
       "warehouse": "COMPUTE_WH",
       "database": "HORIZON_POC_DB",
       "role": "AIRFLOW_LINEAGE_ROLE",
       "authenticator": "programmatic_access_token"
     }
     ```
3. Click **Save**.

> **Why `account` must be `"<YOUR_ACCOUNT_IDENTIFIER>"` (not locator `<YOUR_ACCOUNT_LOCATOR>`):** `SnowflakeHook` derives the OpenLineage namespace from the connection `account`. Using the org-account name format keeps namespaces consistent (`snowflake://<your_account_identifier>`) and avoids disconnected lineage nodes.

---

## 6. Phase 5 — Create & Run the End-to-End Airflow Lineage DAG

Save the following DAG file as `D:\airflow-horizon-poc\dags\horizon_external_lineage_poc.py`:

```python
"""
Horizon Catalog POC (HC-05 / PG-03):
End-to-end Airflow pipeline emitting OpenLineage events to Snowflake <YOUR_ACCOUNT_IDENTIFIER>.
Demonstrates:
  1. External -> External lineage (Postgres -> S3)
  2. External -> Snowflake lineage (S3 -> RAW_ORDERS)
  3. Snowflake -> Snowflake automatic SQL lineage (RAW_ORDERS -> CURATED_ORDERS)
  4. Snowflake -> External BI lineage (CURATED_ORDERS -> Power BI)
"""
from datetime import datetime
from airflow import DAG
from airflow.operators.python import PythonOperator
from airflow.providers.common.sql.operators.sql import SQLExecuteQueryOperator
from openlineage.client.run import Dataset


def simulate_external_step(step_name: str, **context):
    print(f"Executed step: {step_name} | run_id={context['run_id']}")


with DAG(
    dag_id="horizon_external_lineage_poc",
    description="Demo pipeline sending OpenLineage events to Snowflake Horizon",
    start_date=datetime(2026, 12, 1),
    schedule=None,  # Manual trigger for POC
    catchup=False,
    tags=["horizon", "openlineage", "poc"],
) as dag:

    # 1. External -> External (Postgres -> S3)
    extract_postgres_to_s3 = PythonOperator(
        task_id="extract_postgres_to_s3",
        python_callable=simulate_external_step,
        op_kwargs={"step_name": "Extract Postgres orders table to S3 Parquet"},
        inlets=[
            Dataset(
                namespace="postgres://neon-prod.example.com:5432",
                name="app_db.public.orders",
            )
        ],
        outlets=[
            Dataset(
                namespace="s3://horizon-poc-landing",
                name="raw/orders_extract.parquet",
            )
        ],
    )

    # 2. External -> Snowflake (S3 -> RAW_ORDERS)
    load_s3_to_snowflake_raw = PythonOperator(
        task_id="load_s3_to_snowflake_raw",
        python_callable=simulate_external_step,
        op_kwargs={"step_name": "Stage S3 Parquet into Snowflake RAW_ORDERS"},
        inlets=[
            Dataset(
                namespace="s3://horizon-poc-landing",
                name="raw/orders_extract.parquet",
            )
        ],
        outlets=[
            Dataset(
                namespace="snowflake://<your_account_identifier>",
                name="HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS",
            )
        ],
    )

    # 3. Snowflake -> Snowflake (Auto-extracted by SnowflakeHook SQL parser!)
    transform_raw_to_curated = SQLExecuteQueryOperator(
        task_id="transform_raw_to_curated",
        conn_id="snowflake_default",
        sql="""
            INSERT INTO HORIZON_POC_DB.LINEAGE_DEMO.CURATED_ORDERS (ORDER_ID, CUSTOMER_NAME, AMOUNT)
            SELECT ORDER_ID, CUSTOMER_NAME, AMOUNT
            FROM HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS;
        """,
    )

    # 4. Snowflake -> External BI (CURATED_ORDERS -> Power BI)
    publish_to_bi_dashboard = PythonOperator(
        task_id="publish_to_bi_dashboard",
        python_callable=simulate_external_step,
        op_kwargs={"step_name": "Refresh Executive Orders Power BI dataset"},
        inlets=[
            Dataset(
                namespace="snowflake://<your_account_identifier>",
                name="HORIZON_POC_DB.LINEAGE_DEMO.CURATED_ORDERS",
            )
        ],
        outlets=[
            Dataset(
                namespace="powerbi://workspace-analytics",
                name="Executive_Orders_Dashboard",
            )
        ],
    )

    (
        extract_postgres_to_s3
        >> load_s3_to_snowflake_raw
        >> transform_raw_to_curated
        >> publish_to_bi_dashboard
    )
```

### Trigger & Monitor the DAG
1. Open **`http://localhost:8080`** and sign in.
2. Wait ~15–30 seconds for `horizon_external_lineage_poc` to appear in the DAG list.
3. Toggle the switch on the left to **Unpause** it, then click the **Play (`▶`) → Trigger DAG** button on the right.
4. Click into the run → watch all 4 tasks turn dark green (`success`).
5. Inspect the Airflow OpenLineage logs (Scheduler/Worker logs):
   * **Normal / Expected:** You **will** see HTTP `400` log entries when Airflow sends `START` events, because Snowflake **only accepts `COMPLETE` events** (per Snowflake documentation, this is expected and does not affect `COMPLETE` events).
   * **What to confirm:** The `COMPLETE` event submissions succeed without `401` or `394919` errors.

---

## 7. Phase 6 — Verify Lineage in Snowsight, SQL (`GET_LINEAGE`), and REST API

### 1. Snowsight Visual Graph
1. Log into Snowsight (`https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com`).
2. Navigate to **Catalog » Explorer » `HORIZON_POC_DB` » `LINEAGE_DEMO` » `CURATED_ORDERS`**.
3. Open the **Lineage** tab.
4. You should see external nodes connected end-to-end alongside your Snowflake tables:
   * Upstream: `app_db.public.orders` → `raw/orders_extract.parquet` → `RAW_ORDERS` → `CURATED_ORDERS`
   * Downstream: `CURATED_ORDERS` → `Executive_Orders_Dashboard`

### 2. SQL Verification (`SNOWFLAKE.CORE.GET_LINEAGE`)
Run in a Snowsight SQL Worksheet:

```sql
USE ROLE ACCOUNTADMIN; -- or AIRFLOW_LINEAGE_ROLE

-- Check upstream lineage anchored on the Snowflake target table
SELECT *
FROM TABLE(
    SNOWFLAKE.CORE.GET_LINEAGE(
        object_name => 'HORIZON_POC_DB.LINEAGE_DEMO.CURATED_ORDERS',
        object_domain => 'TABLE',
        direction => 'UPSTREAM',
        max_distance => 5
    )
);

-- Check downstream lineage anchored on an EXTERNAL object (Postgres source)
SELECT *
FROM TABLE(
    SNOWFLAKE.CORE.GET_LINEAGE(
        object_name => 'app_db.public.orders',
        object_domain => 'EXTERNAL',
        direction => 'DOWNSTREAM',
        max_distance => 5,
        namespace => 'postgres://neon-prod.example.com:5432'
    )
);
```
Look for `ORIGIN = 'OPEN_LINEAGE'` (vs `'NATIVE'`) in the output!

### 3. REST API Retrieval (`POST .../external-lineage:get`)
*(Note: Uses `POST`, not `GET`, and returns 1 hop per call because `maxDistance` only supports `1`.)*

```powershell
# PowerShell check for downstream edges of CURATED_ORDERS
$headers = @{
    "Content-Type" = "application/json"
    "Accept" = "application/json"
    "Authorization" = "Bearer $env:SNOWFLAKE_PAT"
    "X-Snowflake-Authorization-Token-Type" = "PROGRAMMATIC_ACCESS_TOKEN"
}
$body = '{"anchor": {"side": "SOURCE", "namespace": "snowflake://<YOUR_ACCOUNT_IDENTIFIER>", "name": "HORIZON_POC_DB.LINEAGE_DEMO.CURATED_ORDERS"}}'

Invoke-RestMethod -Method Post `
  -Uri "https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com/api/v2/lineage/external-lineage:get" `
  -Headers $headers -Body $body | ConvertTo-Json -Depth 6
```

---

## 8. Phase 7 — Cleanup (`DELETE`) & Troubleshooting Reference

### Removing Test Lineage Edges (`DELETE`)
Requires `DELETE LINEAGE ON ACCOUNT`. Query parameters are **case-sensitive**, and default `DatasetType` is `External Node` (`External%20Node`) unless you sent a custom `datasetType` facet:

```powershell
# Example: delete the smoke-test edge between Postgres and RAW_ORDERS
$deleteUrl = "https://<YOUR_ACCOUNT_IDENTIFIER>.snowflakecomputing.com/api/v2/lineage/external-lineage" +
  "?sourceNamespace=postgres://neon-prod.example.com:5432" +
  "&sourceName=app_db.public.orders" +
  "&sourceDatasetType=TABLE" +
  "&targetNamespace=snowflake://<YOUR_ACCOUNT_IDENTIFIER>" +
  "&targetName=HORIZON_POC_DB.LINEAGE_DEMO.RAW_ORDERS"

Invoke-RestMethod -Method Delete -Uri $deleteUrl -Headers @{
    "Authorization" = "Bearer $env:SNOWFLAKE_PAT"
    "X-Snowflake-Authorization-Token-Type" = "PROGRAMMATIC_ACCESS_TOKEN"
}
```

### Troubleshooting & Snowflake Product Limits Matrix

| Symptom / Error | Root Cause | Fix |
|---|---|---|
| **HTTP `400` on `START` / `FAIL` events in Airflow logs** | Snowflake only accepts `eventType: "COMPLETE"` | **Expected behavior**—ignore `START`/`FAIL` 400s and verify `COMPLETE` succeeds. |
| **HTTP `400`, Error `394919`** | One or more Snowflake objects in `inputs`/`outputs` don't exist or aren't visible to the user's `DEFAULT_ROLE` | Check object spelling (`DB.SCHEMA.TABLE`), verify `ALTER USER AIRFLOW_SVC_USER SET DEFAULT_ROLE = AIRFLOW_LINEAGE_ROLE;`, and grant `USAGE` + `SELECT` (including `ON FUTURE TABLES`). |
| **HTTP `401 Network policy is required`** | `AIRFLOW_SVC_USER` (`TYPE = SERVICE`) has no network policy or your public IP changed | Update `AIRFLOW_POC_NET_RULE` with your current IPv4 (`SELECT CURRENT_IP_ADDRESS();`). |
| **OpenLineage v2 rejection** | Snowflake explicitly does **not** support OpenLineage version 2 | Ensure the emitter sends v1-compatible events (`1-0-x` schema), or test payload locally with `transport: {type: console}` to inspect `"schemaURL"`. |
| **Lineage disappeared after `CREATE OR REPLACE TABLE`** | Target Snowflake tables & OpenLineage `Snowflake → Snowflake` edges track by **internal object ID**, not name; also direct grants drop without `COPY GRANTS` | Re-run the Airflow DAG to emit a new `COMPLETE` event, and use `ON FUTURE TABLES` grants. |
| **Airflow external nodes don't link to Horizon Postgres/dbt Connector tables** | Snowflake OpenLineage API nodes do not auto-merge with `SNOWFLAKE_CONNECTOR` metadata | Expected product limitation—reconcile namespaces in your unified metadata model (`HC-07`). |
| **Payload / Account Quota Errors** | Single event > `15,000` edges (`inputs × outputs`), FQN > `1,000` chars, or account > `20,000` external lineage edges (retention: `1 year`) | Split large multi-table events or `DELETE` stale test edges. |
