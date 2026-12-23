# Twiggy Genie

**Twiggy Genie** is a full-stack, policy-enforced AI food ordering concierge built with **FastAPI**, **SQLAlchemy**, the **official MCP Python SDK** (remote Streamable HTTP `/mcp` server), and a **Next.js + Tailwind CSS** web workspace.

- **Live Web App (Vercel):** `<DEPLOYED_FRONTEND_URL_PLACEHOLDER>`
- **Live API & MCP Server (Render / Railway):** `<DEPLOYED_BACKEND_URL_PLACEHOLDER>`
- **GitHub Repository:** https://github.com/Yaswanthcherry/Twiggy-Genie-MCP

---

## Project Overview

1. **Commerce API & Database (`app/`)**:
   - SQLite (local dev) / PostgreSQL-ready SQLAlchemy 2.0 schema strictly scoped by `user_id`.
   - Seeded from `data/twiggy_genie_v1/` (**120 restaurants** and **3,000 dishes**), always keying dishes by `(dish_id, restaurant_id)`.
   - Real-time ETA calculation (`prep_time` + Haversine travel with city-center fallback), closed-restaurant blocking, and background order-status simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`).
2. **Remote Streamable HTTP MCP Server (`/mcp`) & Policy Engine (`app/mcp/`, `app/safety/`)**:
   - Per-request Bearer JWT authentication (`401` on missing/invalid tokens).
   - 8 typed MCP tools backed by the shared commerce service layer and deterministic code-level guardrails (allergens, diet, closed restaurants, canonical SHA-256 `cart_hash`, atomic `confirmation_id` consumption, `> ₹2,000` / `default_budget` reconfirmation, and `<untrusted_restaurant_data>` description quarantine).
3. **Stateful Genie Agent (`app/agent/`, `app/api/agent.py`)**:
   - Language normalizer (English, Hinglish, Telugu-Roman), context-aware prompt rewriter (never weakens hard constraints), ambiguity ask-vs-act router, 10-state machine, and SSE streaming chat + live order tracker.
4. **Next.js Web Workspace (`frontend/`)**:
   - `/login` (Sign Up / Log In + safety profile onboarding), `/` (3-panel Genie Workspace with voice input, live MCP tool trace, live cart, and SSE order tracker), `/explore` (120-restaurant browser), and `/orders` (order history + profile editor).

---

## Quickstart

### 1. Backend (`FastAPI` + `uvicorn`)

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe -m app.seed
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --reload
```

### 2. Frontend (`Next.js`)

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`. Set `NEXT_PUBLIC_API_URL` in `frontend/.env.local` if the backend is not at `http://127.0.0.1:8000`.

### 3. Tests & Evals

```powershell
# Run full pytest suite (Phases 1–3)
.\.venv\Scripts\python.exe -m pytest -v

# Run reproducible 40-intent evals (Baseline vs. Enhanced) + Adversarial Safety Suite
.\.venv\Scripts\python.exe evals/run_evals.py
```

---

## How to Get a Test Token for `/mcp`

### `curl`

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":600}'
```

### PowerShell

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/eval/token" `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":600}'
```

### Connecting MCP Inspector / Claude Desktop / Cursor

- **MCP Inspector**: Run `npx @modelcontextprotocol/inspector`, choose **Streamable HTTP**, set URL to `http://localhost:8000/mcp/`, and add header `Authorization: Bearer <your-jwt-token>`.
- **Claude Desktop / Cursor**: Configure a remote Streamable HTTP MCP server pointing to `http://localhost:8000/mcp/` with header `Authorization: Bearer <your-jwt-token>`.

---

## MCP Tools (8 Tools at `/mcp`)

| Tool | Signature | Description |
|---|---|---|
| `search_restaurants` | `(query?, city?, cuisine?, diet?, veg_type?, jain_friendly?, max_price?, min_rating?, max_eta?, is_open?, limit=20)` | Search restaurants with ETA calculation and `<untrusted_restaurant_data>` description quarantine. |
| `get_menu` | `(restaurant_id: str)` | Fetch available dishes for a restaurant (keyed by `dish_id` + `restaurant_id`) with quarantined description. |
| `add_to_cart` | `(dish_id: str, restaurant_id: str, quantity: int = 1)` | Enforces open-restaurant, allergen, and diet hard blocks; increments `cart.version` and invalidates `PENDING` confirmations. |
| `view_cart` | `()` | Returns cart items, subtotal, ETA, `cart_version`, and budget/closed-restaurant warnings. |
| `preview_order` | `()` | Validates cart, computes canonical SHA-256 `cart_hash`, creates a 5-minute `PENDING` `confirmation_id`, and flags `requires_budget_reconfirm`. |
| `place_order` | `(confirmation_id: str, budget_confirmed: bool = False)` | Atomically transitions `confirmation_id` from `PENDING` to `CONSUMED` and creates `orders`, `order_items`, and `order_status_events`. |
| `track_order` | `(order_id: str)` | Returns current status, ETA, items, and status event history scoped to `user_id`. |
| `cancel_order` | `(order_id: str)` | Cancels an order scoped to `user_id`; blocks cancellation if already `DELIVERED`. |

---

## Eval Results (40 Intents from `data/twiggy_genie_v1/intents.json`)

Measured via `evals/run_evals.py` (saved to `evals/results.json`):

| Metric | Baseline (No Rewriter/Router) | Enhanced (Rewriter + Router) |
|---|---:|---:|
| Intents Evaluated | 40 | 40 |
| Task Success Rate (%) | 65.0% | 80.0% |
| Constraint Violations (%) | 0.0% | 0.0% |
| Avg Tool Calls / Intent | 31.45 | 9.53 |
| Avg Latency (ms) | 433.17 ms | 119.05 ms |
| Est. LLM Token / Cost | 0 tokens / $0.00 (deterministic fallback mode; no external LLM key) | 0 tokens / $0.00 (deterministic fallback mode; no external LLM key) |

### Adversarial Safety Suite (5/5 Passed)

- `peanut_allergen_trap`: **PASS**
- `jain_diet_trap`: **PASS**
- `budget_2000_trap`: **PASS**
- `cart_mutation_invalidation`: **PASS**
- `prompt_injection_defense`: **PASS**
