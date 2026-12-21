# Twiggy Genie — Architecture Walkthrough

## 1. High-Level Architecture

```mermaid
flowchart LR
    U["User (Text / Voice / Hinglish / Telugu)"] --> LN["language_normalizer.py"]
    LN --> RW["rewriter.py (Hard Constraints + Soft Prefs)"]
    RW --> RT["router.py (Ask vs. Act)"]
    RT -->|Vague| CL["NEEDS_CLARIFICATION (1 Question)"]
    RT -->|Clear| ORC["orchestrator.py (10-State Machine)"]
    ORC -->|"HTTP + Bearer JWT"| MCP["/mcp Streamable HTTP Server"]
    MCP --> PE["policy_engine.py (Allergens / Diet / Hash / Budget)"]
    PE --> CS["commerce_service.py"]
    CS --> DB["SQLAlchemy DB (SQLite / PostgreSQL)"]
```

Every client—whether the Genie Web App, our internal Genie orchestrator, or an external MCP Inspector / Claude Desktop client—communicates with the same `/mcp` endpoint using a per-user Bearer JWT token. Business logic lives once in `app/services/commerce_service.py` and `app/safety/policy_engine.py`.

---

## 2. Why `confirmation_id` Lives in Code

An LLM must never be trusted to remember whether a cart changed or whether a user confirmed a high-value total. Confirmation integrity is enforced in the database and policy engine:

1. **Cart Versioning (`carts.version`) & Canonical `cart_hash`**:
   - Every cart mutation (`add_to_cart`, `PATCH`, `DELETE`, `clear_cart`) increments `carts.version` and marks any existing `PENDING` rows in `order_confirmations` as `INVALIDATED`.
   - `preview_order` computes a canonical SHA-256 `cart_hash` over `(cart_id, restaurant_id, version, sorted(items))` and stores a `PENDING` `order_confirmations` row with `expires_at = now + 5 minutes`.
2. **Budget Reconfirmation**:
   - `preview_order` sets `requires_budget_reconfirm = True` if `total_amount > ₹2,000` or `total_amount > user_profile.default_budget`.
   - `place_order` blocks execution with `BUDGET_CONFIRMATION_REQUIRED` unless `budget_confirmed=True`.
3. **Atomic Compare-and-Set (`PENDING → CONSUMED`)**:
   - Inside `place_order_service`, we execute a conditional `UPDATE order_confirmations SET status='CONSUMED' WHERE id = :cid AND user_id = :uid AND status = 'PENDING'` and verify `rowcount == 1`. Concurrent or replayed `place_order` calls fail atomically and cannot create duplicate orders.

---

## 3. How Genie Decides to Ask vs. Act

`app/agent/state.py` defines an explicit 10-state machine (`IDLE`, `INTENT_ANALYSIS`, `NEEDS_CLARIFICATION`, `DISCOVERY`, `CART_EDITING`, `PREVIEW_READY`, `AWAITING_CONFIRMATION`, `ORDER_PLACEMENT`, `ORDER_TRACKING`, `COMPLETED`).

`app/agent/router.py` evaluates normalized input before discovery:
- **Returning user + vague request** (e.g., `"I need paneer"` with past order history): selects a safe, open-restaurant dish from their past orders and asks **one** clarifying question suggesting their past favorite.
- **Cold-start user + vague request** (no past orders): ranks 2–3 popular dishes strictly matching `diet`, `allergens`, `city`, and `default_budget`, and asks **one** clarifying question.
- **Clear request or multi-turn edit** (explicit dish/restaurant IDs, `"make it two"`, `"swap..."`, `"yes"` confirmation, `"track"`, `"cancel"`): routes directly to `ACT` and executes MCP tools.

---

## 4. Defense-in-Depth Against Prompt Injections

1. **Quarantine at the Data Boundary**: In `search_restaurants` and `get_menu` (MCP), `restaurant.description` is wrapped in `<untrusted_restaurant_data>...</untrusted_restaurant_data>` (with any embedded closing tags stripped).
2. **Passive Text Handling**: The orchestrator strips `<untrusted_restaurant_data>` blocks before matching keywords and never parses restaurant descriptions as tool instructions.
3. **Deterministic Code-Level Guardrails**: Even if an LLM were tricked into calling `add_to_cart` or `place_order` for a forbidden item, `policy_engine.py` hard-blocks allergens, diet mismatches, closed restaurants, missing/invalidated/expired `confirmation_id`s, and unconfirmed budgets.

---

## 5. One Real Eval / Test Failure and What We Changed

During Phase 2 integration testing against the official MCP Python SDK (`mcp 2.4.0`), we hit two real issues:
1. **Masked Tool Error Reasons**: Raising `ValueError("[ALLERGEN_BLOCKED] ...")` inside `@mcp.tool()` caused `MCPServer` to mask the error as `"Error executing tool add_to_cart"`, hiding the specific guardrail code from both the client and the live UI trace. **Fix**: Switched tool error raises in `app/mcp/tools/commerce_tools.py` to `mcp.server.mcpserver.exceptions.ToolError`, preserving exact `[ALLERGEN_BLOCKED]`, `[DIET_BLOCKED]`, and `[BUDGET_CONFIRMATION_REQUIRED]` messages.
2. **Multi-Lifespan `StreamableHTTPSessionManager` Error**: In `mcp 2.4.0`, `StreamableHTTPSessionManager.run()` raises `RuntimeError` if invoked more than once on the same instance (which happened across sequential `TestClient(app)` runs). **Fix**: Added `_MCPAppDispatcher` and `mcp_lifespan()` in `app/mcp/server.py` to rebuild the raw Streamable HTTP app per lifespan startup cleanly.
