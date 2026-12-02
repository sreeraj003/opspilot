# Mock company API (for local chat testing)

A pretend company, "Acme Retail India", so you can test OpsPilot's chat end to end on
your own PC. It is **not part of OpsPilot** and must never be deployed.

It gives you:

- a PostgreSQL database with realistic sales data in the `sales` schema
  (8 regions, 16 sales reps, 240 customers, 30 products, about 3,000 orders
  and 6,000 order lines from January 2025 to November 2026);
- a GET SQL API that follows OpsPilot's connector contract
  ([docs/CONNECTORS.md](../../docs/CONNECTORS.md)): `GET /api/sql/execute?sql=…`
  with an `X-API-Key` header, answering `{"success": true, "data": [...], "metadata": {...}}`;
- `opspilot-schema-import.json`, the schema in OpsPilot's import format, with
  descriptions, the 6 relationships and a glossary;
- `business-terms.json` and `load_business_terms.py`, which add 5 business terms
  (Revenue, Order count, Units sold, Region, Zone).

Only a single `SELECT` (or `WITH … SELECT`) is accepted. Queries run in a read-only
transaction as a database account that has `SELECT` permission only, so the data
cannot be changed even by mistake. The SQL is never written to the API's log.

| Table | What it holds |
| --- | --- |
| `sales.regions` | Indian states (Kerala, Karnataka, Tamil Nadu, …) and their zone (South, West, North, East) |
| `sales.sales_reps` | Sales reps and the region each covers |
| `sales.customers` | Retail, SMB and Enterprise customers, with city and region |
| `sales.products` | Products with category, brand, price and cost |
| `sales.orders` | Order header: date, status, channel, payment method, total in INR |
| `sales.order_items` | Order lines: product, quantity, price, discount, line total |

## Setup on Windows (PowerShell)

The steps assume OpsPilot's backend runs from a Python venv on port 8000 and the
web app on port 5173. The mock uses port **8090**.

### 1. Start the mock company

```powershell
cd C:\Users\Scita\Desktop\opspilot
git pull
cd dev\mock-company-api
docker compose up -d --build
```

The first start builds a small image and loads the data, which takes about a minute.
Check that it answers:

```powershell
Invoke-RestMethod -Headers @{ "X-API-Key" = "opspilot-mock-key-2026" } `
  -Uri "http://127.0.0.1:8090/api/sql/execute?sql=SELECT%20count(*)%20AS%20orders%20FROM%20sales.orders"
```

You should see `success : True` and about 3,000 orders.

### 2. Let OpsPilot's backend call it

OpsPilot refuses every connector destination that the server has not approved. Open
the `.env` file in the repository root (`C:\Users\Scita\Desktop\opspilot\.env`) and set:

```dotenv
APP_ENV=development
CONNECTOR_ALLOWED_HOSTS=127.0.0.1
CONNECTOR_ALLOWED_PRIVATE_NETWORKS=127.0.0.1/32
CONNECTOR_ALLOW_HTTP=true
```

`CONNECTOR_ENCRYPTION_KEY` must also have a value. If it is empty, generate one and
paste it in:

```powershell
python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Then stop the backend (Ctrl+C) and start it again the way you normally do, so it
reads the new settings.

> Plain `http://` and `127.0.0.1` are allowed only because `APP_ENV=development`.
> Never use these settings in production.

### 3. Register the schema

1. In OpsPilot, go to **Administration › Schemas › Register schema**.
   Name: `Acme Retail (mock)`. Database type: **PostgreSQL**. Save.
2. Open the schema, then **Import / Export**. Choose
   `dev\mock-company-api\opspilot-schema-import.json`, keep the **Merge** strategy,
   click **Validate and preview**, then **Import**. Expect 6 tables, 40 columns and 6 relationships.

### 4. Add the business terms

With your backend venv activated (or using its `python.exe`), from `dev\mock-company-api`:

```powershell
python load_business_terms.py --email <your admin email>
```

It asks for your password and creates the terms under **Administration › Business terms**.
Running it again skips terms that already exist. Business terms tell the AI what
"revenue" means (orders that were not cancelled or returned), so answers are better
with them.

### 5. Create the connector

**Administration › Connectors › New connector**:

| Field | Value |
| --- | --- |
| Connector name | `Acme Retail mock API` |
| Associated schema | `Acme Retail (mock)` |
| Base URL | `http://127.0.0.1:8090` |
| Endpoint path | `/api/sql/execute` |
| SQL parameter name | `sql` |
| Extra query parameters | none |
| Authentication | **API key**, header `X-API-Key`, key `opspilot-mock-key-2026` |
| Health check path | leave empty (the test then runs a real `SELECT 1` through the API) |
| Response format | Envelope (the default) |
| Timeouts, sizes | keep the defaults |

Save, open the connector, click **Test connection** (it should pass), then **Activate**.

### 6. Give yourself access to the data

Administrators have no data access until a data permission is granted.

1. **Administration › Permissions › Create permission**
   - Name: `View all sales data`, Key: `sales.all.view`
   - Resource type: `database_data`, Action: `view`, Effect: **Allow**
   - Allowed tables (press Enter after each):
     `sales.regions`, `sales.sales_reps`, `sales.customers`, `sales.products`,
     `sales.orders`, `sales.order_items`
   - Tick **All columns** for each table
   - Allowed operations: tick **Read individual rows** and **Aggregates only**
   - Optional: allow export and allow viewing SQL
   - Save
2. **Administration › Users ›** your user **› Direct permissions**: choose
   `View all sales data`, **Grant**.
   (Or add the permission to a role and give yourself that role.)

To try row-level security later, make a second permission with a row filter such as
`sales.regions.region_name equals Kerala` and grant it to a test user instead.

### 7. Ask questions

An AI provider must be configured and tested in **Administration › AI provider** first.
Open **Chat**, start a conversation on **Acme Retail (mock)**, and try:

1. Which regions have the highest revenue?
2. Show monthly revenue for 2026.
3. What are the top 5 products by units sold this year?
4. What is the average order value for each customer segment?
5. How many orders did each sales rep in Kerala close in 2026?

Follow-ups work too, for example "only the top 3" after question 1.

## Everyday commands

```powershell
docker compose ps                 # is it running?
docker compose logs -f api        # request log (never contains SQL)
docker compose down               # stop, keep the data
docker compose down -v            # stop and delete the data (rebuilt on next start)
```

To use a different API key: `$env:MOCK_API_KEY = "something-long"; docker compose up -d`,
then update the connector's key. To use another port: `$env:MOCK_API_PORT = "8091"`.

## If the connection test fails

| Error category | Likely cause |
| --- | --- |
| `destination_rejected` | Step 2 not done, or the backend was not restarted after editing `.env`. |
| `connection_failed` | The mock is not running (`docker compose ps`), or the port is not 8090. |
| `authentication_failed` | The API key in the connector does not match `opspilot-mock-key-2026`. |
| `encryption_unavailable` | `CONNECTOR_ENCRYPTION_KEY` is empty in `.env`. |

If OpsPilot's backend runs inside Docker instead of a venv, use
`http://host.docker.internal:8090` as the base URL, set
`CONNECTOR_ALLOWED_HOSTS=host.docker.internal`, and add the network that
`docker compose exec backend getent hosts host.docker.internal` shows
(usually `192.168.65.0/24`) to `CONNECTOR_ALLOWED_PRIVATE_NETWORKS`.
